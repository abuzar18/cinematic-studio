"""Change the spoken language of a finished film without rendering it again.

The picture stays as it is. For every shot clip:
  1. find when the person speaks (faster-whisper word times),
  2. translate the shot's line into the new language, short enough for that moment,
  3. speak it in a cloned voice: the character's own voice taken from the film,
     or a voice sample you added (your own voice for your avatar),
  4. lay it over the film's background sound with the old voice taken out
     (VoiceStudio's Demucs); without it, over the original with the old speech turned down.
Then the clips are joined into <title>_<Language>.mp4, and every language made so
far goes into one <title>_all-languages.mp4 with several audio tracks.

A second run reuses what the first one finished: the listening (dub\\lines.json),
the translation (dub\\<Language>\\translation.json, which you may correct by hand)
and every spoken line whose text, voice and length did not change. --fresh redoes
the translation and the voices.

The mouths still move for the old words: for real lip sync, render the film in
that language instead (the video model then speaks it). See docs\\VOICES.md.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import config, jobs, layout, shorts, voice, writers
from .engine import Engine
from .tighten import FRAME, Transcriber, _probe_duration, first_error

log = logging.getLogger("kino.dub")
# a hung ffmpeg (seen twice in the engine) must end the job, not freeze it forever
FFMPEG_TIMEOUT_S = 3600


ISO3 = {"ur": "urd", "hi": "hin", "pa": "pan", "en": "eng", "ar": "ara"}
WORDS_PER_S = 2.3          # comfortable speech rate for a translated line
REF_MAX_S = 20.0           # enough of a character's own voice to clone it


class DubError(RuntimeError):
    """The dub could not be made; the message says why."""


@dataclass
class Line:
    clip: Path
    duration: float
    speaker: str = ""        # cast id ("zoya") or "speaker" for your own video
    text: str = ""           # what is said now
    start: float = 0.0       # when it is said, inside the clip
    end: float = 0.0
    say: str = ""            # the new line, in the TTS script
    show: str = ""           # the new line, readable (subtitles)
    wav: Path | None = None

    @property
    def slot(self) -> float:
        """Seconds the new line may take: from the old start to the end of the clip."""
        return max(0.6, self.duration - self.start - 0.1)

    @property
    def target(self) -> float:
        """Seconds the new line should take: as long as the original speech (the mouth
        moves only then), plus a little air, never past the slot."""
        spoke = self.end - self.start if self.end > self.start else self.slot
        return round(min(self.slot, max(0.8, spoke + 0.3)), 2)


@dataclass
class DubResult:
    language: str
    video: str
    srt: str
    multi: str
    shorts: str = ""
    lines: int = 0
    notes: list[str] = field(default_factory=list)


def run(cmd: list[str]) -> None:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=FFMPEG_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        raise DubError(f"ffmpeg did not finish in {FFMPEG_TIMEOUT_S // 60} min") from e
    if p.returncode != 0:
        raise DubError(f"ffmpeg failed: {first_error(p.stderr)}")


def lang_slug(language: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", language).strip("-") or "dub"


# ---- 1. what is said, and when --------------------------------------------------
LINE_FIELDS = ("duration", "speaker", "text", "start", "end")


def _clip_key(clips: list[Path]) -> list:
    """Which clips, and which version of each, a saved listening belongs to."""
    out = []
    for c in clips:
        try:
            st = c.stat()
            out.append([str(c), st.st_size, st.st_mtime_ns])
        except OSError:
            out.append([str(c), 0, 0])
    return out


def film_lines(eng: Engine, pid: str, tr: Transcriber, cache: Path | None = None) -> list[Line]:
    rows = [r for r in eng.shots(pid) if r.get("status") in ("passed", "review")
            and (r.get("final_path") or r.get("video_path"))]
    rows.sort(key=lambda r: str(r.get("shot_id")))
    key = _clip_key([Path(str(r.get("final_path") or r.get("video_path"))) for r in rows])
    if cache and cache.is_file():
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved.get("key") == key:
                log.info("listening reused from %s", cache)
                return [Line(Path(x["clip"]), **{k: x[k] for k in LINE_FIELDS}) for x in saved["lines"]]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    out = []
    rep = jobs.reporter()
    for i, r in enumerate(rows):
        rep.step("Listening to clip", i + 1, len(rows), 0.02, 0.25)
        clip = Path(str(r.get("final_path") or r.get("video_path")))
        if not clip.is_file():
            continue
        dur = _probe_duration(clip)
        said = [d for d in ((r.get("json") or {}).get("dialogue") or []) if isinstance(d, dict) and d.get("line")]
        line = Line(clip, dur)
        if said:
            line.speaker = str(said[0].get("char") or "")
            line.text = " ".join(str(d["line"]) for d in said)
            words = tr.words(clip)
            if words:
                line.start, line.end = max(0.0, words[0][0] - 0.1), min(dur, words[-1][1] + 0.25)
            else:
                line.start, line.end = 0.3, dur - 0.3
        else:
            # no scripted line, but the video model may still have made someone talk
            # (Ghar clip 13: "Eberler kere"): find it so the mix can silence it
            words = tr.words(clip)
            if words:
                line.start, line.end = max(0.0, words[0][0] - 0.15), min(dur, words[-1][1] + 0.25)
        out.append(line)
    if not any(x.text for x in out):
        raise DubError("this film has no dialogue to dub")
    if cache:
        save_json(cache, {"key": key, "lines": [dict({k: getattr(x, k) for k in LINE_FIELDS}, clip=str(x.clip))
                                                for x in out]})
    return out


def save_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def video_lines(clip: Path, tr: Transcriber, gap: float = 0.6) -> list[Line]:
    """Your own video: one line per spoken phrase (a pause of `gap` s splits them)."""
    dur = _probe_duration(clip)
    words = tr.words(clip)
    if not words:
        raise DubError("no speech found in that video")
    groups: list[list[tuple[float, float, str]]] = [[words[0]]]
    for w in words[1:]:
        prev = groups[-1][-1]
        if w[0] - prev[1] > gap or prev[2].rstrip().endswith((".", "?", "!")):
            groups.append([w])
        else:
            groups[-1].append(w)
    lines = []
    for i, g in enumerate(groups):
        nxt = groups[i + 1][0][0] if i + 1 < len(groups) else dur
        ln = Line(clip, nxt, "speaker", " ".join(w[2].strip() for w in g), max(0.0, g[0][0] - 0.05), g[-1][1])
        lines.append(ln)
    return lines


# ---- 2. translate, short enough to fit --------------------------------------------
TRANSLATE = """Translate film dialogue for dubbing. Reply with ONLY a JSON array, no prose.

