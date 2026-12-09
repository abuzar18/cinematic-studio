"""Studio helpers that are not about starting films: photos uploaded from the
browser, pictures made straight from the Image Studio, and whether a film's
driver window is still alive.

Uploads land in <repo>\\uploads\\<kind>\\<id>\\ and pictures in <repo>\\images\\.
Both folders are git-ignored. Every file is checked by its first bytes, not its
name, before it is written.
"""

from __future__ import annotations

import base64
import ctypes
import itertools
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import config
from .engine import Engine, EngineError

log = logging.getLogger("kino.studio")

UPLOADS = config.REPO / "uploads"
IMAGES = config.REPO / "images"
UPLOAD_KINDS = ("person", "place", "product", "ref", "video", "extra", "music")   # extra: banners, logos, covers
MAX_FILES = 6
MAX_BYTES = 20 * 1024 * 1024          # per photo; the engine takes up to 25 MB

# Image Studio models this PC has, with what each is good at. The live list comes
# from the engine when it is up; this is the fallback and the menu order.
IMAGE_MODELS = {
    "zimage": ("Z-Image Turbo", "fast photoreal, ~2 min; no reference photo"),
    "qwen21_fast": ("Qwen-Image 2.1 fast", "~1.5 min; can follow a reference photo"),
    "qwen21": ("Qwen-Image 2.1 quality", "best detail, ~4 min; can follow a reference photo"),
}
IMAGE_SIZES = {
    "vertical": (768, 1344), "portrait": (832, 1216), "square": (1024, 1024),
    "landscape": (1344, 768),
}
# Qwen only knows two sizes; anything else falls back to the nearest one
QWEN_SIZES = {"square": (1024, 1024), "landscape": (1344, 768)}

# How closely a picture follows your photo. Qwen-Image takes the photo as an identity
# picture but only keeps it when the prompt says so: without these words it drew a
# new person (3 Dec 2026). The number is the engine's ref_strength, which the SDXL
# models (RealVis, CyberRealistic) use; Qwen ignores it.
FOLLOW = {
    "loose": (0.6, "Use the person in picture 1 as a loose guide for their look. "),
    "close": (0.9, "Picture 1 shows the main person. Keep exactly that person: same face, hair, "
                   "skin tone, age, gender and build. "),
    "exact": (1.2, "Picture 1 shows the main person. Keep exactly that person: same face, hair, "
                   "skin tone, age, gender, build and clothes. Do not change their face or body in "
                   "any way; only the scene around them follows the description. "),
}
QWEN_MAX_REFS = 4
# What a picture is for: a line added after the description (the picture model draws
# letters badly unless asked for exact words, and branding is added later as extras).
PURPOSES = {
    "": "",
    "clean": " No text, no letters, no logo, no watermark anywhere in the picture; keep the corners plain "
             "(a logo is added later).",
    "cover": " A video thumbnail background: one clear subject, big and sharp, on one side of the frame, "
             "with plain, uncluttered space on the other side for big words added later; strong contrast, "
             "bright colours, expressive face. No text, no letters, no logo in the picture.",
    "poster": " A poster or ad picture: the subject as the hero, clean background, plain space at the top "
              "and bottom for a title and details added later. No text, no letters, no logo in the picture.",
}


def follow_prompt(prompt: str, follow: str, refs: int) -> str:
    """The identity instruction in front of the description, for each photo given."""
    if not refs:
        return prompt
    lead = FOLLOW.get(follow, FOLLOW["close"])[1]
    if refs > 1:
        lead += f"Pictures 2 to {refs} show the same person or things from the description; keep them as they are. "
    return lead + prompt


class StudioError(ValueError):
    """A request the studio refuses; the message is shown to the user."""


