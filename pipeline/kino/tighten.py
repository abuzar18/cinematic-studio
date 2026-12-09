"""Tight cuts: the edit style of fast dialogue Shorts.

Each rendered shot is ~5 s, but its line takes 2-3 s. Viral desi dialogue
Shorts cut every clip down to the moment the line is spoken and hard-cut the
next clip straight after it, with no dead air. This module does that locally:

1. faster-whisper (already on this PC, model cached) finds where speech starts
   and ends in each clip, word by word, in any language (Urdu/Hindi included).
2. Each clip is trimmed to that window plus a little padding. A clip with no
   speech (an action or reaction shot) keeps its first few seconds.
3. The pieces are joined with hard cuts into <title>_tight.mp4, with an .srt
   caption file timed to the new edit (upload it to YouTube as subtitles).

Runs on the CPU, after the render, so it never competes with the GPU.
"""

from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("kino.tighten")
# a hung ffmpeg (seen twice in the engine) must end the job, not freeze it forever
FFMPEG_TIMEOUT_S = 3600



class TightenError(RuntimeError):
    pass


@dataclass
class Window:
    start: float
    end: float
    words: list[tuple[float, float, str]] = field(default_factory=list)   # times inside the clip

    @property
    def length(self) -> float:
        return self.end - self.start


def choose_window(words: list[tuple[float, float, str]], duration: float, pad_before: float = 0.2,
                  pad_after: float = 0.35, min_len: float = 1.2, silent_max: float = 3.0) -> Window:
    """The part of a clip to keep. Speech: first word to last word plus padding,
    at least min_len long. No speech: the first silent_max seconds."""
    if not words:
        return Window(0.0, min(duration, silent_max))
    start = max(0.0, words[0][0] - pad_before)
    end = min(duration, words[-1][1] + pad_after)
    if end - start < min_len:                         # too short to read: widen around the speech
        grow = (min_len - (end - start)) / 2
        start, end = max(0.0, start - grow), min(duration, end + grow)
    return Window(start, end, words)


def _probe_duration(clip: Path, ffprobe: str = "ffprobe") -> float:
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(clip)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except subprocess.TimeoutExpired as e:
        raise TightenError(f"ffprobe did not answer for {clip.name}") from e
    try:
        return float(json.loads(out.stdout)["format"]["duration"])
    except (ValueError, KeyError) as e:
        raise TightenError(f"cannot read duration of {clip}") from e


class Transcriber:
    """faster-whisper, loaded once. language "" = detect per clip."""

    def __init__(self, model: str = "large-v3-turbo", language: str = "", device: str = "cpu") -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as e:
            raise TightenError("faster-whisper is not installed: pip install faster-whisper") from e
        self.language = language or None
        self.model = WhisperModel(model, device=device, compute_type="int8")

    def words(self, clip: Path) -> list[tuple[float, float, str]]:
        segments, _ = self.model.transcribe(str(clip), language=self.language, word_timestamps=True,
                                            vad_filter=True, beam_size=1, condition_on_previous_text=False)
        out = []
        for seg in segments:
            # Whisper invents stock phrases ("see you next time") over music or silence
            if getattr(seg, "no_speech_prob", 0.0) > 0.6 or is_phantom(seg.text):
                continue
            for w in seg.words or []:
                if w.word.strip() and getattr(w, "probability", 1.0) >= 0.35:
                    out.append((float(w.start), float(w.end), w.word.strip()))
        return out


PHANTOMS = ("see you next time", "thanks for watching", "thank you for watching", "subscribe",
            "like and share", "see you in the next", "bye bye", "please like")


def is_phantom(text: str) -> bool:
    t = " ".join(str(text).lower().split())
    return any(p in t for p in PHANTOMS)