Target: natural, everyday spoken {lang} as a family in Pakistan or India would say it.
For every item return {{"i": <same i>, "say": "...", "show": "..."}}:
- "say": the line in {script}, for a text-to-speech voice.
- "show": the same line in {show_script}, for subtitles.
- Same meaning, tone and humour; keep names as they are; no stage directions.
- It must fit in "seconds": at most {wps} words per second. Shorten if needed.

Lines:
{items}
"""


def extract_json(text: str) -> list:
    m = re.search(r"\[.*\]", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else None
    except ValueError:
        data = None
    if not isinstance(data, list):
        raise DubError(f"the translator did not return a JSON list: {text[:200]}")
    return data


def _by_i(rows: list) -> dict[int, dict]:
    return {int(x["i"]): x for x in rows
            if isinstance(x, dict) and str(x.get("i", "")).strip().lstrip("-").isdigit()}


def translate(lines: list[Line], lang: voice.Lang, script: str, writer, workdir: Path,
              fresh: bool = False) -> None:
    """Every line in the new language. A translation.json made for exactly these lines
    is used again (fix a line there by hand and run the dub again); --fresh asks anew."""
    todo = [(i, ln) for i, ln in enumerate(lines) if ln.text]
    show_script = "Roman Urdu (Urdu in English letters)" if lang.code == "ur" else (
        "Roman Hindi (Hindi in English letters)" if lang.code == "hi" else "the normal script")
    asked = [{"i": i, "speaker": ln.speaker, "line": ln.text, "seconds": ln.target} for i, ln in todo]
    f = workdir / "translation.json"
    got: dict[int, dict] = {}
    if not fresh and f.is_file():
        try:
            saved = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and saved.get("asked") == asked and saved.get("script") == script:
                got = _by_i(saved.get("lines") or [])
                log.info("translation reused from %s", f)
        except (OSError, ValueError):
            got = {}
    if any(i not in got or not str(got[i].get("say") or "").strip() for i, _ in todo):
        prompt = TRANSLATE.format(lang=lang.name, script=script, show_script=show_script,
                                  wps=WORDS_PER_S, items=json.dumps(asked, ensure_ascii=False, indent=0))
        reply = writer.write(prompt, workdir)
        (workdir / "translation_reply.txt").write_text(reply, encoding="utf-8")
        got = _by_i(extract_json(reply))
    missing = [i for i, _ in todo if i not in got or not str(got[i].get("say") or "").strip()]
    if missing:
        raise DubError(f"the translator skipped {len(missing)} line(s): {missing[:8]}")
    save_json(f, {"language": lang.name, "script": script, "asked": asked,
                  "lines": [{"i": i, "speaker": ln.speaker, "line": ln.text,
                             "say": str(got[i]["say"]).strip(), "show": str(got[i].get("show") or "").strip()}
                            for i, ln in todo]})
    for i, ln in todo:
        ln.say = str(got[i]["say"]).strip()
        ln.show = str(got[i].get("show") or ln.say).strip()


# ---- 3. voices --------------------------------------------------------------------
def offsets(lines: list[Line]) -> list[float]:
    """Where each clip starts in the joined film, in seconds."""
    out, t = [], 0.0
    for ln in lines:
        out.append(t)
        t += ln.duration
    return out


def own_voice(speaker: str, lines: list[Line], out: Path, vocals: Path | None = None) -> Path | None:
    """A character's own voice from the film: their spoken moments joined, up to 20 s.
    Taken from the separated voice track when there is one (no music or noise in the clone)."""
    parts, total = [], 0.0
    starts = offsets(lines)
    for ln, t0 in zip(lines, starts):
        if ln.speaker == speaker and ln.text and ln.end > ln.start:
            parts.append((ln, t0))
            total += ln.end - ln.start
            if total >= REF_MAX_S:
                break
    if not parts:
        return None
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for ln, t0 in parts:
        if vocals:
            cmd += ["-ss", f"{t0 + ln.start:.2f}", "-to", f"{t0 + ln.end:.2f}", "-i", str(vocals)]
        else:
            cmd += ["-ss", f"{ln.start:.2f}", "-to", f"{ln.end:.2f}", "-i", str(ln.clip)]
    joined = "".join(f"[{i}:a]" for i in range(len(parts)))
    cmd += ["-filter_complex", f"{joined}concat=n={len(parts)}:v=0:a=1,aresample=24000[a]",
            "-map", "[a]", "-ac", "1", str(out)]
    out.parent.mkdir(parents=True, exist_ok=True)
    run(cmd)
    return out


def references(lines: list[Line], choice: dict[str, str], workdir: Path,
               vocals: Path | None = None) -> dict[str, Path | None]:
    """Who speaks with which voice. `choice` maps a speaker to a voice name from the
    Voices tab; anyone not in it keeps their own voice from the film."""
    refs: dict[str, Path | None] = {}
    for sp in sorted({ln.speaker for ln in lines if ln.text}):
        name = choice.get(sp) or choice.get("*") or "original"
        refs[sp] = (voice.sample_for(name) if name != "original"
                    else own_voice(sp, lines, workdir / "refs" / f"{sp}.wav", vocals))
    return refs


def clean_tracks(spk, src: Path, out_dir: Path) -> tuple[Path | None, Path | None]:
    """(background without voices, voices only) for src, made once and kept in out_dir.
    (None, None) when the voice engine can't separate: the dub then turns the old voice down."""
    bg, vo = out_dir / "background.wav", out_dir / "vocals.wav"
    if bg.is_file() and vo.is_file() and bg.stat().st_mtime >= src.stat().st_mtime:
        return bg, vo
    sep = getattr(spk, "separate", None)
    if not sep:
        return None, None
    try:
        return sep(src, out_dir)
    except voice.VoiceError as e:
        log.warning("old voice not separated, turning it down instead: %s", e)
        return None, None


