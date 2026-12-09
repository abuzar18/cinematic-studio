"""Voices: your own voice samples, and the speech engines that talk in them.

Three engines, one interface (`Speaker.speak`):

- voicestudio: the VoiceStudio desktop app (AGPL app, Windows installer, Dec 2026).
  Its local API (address in %APPDATA%\\VoiceStudio\\backend.json, 4900 on 3 Dec)
  runs OmniVoice (600+ languages incl. Urdu) or VoxCPM2. We send it one line at a time through its OpenAI-style
  /v1/audio/speech route; the voice sample becomes a VoiceStudio voice profile.
  Translation stays ours (Claude), since VoiceStudio's own dub translator
  changed meanings in a Hindi test.

- zonos: ZONOS3-Mini (Apache 2.0, Nov 2026). 43 languages including Urdu and
  Punjabi, clones a voice from 10-60 s of audio. Runs as a local HTTP server on
  127.0.0.1:1919 (under WSL2 on Windows; setup\\08-voice.ps1 -Engine zonos).
- chatterbox: Chatterbox Multilingual V3 (MIT, archived Aug 2026). 23 languages,
  Hindi but no Urdu: Urdu lines are spoken through its Hindi voice from
  Devanagari text, which sounds the same for everyday speech. Runs natively on
  Windows in its own venv through voice_worker.py.

Zero-shot cloning needs no training: a clean 10-30 s sample is the "model".
Voice samples live in <repo>\\voices\\<name>\\sample.wav (git-ignored).
"""

from __future__ import annotations

import atexit
import base64
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from . import config

log = logging.getLogger("kino.voice")


VOICES = config.REPO / "voices"
WORKER = Path(__file__).with_name("voice_worker.py")
SAMPLE_MAX_S = 60


class VoiceError(RuntimeError):
    """Speech could not be made; the message says what to fix."""


@dataclass(frozen=True)
class Lang:
    name: str        # what people speak: "Urdu"
    code: str        # ISO code: "ur"
    script: str      # how the TTS text must be written


# Studio / CLI language names -> what is spoken and in which script the TTS reads it.
# "Roman Urdu" is a way of writing, not a language: it is spoken as Urdu.
LANGS = {
    "roman urdu": Lang("Urdu", "ur", "Urdu script (Nastaliq)"),
    "urdu": Lang("Urdu", "ur", "Urdu script (Nastaliq)"),
    "hindi": Lang("Hindi", "hi", "Devanagari"),
    "punjabi": Lang("Punjabi", "pa", "Shahmukhi (Punjabi in Urdu script)"),
    "english": Lang("English", "en", "Latin letters"),
    "arabic": Lang("Arabic", "ar", "Arabic script"),
}


def lang_for(name: str) -> Lang:
    key = (name or "").strip().lower()
    if key not in LANGS:
        raise VoiceError(f"no voice language '{name}'. Have: {', '.join(sorted(LANGS))}")
    return LANGS[key]


class Speaker(Protocol):
    name: str

    def ready(self) -> str:
        """"" when usable, else what is missing."""

    def script_for(self, lang: Lang) -> str:
        """The script this engine wants the line written in."""

    def speak(self, text: str, lang: Lang, ref: Path | None, out: Path) -> Path:
        """Say `text` in the voice of `ref` (a wav sample) and write a wav."""