def _ts(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def srt_for(windows: list[Window], max_words: int = 7, texts: list[str] | None = None) -> str:
    """Captions for the tightened edit, a few words per card.

    texts (one per clip, "" for a clip with no scripted line): the script's own words,
    timed by where Whisper heard speech. Whisper writes Urdu in Hindi letters and
    mishears names, so a film with a script never shows Whisper's words. Without
    texts (a video with no script), Whisper's words are the captions."""
    cards: list[tuple[float, float, str]] = []
    offset = 0.0
    for i, w in enumerate(windows):
        if texts is not None:
            said = (texts[i] if i < len(texts) else "").split()
            if said:
                a = offset + (max(0.0, w.words[0][0] - w.start) if w.words else 0.0)
                b = offset + (min(w.length, w.words[-1][1] - w.start) if w.words else w.length)
                if b - a < 0.8:                         # too short to read
                    b = min(offset + w.length, a + 0.8)
                step, start = (b - a) / len(said), a
                for k in range(0, len(said), max_words):
                    chunk = said[k:k + max_words]
                    end = start + step * len(chunk)
                    cards.append((start, end, " ".join(chunk)))
                    start = end
        else:
            for k in range(0, len(w.words), max_words):
                chunk = w.words[k:k + max_words]
                a = offset + max(0.0, chunk[0][0] - w.start)
                b = offset + min(w.length, chunk[-1][1] - w.start)
                if b > a:
                    cards.append((a, b, " ".join(x[2] for x in chunk)))
        offset += w.length
    return "\n".join(f"{n}\n{_ts(a)} --> {_ts(b)}\n{txt}\n" for n, (a, b, txt) in enumerate(cards, 1))


def labels_srt(windows: list[Window], labels: list[str]) -> str:
    """One card per run of clips that share a label (a scene's \"Screen text\"), shown
    for the whole time those clips play in the cut. labels: one per clip, \"\" = none."""
    cards: list[list] = []
    offset = 0.0
    for i, w in enumerate(windows):
        text = labels[i] if i < len(labels) else ""
        if text and cards and cards[-1][2] == text and abs(cards[-1][1] - offset) < 1e-6:
            cards[-1][1] = offset + w.length
        elif text:
            cards.append([offset, offset + w.length, text])
        offset += w.length
    return "\n".join(f"{n}\n{_ts(a)} --> {_ts(b)}\n{txt}\n" for n, (a, b, txt) in enumerate(cards, 1))


def save_windows(windows: list[Window], path: Path) -> None:
    """The trim of every clip, so the captions can be written again later (other
    words, other card size) without listening to the clips again."""
    path.write_text(json.dumps([{"start": w.start, "end": w.end, "words": w.words} for w in windows]),
                    encoding="utf-8")


def load_windows(path: Path) -> list[Window]:
    return [Window(float(x["start"]), float(x["end"]), [tuple(v) for v in x.get("words") or []])
            for x in json.loads(path.read_text(encoding="utf-8"))]


# Every clip goes into one fixed frame: LTX 720p is 1280x704, H3 close-ups 1280x726,
# and concat refuses clips of different sizes.
FRAME = "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,setsar=1"


def first_error(stderr: str, n: int = 3) -> str:
    """The first few lines of ffmpeg's error output: the cause, not the cascade after it."""
    lines = [ln.strip() for ln in stderr.splitlines() if ln.strip()]
    return " | ".join(lines[:n])[:600] or "no error text"


def tighten(clips: list[Path], out: Path, transcriber: Transcriber | None = None, pad_before: float = 0.2,
            pad_after: float = 0.35, silent_max: float = 3.0, ffmpeg: str = "ffmpeg",
            texts: list[str] | None = None, windows_file: Path | None = None) -> dict:
    """Trim every clip to its spoken moment and hard-cut them into `out`.
    texts: the scripted line of each clip (same order as clips), used for the captions.
    Returns {"video", "srt", "seconds", "clips"}."""
    if texts is not None:
        texts = [t for c, t in zip(clips, texts) if c and Path(c).is_file()]
    clips = [Path(c) for c in clips if c and Path(c).is_file()]
    if not clips:
        raise TightenError("no rendered clips to cut")
    tr = transcriber or Transcriber()
    windows: list[Window] = []
    for c in clips:
        dur = _probe_duration(c)
        win = choose_window(tr.words(c), dur, pad_before, pad_after, silent_max=silent_max)
        log.info("tight: %s %.1fs -> %.1f-%.1fs (%d words)", c.name, dur, win.start, win.end, len(win.words))
        windows.append(win)

    inputs, parts = [], []
    for i, (c, w) in enumerate(zip(clips, windows)):
        inputs += ["-i", str(c)]
        parts.append(f"[{i}:v]trim=start={w.start:.3f}:end={w.end:.3f},setpts=PTS-STARTPTS,"
                     f"{FRAME},fps=24,format=yuv420p[v{i}];"
                     f"[{i}:a]atrim=start={w.start:.3f}:end={w.end:.3f},asetpts=PTS-STARTPTS,"
                     f"aresample=48000,aformat=channel_layouts=stereo[a{i}];")
    joined = "".join(f"[v{i}][a{i}]" for i in range(len(clips)))
    graph = "".join(parts) + f"{joined}concat=n={len(clips)}:v=1:a=1[v][a]"
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-crf", "19", "-preset", "medium", "-c:a", "aac", "-b:a", "192k",
           "-movflags", "+faststart", str(out)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=FFMPEG_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        raise TightenError(f"ffmpeg did not finish in {FFMPEG_TIMEOUT_S // 60} min") from e
    if proc.returncode != 0:
        raise TightenError(f"ffmpeg failed: {first_error(proc.stderr)}")
    srt = out.with_suffix(".srt")
    srt.write_text(srt_for(windows, texts=texts), encoding="utf-8")
    if windows_file:
        save_windows(windows, windows_file)
    secs = sum(w.length for w in windows)
    log.info("tight cut: %d clips, %.1f s -> %s", len(clips), secs, out)
    return {"video": str(out), "srt": str(srt), "seconds": round(secs, 1), "clips": len(clips)}