def mix_over(bed: Path, placed: list[tuple[Path, float]], total: float, out: Path) -> Path:
    """New lines laid over a voice-free background, each at its moment (seconds from the start)."""
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(bed)]
    graph = "[0:a]aresample=48000,aformat=channel_layouts=stereo[b];"
    mixes = ["[b]"]
    for k, (wav, t) in enumerate(placed, 1):
        cmd += ["-i", str(wav)]
        ms = int(round(t * 1000))
        graph += f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[d{k}];"
        mixes.append(f"[d{k}]")
    graph += "".join(mixes) + f"amix=inputs={len(mixes)}:duration=first:normalize=0,apad,atrim=0:{total:.3f}[a]"
    tmp = partial(out)
    run(cmd + ["-filter_complex", graph, "-map", "[a]", "-c:a", "aac", "-b:a", "192k", str(tmp)])
    tmp.replace(out)
    return out


def fit(src: Path, slot: float, max_speedup: float, out: Path, target: float | None = None) -> float:
    """Speed the line up (up to max_speedup) towards `target` (the original speech
    length) and cut it at the slot, so it never runs into the next shot. Returns its length."""
    dur = _probe_duration(src)
    tempo = min(max(dur / (target or slot), 1.0), max_speedup)
    af = [f"atempo={tempo:.3f}"] if tempo > 1.01 else []
    af += [f"atrim=0:{slot:.3f}", f"afade=t=out:st={max(0.0, slot - 0.08):.3f}:d=0.08",
           "aresample=48000", "aformat=channel_layouts=stereo"]
    run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-af", ",".join(af), str(out)])
    return min(dur / tempo, slot)