# ---- ZONOS3-Mini over HTTP ----------------------------------------------------
class ZonosHttp:
    name = "zonos"

    def __init__(self, url: str = "http://127.0.0.1:1919", timeout_s: int = 300) -> None:
        self.url = url.rstrip("/")
        self.timeout_s = timeout_s
        self._codes: list[str] | None = None

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(self.url + path, timeout=5) as r:
            return json.load(r)

    def ready(self) -> str:
        import socket
        from urllib.parse import urlsplit
        u = urlsplit(self.url)
        try:
            # a plain connect first: an HTTP call to a closed port costs ~2 s on Windows
            with socket.create_connection((u.hostname or "127.0.0.1", u.port or 80), timeout=0.5):
                pass
            self._get("/v2/health")
            return ""
        except (OSError, ValueError):
            return f"ZONOS3 is not running on {self.url}. Start it: .\\setup\\08-voice.ps1 -Engine zonos -Start"

    def script_for(self, lang: Lang) -> str:
        return lang.script

    def code(self, lang: Lang) -> str:
        """The server's text-normalisation code for a language ("ur" -> e.g. "ur_pk")."""
        if self._codes is None:
            caps = self._get("/v2/capabilities")
            self._codes = [str(c) for c in caps.get("text_norm_languages") or []]
        for c in self._codes:
            if c == lang.code or c.split("_")[0] == lang.code:
                return c
        if lang.code == "en":
            return "en_us"
        raise VoiceError(f"ZONOS3 has no {lang.name} text normaliser (has {', '.join(self._codes[:12])}...)")

    def speak(self, text: str, lang: Lang, ref: Path | None, out: Path) -> Path:
        body: dict = {"text": text, "language": self.code(lang), "stream": False, "format": "wav",
                      "laci": True}
        if ref:
            body["speaker_audio_base64"] = base64.b64encode(ref.read_bytes()).decode()
        req = urllib.request.Request(self.url + "/v2/generate", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            raise VoiceError(f"ZONOS3 refused the line: {e.read()[:300]!r}") from e
        except OSError as e:
            raise VoiceError(f"ZONOS3 unreachable: {e}") from e
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return out


# ---- VoiceStudio desktop app over HTTP -----------------------------------------
class VoiceStudioHttp:
    """VoiceStudio's local API. Calls from 127.0.0.1 need no key.

    Each voice sample is uploaded once as a profile named kino-<sha1 of the file>,
    so re-dubbing reuses it and a changed sample gets a new profile."""

    name = "voicestudio"
    takes_duration = True          # /v1/audio/speech can aim for a length in seconds

    def __init__(self, url: str = "auto", model: str = "omnivoice",
                 timeout_s: int = 600, wait_s: float = 180, exe: str = "") -> None:
        self.auto = url in ("", "auto")
        # a first guess only: with "auto" the real port is found in ready() and again
        # whenever the app stops answering (it picks a new port when it restarts)
        self.url = (backend_url() or VOICESTUDIO_FALLBACK if self.auto else url).rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.wait_s = wait_s                      # how long to wait for an app that is still starting
        self._profiles: dict[str, str] = {}      # sample sha1 -> profile id
        self.exe = exe                            # the app, opened by ready() when it is not running
        self.opened = 0                           # process id of the app when this dub opened it

    def _req(self, path: str, body: bytes | None = None, ctype: str = "application/json",
             timeout: float = 10, again: bool = True) -> bytes:
        req = urllib.request.Request(self.url + path, data=body, method="POST" if body is not None else "GET",
                                     headers={"Content-Type": ctype} if body is not None else {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            raise VoiceError(f"VoiceStudio {path}: {e.code} {e.read()[:300]!r}") from e
        except OSError as e:
            # refused or reset: the app was closed or restarted on another port. A slow
            # answer (timeout) is not that, and asking again would only double the wait.
            if again and self.auto and not _timed_out(e):
                log.warning("VoiceStudio stopped answering on %s; looking for it again", self.url)
                if self.locate(self.wait_s):
                    return self._req(path, body, ctype, timeout, again=False)
            raise VoiceError(f"VoiceStudio unreachable on {self.url}: {e}") from e

    def locate(self, wait_s: float = 0) -> bool:
        """Find the running app's port now (backend.json, then the app's own processes)."""
        url = find_voicestudio(wait_s) if self.auto else (self.url if _healthy(self.url, 5) else "")
        if not url:
            return False
        if url != self.url:
            log.info("VoiceStudio found on %s", url)
            self._profiles.clear()
        self.url = url
        return True

    def ready(self) -> str:
        # the app holds ~8 GB of RAM even with no model loaded, so Start-All no longer
        # opens it; a dub opens it here when it is not running yet
        if self.auto and self.exe and not self.locate(0):
            self.opened = launch_voicestudio(self.exe)
            if self.opened:
                log.info("opened VoiceStudio; waiting up to %.0f s for it to be ready", self.wait_s)
                # a dub that fails halfway closes it too (a window ended with Stop cannot)
                atexit.register(self.close)
        if self.locate(self.wait_s):
            return ""
        where = "its backend.json and its own processes" if self.auto else self.url
        waited = f" (waited {self.wait_s:.0f} s)" if self.auto and self.wait_s else ""
        return (f"VoiceStudio is not answering{waited}; looked at {where}. "
                "Open the VoiceStudio app and wait until it says ready.")

    def close(self) -> None:
        """Close VoiceStudio once its part is done (it holds ~8 GB of RAM even when idle),
        but only if this dub opened it and no other language change still uses it."""
        if not self.opened:
            return
        pid, self.opened = self.opened, 0
        if other_dubs_running():
            log.info("VoiceStudio stays open: another language change still uses it")
            return
        if close_voicestudio(pid):
            log.info("closed VoiceStudio (opened for this dub) to give its RAM back")
        else:
            log.warning("could not close VoiceStudio; close it yourself to free its RAM")

    def script_for(self, lang: Lang) -> str:
        return lang.script

    def profile(self, ref: Path) -> str:
        digest = hashlib.sha1(ref.read_bytes()).hexdigest()[:16]
        if digest in self._profiles:
            return self._profiles[digest]
        name = f"kino-{digest}"
        for row in json.loads(self._req("/profiles")):
            if row.get("name") == name:
                self._profiles[digest] = str(row["id"])
                return self._profiles[digest]
        body, ctype = multipart({"name": name, "kind": "clone", "engine": self.model},
                                {"ref_audio": (ref.name, ref.read_bytes(), "audio/wav")})
        row = json.loads(self._req("/profiles", body, ctype, timeout=120))
        self._profiles[digest] = str(row["id"])
        log.info("voicestudio profile %s for %s", row["id"], ref)
        return self._profiles[digest]

    def separate(self, src: Path, out_dir: Path) -> tuple[Path, Path]:
        """Split speech from everything else with the app's own Demucs (no extra install):
        returns (background.wav, vocals.wav) in out_dir. Takes about the clip's length on
        the GPU, a few times that on the CPU (while a render holds the GPU)."""
        body, ctype = multipart({"input_type": "audio"},
                                {"video": (src.name, src.read_bytes(), "application/octet-stream")})
        job = json.loads(self._req("/dub/upload", body, ctype, timeout=300))
        task, jid = str(job["task_id"]), str(job["job_id"])
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", jid):
            raise VoiceError(f"VoiceStudio returned an odd job id: {jid!r}")
        done = False
        try:
            req = urllib.request.Request(f"{self.url}/tasks/stream/{task}")
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                for raw in r:
                    row = raw.decode("utf-8", "replace").strip()
                    if not row.startswith("data:"):
                        continue
                    ev = json.loads(row[5:] or "{}")
                    kind = str(ev.get("type") or "")
                    if "error" in kind or kind in ("failed", "cancelled"):
                        raise VoiceError(f"VoiceStudio could not separate the voice: {str(ev)[:300]}")
                    if kind == "ready":
                        done = True
                        break
        except (OSError, ValueError) as e:
            raise VoiceError(f"VoiceStudio separation stopped: {e}") from e
        if not done:
            raise VoiceError("VoiceStudio ended the separation without finishing it")
        data_dir = Path(str(json.loads(self._req("/system/info")).get("data_dir") or ""))
        src_dir = data_dir / "dub_jobs" / jid
        out_dir.mkdir(parents=True, exist_ok=True)
        got = []
        for name, keep in (("no_vocals.wav", "background.wav"), ("vocals.wav", "vocals.wav")):
            f = src_dir / name
            if not f.is_file():
                raise VoiceError(f"VoiceStudio made no {name} (looked in {src_dir})")
            tmp = out_dir / (keep + ".part")
            shutil.copyfile(f, tmp)
            tmp.replace(out_dir / keep)
            got.append(out_dir / keep)
        return got[0], got[1]

    def speak(self, text: str, lang: Lang, ref: Path | None, out: Path, duration: float | None = None) -> Path:
        body = {"model": self.model, "input": text, "language": lang.code, "response_format": "wav",
                "voice": self.profile(ref) if ref else "default"}
        if duration:
            body["duration"] = round(duration, 2)   # the model paces itself instead of being sped up later
        data = self._req("/v1/audio/speech", json.dumps(body, ensure_ascii=False).encode("utf-8"),
                         timeout=self.timeout_s)
        if data[:4] != b"RIFF":
            raise VoiceError(f"VoiceStudio sent no audio: {data[:200]!r}")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return out


VOICESTUDIO_FALLBACK = "http://127.0.0.1:4900"
WAIT_STEP_S = 3


def backend_url() -> str:
    """The address the app writes to %APPDATA%\\VoiceStudio\\backend.json when it starts.
    It changes between restarts (4900 and 3900 both seen on 3 Dec 2026)."""
    f = Path(os.environ.get("APPDATA", "")) / "VoiceStudio" / "backend.json"
    try:
        url = str(json.loads(f.read_text(encoding="utf-8")).get("url") or "").rstrip("/")
    except (OSError, ValueError):
        return ""
    return url if url.startswith(("http://127.0.0.1:", "http://localhost:")) else ""


def _timed_out(e: BaseException) -> bool:
    return isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)


def _healthy(url: str, timeout: float = 2) -> bool:
    """True when VoiceStudio itself answers there ({"status": "ok", ...} on /health)."""
    try:
        with urllib.request.urlopen(url + "/health", timeout=timeout) as r:
            return json.loads(r.read()).get("status") == "ok"
    except (OSError, ValueError, AttributeError):
        return False


def app_pids() -> set[str]:
    """Process ids of the VoiceStudio app (its window and the python.exe that runs its
    API, matched by path), whether or not the API listens yet."""
    if os.name != "nt":
        return set()
    try:
        ps = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like '*\\VoiceStudio\\*' } "
             "| ForEach-Object { $_.ProcessId }"],
            capture_output=True, text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return set()
    return {x.strip() for x in ps.stdout.split() if x.strip().isdigit()}