# ---- uploads ---------------------------------------------------------------
def sniff(data: bytes) -> str:
    """The real picture type from the first bytes, or "" when it is not one."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


def sniff_audio(data: bytes) -> str:
    """The real audio type from the first bytes (music under a film), or ""."""
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return ".mp3"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"
    if data[4:8] == b"ftyp":
        return ".m4a"
    if data[:4] == b"OggS":
        return ".ogg"
    if data[:4] == b"fLaC":
        return ".flac"
    return ""


def _sniffer(kind: str):
    return sniff_audio if kind == "music" else sniff


def save_upload(kind: str, files: list[dict], root: Path | None = None) -> dict:
    """Store photos sent from the page as {"name", "data" (base64)} items.
    Returns {"id", "files"}; the id is what build_args accepts later."""
    if kind not in UPLOAD_KINDS:
        raise StudioError("unknown upload kind")
    if not files:
        raise StudioError("no photos selected")
    if len(files) > MAX_FILES:
        raise StudioError(f"at most {MAX_FILES} photos at a time")
    blobs = []
    for f in files:
        try:
            data = base64.b64decode(str(f.get("data") or "").split(",", 1)[-1], validate=False)
        except ValueError as e:
            raise StudioError("a photo could not be read") from e
        ext = _sniffer(kind)(data)
        if not ext:
            raise StudioError(f"{str(f.get('name'))[:60]}: " + ("not an mp3, wav, m4a, ogg or flac file"
                                                                if kind == "music" else "not a png, jpg or webp picture"))
        if len(data) > MAX_BYTES:
            raise StudioError(f"{str(f.get('name'))[:60]} is over {MAX_BYTES // 1024 // 1024} MB")
        blobs.append((ext, data))
    base = f"{datetime.now():%Y%m%d-%H%M%S}-{kind}"
    for n in range(1, 1000):            # two people's photos picked in the same second (3 Dec 2026)
        uid = base if n == 1 else f"{base}-{n}"
        d = (root or UPLOADS) / kind / uid
        try:
            d.mkdir(parents=True, exist_ok=False)
            break
        except FileExistsError:
            continue
    else:
        raise StudioError("too many uploads at once; try again in a second")
    names = []
    for i, (ext, data) in enumerate(blobs, 1):
        p = d / f"{kind}_{i:02d}{ext}"
        p.write_bytes(data)
        names.append(p.name)
    log.info("upload %s: %d photo(s) in %s", kind, len(names), d)
    return {"id": uid, "files": names}


def upload_dir(kind: str, uid: str, root: Path | None = None) -> Path:
    """The folder of an earlier upload, refusing anything outside uploads\\<kind>\\."""
    if kind not in UPLOAD_KINDS or not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-z]+(-[0-9]{1,3})?", uid or ""):
        raise StudioError("unknown upload")
    root = root or UPLOADS
    d = (root / kind / uid).resolve()
    if d.parent != (root / kind).resolve() or not d.is_dir():
        raise StudioError("that upload is gone; add the photos again")
    return d


def upload_files(kind: str, uid: str, root: Path | None = None) -> list[Path]:
    d = upload_dir(kind, uid, root)
    files = sorted(p for p in d.iterdir() if _sniffer(kind)(p.read_bytes()[:16]))
    if not files:
        raise StudioError("that upload has no music" if kind == "music" else "that upload has no pictures")
    return files


# ---- is a film's window still running? --------------------------------------
def is_kino(pid: int) -> bool:
    """True when that process is one of ours (python -m kino ...). Windows reuses
    process numbers, so a dead film's old number may belong to another program now.
    Matches "-m kino" exactly: the engine's own processes live under E:\\Kinoloom,
    whose name also contains "kino" (a plain substring test matched them)."""
    import subprocess
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
                           capture_output=True, text=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return True          # can't tell: assume ours, so nothing runs twice on one film
    return is_kino_command(p.stdout)


def is_kino_command(line: str) -> bool:
    """A `python -m kino ...` command line (not Kinoloom, not anything else)."""
    import re
    return bool(re.search(r"(?i)(^|\s)-m\s+kino(\s|$)", line or ""))


def driver_alive(pid: int | None) -> bool:
    """A film's driver (render, dub) is still working: alive and really ours."""
    return bool(pid) and pid_alive(pid) and is_kino(int(pid))


def pid_alive(pid: int | None) -> bool:
    """True while the process exists. Windows only (OpenProcess); a reused PID can
    give a rare false positive, which only hides the Resume button."""
    if not pid:
        return False
    try:
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    except AttributeError:
        return False
    h = k32.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        return bool(ok) and code.value == 259          # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


# ---- pictures straight from the Image Studio --------------------------------
@dataclass
class ImageJob:
    id: int
    prompt: str
    model: str
    size: str
    count: int
    status: str = "queued"           # queued, making, done, failed
    message: str = ""
    files: list[str] = field(default_factory=list)
    started: float = field(default_factory=time.time)
    ref_strength: float = 0.0        # engine ref_strength (SDXL models use it)
    text: str = ""                   # the description as typed (prompt may carry the photo note)