# ---- 4. sound and picture ------------------------------------------------------------
def clip_audio(ln: Line, out: Path, duck: float) -> Path:
    """The clip's sound at its exact length: the original, or the original with the
    old speech turned down and the new line laid in at the same moment."""
    # the old voice goes down for the new line, and also where the video model talked
    # without a scripted line, so no English is left under the new language
    end = ln.start + ln.slot if ln.wav else ln.end
    base = (f"[0:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"volume={duck}:enable='between(t,{max(0.0, ln.start - 0.05):.3f},{end:.3f})'[o];")
    if ln.wav:
        ms = int(ln.start * 1000)
        graph = (base + f"[1:a]adelay={ms}|{ms}[d];"
                 f"[o][d]amix=inputs=2:duration=first:normalize=0,apad,atrim=0:{ln.duration:.3f}[a]")
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(ln.clip), "-i", str(ln.wav)]
    elif ln.end > ln.start:
        graph = base + f"[o]apad,atrim=0:{ln.duration:.3f}[a]"
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(ln.clip)]
    else:
        graph = f"[0:a]aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{ln.duration:.3f}[a]"
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(ln.clip)]
    run(cmd + ["-filter_complex", graph, "-map", "[a]", "-c:a", "pcm_s16le", str(out)])
    return out