def app_ports() -> list[int]:
    """Local ports that VoiceStudio's own processes listen on. backend.json's pid is
    the window, while the API runs in a python.exe from the app's runtime folder,
    so the processes are matched by their path."""
    if os.name != "nt":
        return []
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    pids = app_pids()
    if not pids:
        return []
    try:
        ns = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                            timeout=30, creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return []
    ports = []
    for row in ns.stdout.splitlines():
        cols = row.split()
        if len(cols) == 5 and cols[3] == "LISTENING" and cols[4] in pids:
            host, _, port = cols[1].rpartition(":")
            if host in ("127.0.0.1", "0.0.0.0") and port.isdigit() and int(port) not in ports:
                ports.append(int(port))
    return ports


def launch_voicestudio(exe: str) -> int:
    """Open the VoiceStudio app unless any part of it is already running (a window
    still starting counts). Returns the new process id, 0 when nothing was opened."""
    if not exe or not Path(exe).is_file() or sys.platform != "win32" or app_pids():
        return 0
    try:
        p = subprocess.Popen([exe], cwd=str(Path(exe).parent), close_fds=True,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    except OSError as e:
        log.warning("could not open VoiceStudio (%s): %s", exe, e)
        return 0
    return int(p.pid)


DUB_COMMAND = re.compile(r"(?i)(^|\s)-m\s+kino\s+(dub|dub-video)(\s|$)")


def other_dubs_running() -> bool:
    """Another language change (python -m kino dub / dub-video) is still working.
    If it can't tell, says yes, so a shared app is never closed under someone."""
    if os.name != "nt":
        return False
    try:
        ps = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
             "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return True
    me = str(os.getpid())
    for row in ps.stdout.splitlines():
        pid, _, cmd = row.partition("\t")
        if pid.strip() != me and DUB_COMMAND.search(cmd):
            return True
    return False


def close_voicestudio(pid: int) -> bool:
    """Close the app this dub opened (its whole process tree): politely first, then for good."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for force in ([], ["/F"]):
        try:
            subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", *force], capture_output=True,
                           timeout=30, creationflags=flags)
        except (OSError, subprocess.SubprocessError):
            return False
        for _ in range(10):
            if not app_pids():
                return True
            time.sleep(1)
    return not app_pids()


def find_voicestudio(wait_s: float = 0) -> str:
    """The address where VoiceStudio answers right now, or "" if it does not.
    Tries backend.json first, then every port the app's processes listen on, and
    keeps looking for `wait_s` seconds while the app is still starting."""
    deadline = time.monotonic() + max(0.0, wait_s)
    told = False
    while True:
        url = backend_url()
        if url and _healthy(url):
            return url
        for port in app_ports():
            cand = f"http://127.0.0.1:{port}"
            if cand != url and _healthy(cand, 1):
                return cand
        if time.monotonic() >= deadline:
            return ""
        if not told:
            log.info("waiting for VoiceStudio to be ready (up to %.0f s)", wait_s)
            told = True
        time.sleep(WAIT_STEP_S)


def multipart(fields: dict[str, str], files: dict[str, tuple[str, bytes, str]]) -> tuple[bytes, str]:
    """A multipart/form-data body (stdlib has no helper for it)."""
    boundary = "kino" + hashlib.sha1(repr(sorted(fields.items())).encode()).hexdigest()[:20]
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for k, (fname, data, ctype) in files.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                     f'Content-Type: {ctype}\r\n\r\n'.encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


# ---- Chatterbox through its own venv ------------------------------------------
class ChatterboxWorker:
    """Keeps one worker process alive for a whole dub (the model loads once)."""

    name = "chatterbox"
    CODES = {"ar", "da", "de", "el", "en", "es", "fi", "fr", "he", "hi", "it", "ja", "ko", "ms",
             "nl", "no", "pl", "pt", "ru", "sv", "sw", "tr", "zh"}

    def __init__(self, python: str) -> None:
        self.python = python
        self._proc: subprocess.Popen | None = None

    def ready(self) -> str:
        if not self.python or not Path(self.python).is_file():
            return "Chatterbox is not installed. Run: .\\setup\\08-voice.ps1 -Engine chatterbox"
        return ""

    def _code(self, lang: Lang) -> str:
        if lang.code in self.CODES:
            return lang.code
        if lang.code == "ur":
            return "hi"          # spoken Urdu through the Hindi voice
        raise VoiceError(f"Chatterbox can't speak {lang.name}; use the zonos engine for it")

    def script_for(self, lang: Lang) -> str:
        return "Devanagari" if self._code(lang) == "hi" else lang.script

    def speak(self, text: str, lang: Lang, ref: Path | None, out: Path) -> Path:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen([self.python, str(WORKER)], stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, text=True, encoding="utf-8")
        job = {"text": text, "lang": self._code(lang), "ref": str(ref) if ref else "", "out": str(out)}
        assert self._proc.stdin and self._proc.stdout
        self._proc.stdin.write(json.dumps(job, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()
        reply = json.loads(self._proc.stdout.readline() or '{"error": "the voice worker stopped"}')
        if reply.get("error"):
            raise VoiceError(f"Chatterbox: {reply['error']}")
        return out

    def close(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.stdin.close()  # type: ignore[union-attr]
            self._proc.wait(timeout=30)


def make(s: config.Settings) -> Speaker:
    if s.voice_engine == "chatterbox":
        return ChatterboxWorker(s.chatterbox_python)
    if s.voice_engine == "voicestudio":
        return VoiceStudioHttp(s.voicestudio_url, s.voicestudio_model, wait_s=s.voicestudio_wait_s,
                               exe=s.voicestudio_exe)
    return ZonosHttp(s.zonos_url)


# ---- your voice samples ----------------------------------------------------------
def voice_name(text: str) -> str:
    n = re.sub(r"[^a-z0-9_-]+", "-", (text or "").lower()).strip("-")[:40]
    if not n:
        raise VoiceError("give the voice a name")
    return n


def add_voice(name: str, source: Path, root: Path | None = None, ffmpeg: str = "ffmpeg") -> Path:
    """Turn any recording (wav, mp3, m4a, a browser's webm, even a video) into a
    clean sample: mono, 24 kHz, loudness-normalised, at most 60 s."""
    d = (root or VOICES) / voice_name(name)
    d.mkdir(parents=True, exist_ok=True)
    out = d / "sample.wav"
    cmd = [ffmpeg, "-v", "error", "-y", "-i", str(source), "-vn", "-t", str(SAMPLE_MAX_S),
           "-af", "highpass=f=70,loudnorm=I=-18:TP=-2,silenceremove=start_periods=1:start_threshold=-45dB",
           "-ac", "1", "-ar", "24000", str(out)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    except subprocess.TimeoutExpired as e:
        raise VoiceError("ffmpeg did not finish reading that recording in 10 min") from e
    if p.returncode != 0 or not out.is_file():
        raise VoiceError(f"could not read that recording: {p.stderr.strip()[:300]}")
    return out


def list_voices(root: Path | None = None) -> list[dict]:
    d = root or VOICES
    if not d.is_dir():
        return []
    return [{"name": v.name, "sample": str(v / "sample.wav")} for v in sorted(d.iterdir())
            if (v / "sample.wav").is_file()]


def sample_for(name: str, root: Path | None = None) -> Path:
    p = (root or VOICES) / voice_name(name) / "sample.wav"
    if not p.is_file():
        raise VoiceError(f"no voice called '{name}'. Add it in the Studio's Voices tab first.")
    return p