class ImageMaker:
    """Runs picture jobs one at a time in a background thread (the GPU takes one
    job anyway) and copies the results into <repo>\\images\\."""

    def __init__(self, engine_factory, out_dir: Path = IMAGES, timeout_s: int = 1200) -> None:
        self._engine = engine_factory
        self.out_dir = out_dir
        self.timeout_s = timeout_s
        self.jobs: list[ImageJob] = []
        self._ids = itertools.count(1)
        self._lock = threading.Lock()        # the job list
        self._gpu = threading.Lock()         # one picture at a time; held for minutes


    def submit(self, prompt: str, model: str, size: str, count: int, ref_files: list[Path],
               follow: str = "close", purpose: str = "") -> ImageJob:
        prompt = (prompt or "").strip()
        if not prompt:
            raise StudioError("describe the picture first")
        if len(prompt) > 4000:
            raise StudioError("the description is too long (4000 characters max)")
        if model not in IMAGE_MODELS:
            raise StudioError("unknown picture model")
        if size not in IMAGE_SIZES:
            raise StudioError("unknown picture size")
        if ref_files and model == "zimage":
            raise StudioError("Z-Image can't follow a photo; pick a Qwen-Image model for that")
        if purpose not in PURPOSES:
            raise StudioError("unknown picture purpose")
        count = max(1, min(4, int(count or 1)))
        ref_files = ref_files[:QWEN_MAX_REFS]
        job = ImageJob(next(self._ids), follow_prompt(prompt + PURPOSES[purpose], follow, len(ref_files)), model, size, count)
        job.ref_strength = FOLLOW.get(follow, FOLLOW["close"])[0]
        job.text = prompt
        with self._lock:
            self.jobs.insert(0, job)
            del self.jobs[20:]
        threading.Thread(target=self._run, args=(job, ref_files), daemon=True).start()
        return job

    def _run(self, job: ImageJob, ref_files: list[Path]) -> None:
        # not self._lock: a second picture request waited on it for the whole first
        # picture, so the browser hung on "Sending..." (found 3 Dec 2026)
        with self._gpu:
            try:
                job.status = "making"
                eng: Engine = self._engine()
                w, h = (QWEN_SIZES.get(job.size, (1024, 1024)) if job.model.startswith("qwen")
                        else IMAGE_SIZES[job.size])
                refs = eng.image_refs_upload(ref_files) if ref_files else None
                before = set(eng.image_files())
                res = eng.image_generate(job.prompt, job.model, w, h, count=job.count, refs=refs,
                                         ref_strength=job.ref_strength if refs else None)
                if res.get("ok") is False:
                    raise EngineError(str(res.get("error") or res))
                new = self._wait(eng, before, job.count, job.prompt)
                self.out_dir.mkdir(parents=True, exist_ok=True)
                stem = f"{datetime.now():%Y%m%d-%H%M%S}-{re.sub(r'[^a-z0-9]+', '-', (job.text or job.prompt).lower())[:40].strip('-')}"
                for i, name in enumerate(new, 1):
                    out = self.out_dir / f"{stem}-{i}{Path(name).suffix or '.png'}"
                    out.write_bytes(eng.image_bytes(name))
                    job.files.append(out.name)
                job.status = "done"
            except Exception as e:  # noqa: BLE001 - a thread must never die silently
                job.status, job.message = "failed", str(e)[:300]
                log.warning("picture job %d failed: %s", job.id, e)

    def _wait(self, eng: Engine, before: set[str], count: int, prompt: str) -> list[str]:
        """New pictures carrying this job's prompt (a casting run may share the queue)."""
        t0 = time.monotonic()
        key = prompt[:60]
        while time.monotonic() - t0 < self.timeout_s:
            time.sleep(4)
            st = eng.image_status()
            new = [str(i.get("file")) for i in eng.image_list()                 # newest first
                   if str(i.get("file")) not in before and key in str(i.get("prompt") or "")]
            if len(new) >= count or (new and not st.get("running")):
                return new[:count]
            if not st.get("running") and time.monotonic() - t0 > 15:
                raise EngineError(f"the Image Studio stopped without a picture: {st.get('message') or st}")
        raise EngineError(f"no picture after {self.timeout_s // 60} min")

    def status(self) -> list[dict]:
        return [{"id": j.id, "prompt": (j.text or j.prompt)[:120], "model": j.model, "size": j.size, "status": j.status,
                 "message": j.message, "files": j.files} for j in self.jobs]


def gallery(out_dir: Path = IMAGES, limit: int = 40) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)       # so "Pictures folder" always opens
    pics = sorted((p for p in out_dir.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    return [p.name for p in pics[:limit]]


def gallery_file(name: str, out_dir: Path = IMAGES) -> Path:
    p = (out_dir / name).resolve()
    if p.parent != out_dir.resolve() or not p.is_file():
        raise StudioError("no such picture")
    return p