def join_audio(parts: list[Path], out: Path) -> Path:
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for p in parts:
        cmd += ["-i", str(p)]
    graph = "".join(f"[{i}:a]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=0:a=1[a]"
    run(cmd + ["-filter_complex", graph, "-map", "[a]", "-c:a", "aac", "-b:a", "192k", str(out)])
    return out


def partial(out: Path) -> Path:
    """Where a shared file is written first; renamed into place only when complete,
    so a stopped dub never leaves half a file that later languages would reuse."""
    return out.with_name(out.stem + ".part" + out.suffix)


def join_video(lines: list[Line], out: Path) -> Path:
    """The picture once, without sound; every language reuses it."""
    if out.is_file():
        return out
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for ln in lines:
        cmd += ["-i", str(ln.clip)]
    parts = "".join(f"[{i}:v]trim=0:{ln.duration:.3f},setpts=PTS-STARTPTS,{FRAME},fps=24,format=yuv420p[v{i}];"
                    for i, ln in enumerate(lines))
    graph = parts + "".join(f"[v{i}]" for i in range(len(lines))) + f"concat=n={len(lines)}:v=1:a=0[v]"
    tmp = partial(out)
    run(cmd + ["-filter_complex", graph, "-map", "[v]", "-c:v", "libx264", "-crf", "19",
               "-preset", "medium", "-an", str(tmp)])
    tmp.replace(out)
    return out


def mux(video: Path, tracks: list[tuple[Path, str, str]], out: Path, copy_video: bool = True) -> Path:
    """Picture plus one or more audio tracks, each tagged with its language."""
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(video)]
    for t, _, _ in tracks:
        cmd += ["-i", str(t)]
    cmd += ["-map", "0:v:0"]
    for i in range(len(tracks)):
        cmd += ["-map", f"{i + 1}:a:0"]
    cmd += ["-c:v", "copy" if copy_video else "libx264", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    for i, (_, iso, title) in enumerate(tracks):
        cmd += [f"-metadata:s:a:{i}", f"language={iso}", f"-metadata:s:a:{i}", f"title={title}"]
    cmd += ["-disposition:a:0", "default", "-movflags", "+faststart", str(out)]
    run(cmd)
    return out


def srt(lines: list[Line]) -> str:
    def ts(t: float) -> str:
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    out, t0, n = [], 0.0, 0
    for ln in lines:
        if ln.show:
            n += 1
            out.append(f"{n}\n{ts(t0 + ln.start)} --> {ts(t0 + min(ln.duration, ln.start + ln.slot))}\n{ln.show}\n")
        t0 += ln.duration
    return "\n".join(out)


# ---- the whole job ---------------------------------------------------------------------
def _sha(p: Path | None) -> str:
    return hashlib.sha1(p.read_bytes()).hexdigest()[:16] if p and p.is_file() else ""


def speak_all(lines: list[Line], lang: voice.Lang, spk: voice.Speaker, refs: dict, work: Path,
              max_speedup: float, lo: float = 0.35, hi: float = 0.85, fresh: bool = False) -> None:
    """Speak every new line. A line spoken before with the same words, voice, engine and
    length is used again, so a dub that stopped half way carries on where it was."""
    rep = jobs.reporter()
    todo = sum(1 for x in lines if x.say)
    done = reused = 0
    ref_sha = {sp: _sha(r) for sp, r in refs.items()}
    for i, ln in enumerate(lines):
        if not ln.say:
            continue
        done += 1
        rep.step("Speaking line", done, todo, lo, hi, ln.show[:80])
        kw = {}
        if getattr(spk, "takes_duration", False):
            kw["duration"] = ln.target             # start and stop with the original mouth movement
        raw_path = work / "tts" / f"{i:03d}_raw.wav"
        key = {"say": ln.say, "lang": lang.code, "voice": ref_sha.get(ln.speaker, ""), "engine": spk.name,
               "model": getattr(spk, "model", ""), "duration": kw.get("duration")}
        key_file = raw_path.with_suffix(".json")
        try:
            same = (not fresh and raw_path.is_file() and raw_path.read_bytes()[:4] == b"RIFF"
                    and json.loads(key_file.read_text(encoding="utf-8")) == key)
        except (OSError, ValueError):
            same = False
        if same:
            raw = raw_path
            reused += 1
        else:
            raw = spk.speak(ln.say, lang, refs.get(ln.speaker), raw_path, **kw)
            save_json(key_file, key)
        ln.wav = work / "tts" / f"{i:03d}.wav"
        took = fit(raw, ln.slot, max_speedup, ln.wav, ln.target)
        log.info("dub %02d %s: %.1fs in a %.1fs slot: %s", i, ln.speaker, took, ln.slot, ln.show[:70])
    if reused:
        log.info("%d of %d lines were already spoken in an earlier run and used again", reused, todo)


def dub_film(eng: Engine, s: config.Settings, workdir: Path, state: dict, language: str,
             choice: dict[str, str], writer_name: str = "", fresh: bool = False) -> DubResult:
    lang = voice.lang_for(language)
    spk = voice.make(s)
    missing = spk.ready()
    if missing:
        raise DubError(missing)
    rep = jobs.reporter()
    rep.set(folder=str(workdir), title=f"{state.get('title') or 'film'} -> {language}")
    layout.organize(workdir, state)          # an older film folder moves into the layout first
    work = layout.work(workdir, "dub", lang_slug(language))
    final = layout.final(workdir)
    rep.stage("Reading the shot list", 0.01)
    lines = film_lines(eng, state["pid"], Transcriber(), cache=layout.work(workdir, "dub") / "lines.json")
    log.info("dub: %d clips, %d with dialogue, to %s with %s", len(lines), sum(1 for x in lines if x.text),
             language, spk.name)
    # the film's own sound, joined once; every language reuses it
    original = layout.audio(workdir) / "original.m4a"
    if not original.is_file():
        orig_lines = [Line(x.clip, x.duration) for x in lines]
        join_audio([clip_audio(x, work / f"orig_{i:03d}.wav", 1.0) for i, x in enumerate(orig_lines)],
                   partial(original)).replace(original)
    rep.stage("Taking the old voices out of the background", 0.25)
    bg, vocals = clean_tracks(spk, original, layout.audio(workdir))
    name = writer_name or s.story_writer or s.writer
    writer = writers.make(name, s.claude_model, s.codex_model, s.writer_timeout_s, **s.ollama_kwargs())
    rep.stage(f"Translating with {name}", 0.3)
    translate(lines, lang, spk.script_for(lang), writer, work, fresh)
    rep.stage("Picking voices", 0.34)
    refs = references(lines, choice, work, vocals)
    try:
        speak_all(lines, lang, spk, refs, work, s.dub_max_speedup, fresh=fresh)
    finally:
        getattr(spk, "close", lambda: None)()

    title = re.sub(r'[:\\/*?"<>|]', "", state.get("title") or "film").strip().replace(" ", "_")
    rep.stage("Mixing the new sound into the film", 0.86)
    video = join_video(lines, layout.work(workdir, "dub") / "picture.mp4")
    track = work / f"{lang_slug(language)}.m4a"
    if bg:
        # the new voices over the background alone: nothing of the old voice is left
        mix_over(bg, [(x.wav, t0 + x.start) for x, t0 in zip(lines, offsets(lines)) if x.wav],
                 sum(x.duration for x in lines), track)
    else:
        join_audio([clip_audio(x, work / f"mix_{i:03d}.wav", s.dub_duck) for i, x in enumerate(lines)], track)
    out = mux(video, [(track, ISO3.get(lang.code, "und"), language)], final / f"{title}_{lang_slug(language)}.mp4")
    sub = out.with_suffix(".srt")
    sub.write_text(srt(lines), encoding="utf-8")

    dubs = dict(state.get("dubs") or {})
    dubs[language] = {"video": str(out), "srt": str(sub), "track": str(track), "iso": ISO3.get(lang.code, "und")}
    tracks = [(original, "und", "Original")] + [(Path(d["track"]), d.get("iso", "und"), k)
                                               for k, d in dubs.items() if Path(d["track"]).is_file()]
    multi = mux(video, tracks, final / f"{title}_all-languages.mp4")
    res = DubResult(language, str(out), str(sub), str(multi), lines=sum(1 for x in lines if x.wav))
    mode = state.get("shorts_mode") or s.shorts_mode
    if mode and mode != "off":
        rep.stage("Making the vertical copy", 0.95)
        try:
            res.shorts = str(shorts.make(out, mode, out.with_name(out.stem + "_shorts.mp4")))
            dubs[language]["shorts"] = res.shorts
        except shorts.ShortsError as e:
            res.notes.append(f"vertical copy failed: {e}")
    state["dubs"] = dubs
    state["multi_audio"] = str(multi)
    return res


def dub_video(s: config.Settings, src: Path, language: str, voice_choice: str, out_dir: Path,
              writer_name: str = "", fresh: bool = False) -> DubResult:
    """Your own recording (you talking to camera) in another language, in your voice."""
    lang = voice.lang_for(language)
    spk = voice.make(s)
    missing = spk.ready()
    if missing:
        raise DubError(missing)
    rep = jobs.reporter()
    rep.set(folder=str(out_dir), title=f"{src.name} -> {language}")
    work = out_dir / f"{src.stem}_{lang_slug(language)}_work"
    work.mkdir(parents=True, exist_ok=True)
    rep.stage("Listening to the video", 0.03)
    lines = video_lines(src, Transcriber())
    rep.stage("Taking your voice out of the background", 0.2)
    bg, vocals = clean_tracks(spk, src, work)
    name = writer_name or s.story_writer or s.writer
    writer = writers.make(name, s.claude_model, s.codex_model, s.writer_timeout_s, **s.ollama_kwargs())
    rep.stage(f"Translating with {name}", 0.25)
    translate(lines, lang, spk.script_for(lang), writer, work, fresh)
    if voice_choice and voice_choice != "original":
        ref = voice.sample_for(voice_choice)
    else:
        # the speaker's own voice from the video (the clean voice track when there is one)
        ref = voice.add_voice("tmp", vocals or src, root=work)
    try:
        speak_all(lines, lang, spk, {"speaker": ref}, work, s.dub_max_speedup, fresh=fresh)
    finally:
        getattr(spk, "close", lambda: None)()
    rep.stage("Mixing the new sound into the video", 0.88)
    dur = _probe_duration(src)
    track = work / f"{lang_slug(language)}.m4a"
    if bg:
        mix_over(bg, [(ln.wav, ln.start) for ln in lines if ln.wav], dur, track)
        return _finish_video(src, lines, lang, language, track, out_dir)
    # one audio track: the original under everything, ducked while each new line plays
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(src)]
    duck = "+".join(f"between(t,{ln.start:.3f},{ln.start + ln.slot:.3f})" for ln in lines if ln.wav) or "0"
    graph = f"[0:a]aresample=48000,aformat=channel_layouts=stereo,volume={s.dub_duck}:enable='{duck}'[o];"
    mixes = ["[o]"]
    k = 1
    for ln in lines:
        if ln.wav:
            cmd += ["-i", str(ln.wav)]
            ms = int(ln.start * 1000)
            graph += f"[{k}:a]adelay={ms}|{ms}[d{k}];"
            mixes.append(f"[d{k}]")
            k += 1
    graph += "".join(mixes) + f"amix=inputs={len(mixes)}:duration=first:normalize=0,atrim=0:{dur:.3f}[a]"
    run(cmd + ["-filter_complex", graph, "-map", "[a]", "-c:a", "aac", "-b:a", "192k", str(track)])
    return _finish_video(src, lines, lang, language, track, out_dir)


def _finish_video(src: Path, lines: list[Line], lang: voice.Lang, language: str, track: Path,
                  out_dir: Path) -> DubResult:
    out = out_dir / f"{src.stem}_{lang_slug(language)}.mp4"
    mux(src, [(track, ISO3.get(lang.code, "und"), language)], out)
    multi = mux(src, [(src, "und", "Original"), (track, ISO3.get(lang.code, "und"), language)],
                out_dir / f"{src.stem}_with-{lang_slug(language)}.mp4")
    sub = out.with_suffix(".srt")
    sub.write_text(srt_flat(lines), encoding="utf-8")
    return DubResult(language, str(out), str(sub), str(multi), lines=sum(1 for x in lines if x.wav))


def srt_flat(lines: list[Line]) -> str:
    """Subtitles for one continuous video (times are already absolute)."""
    def ts(t: float) -> str:
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    return "\n".join(f"{n}\n{ts(ln.start)} --> {ts(ln.start + ln.slot)}\n{ln.show}\n"
                     for n, ln in enumerate((x for x in lines if x.show), 1))
