"""Vertical 9:16 copies for YouTube Shorts / Reels / TikTok.

The engine renders landscape only. Three ways to make 1080x1920:
  smart - per cut, framed on the faces (kino.avatar runs the engine's face
          detector): one face or a close pair fills the screen; a wider pair gets a
          3:4 window with short blurred bands; two people far apart are stacked
          (left person on top, each in half the screen); a group of 3 or more
          keeps the whole frame.
          Added 4 Dec 2026: on the Anorexia reel the blur copy left two small
          faces in a strip in the middle of the phone.
  blur  - the full landscape frame in the middle, a blurred zoom of it behind
          (nothing is cut off)
  crop  - centre crop of the frame scaled up (fills the screen; anything at the
          sides is lost)
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger("kino.shorts")
# a hung ffmpeg (seen twice in the engine) must end the job, not freeze it forever
FFMPEG_TIMEOUT_S = 3600


W, H = 1080, 1920
MODES = ("smart", "blur", "crop")


class ShortsError(RuntimeError):
    pass


def video_filter(mode: str) -> str:
    if mode == "blur":
        return (f"[0:v]split[a][b];"
                f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:2,eq=brightness=-0.08[bg];"
                f"[b]scale={W}:-2[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
    if mode == "crop":
        return f"[0:v]scale=-2:{H},crop={W}:{H},format=yuv420p[v]"
    raise ShortsError(f"unknown shorts mode '{mode}' ({', '.join(MODES)})")


BG = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:2,eq=brightness=-0.08")
FACE_MIN = 0.07          # faces smaller than this share of the frame height are background people
SCENE = 0.3              # ffmpeg scene-change score that counts as a cut


def stack_windows(faces: list[list[float]], w: int, h: int) -> list[tuple[int, int, int, int]]:
    """Two 9:8 windows (cw, ch, x, y), one around each of the two biggest faces,
    left one first; each fills half the phone screen."""
    two = sorted(sorted(faces, key=lambda f: f[3] - f[1], reverse=True)[:2], key=lambda f: f[0])
    ch = int(h * 0.75) // 2 * 2
    cw = min(w // 2, ch * 9 // 8) // 2 * 2
    ch = (cw * 8 // 9) // 2 * 2
    out = []
    for f in two:
        cx, cy = (f[0] + f[2]) / 2, (f[1] + f[3]) / 2
        x = int(min(max(cx - cw / 2, 0), w - cw)) // 2 * 2
        y = int(min(max(cy - ch * 0.42, 0), h - ch)) // 2 * 2      # a little headroom
        out.append((cw, ch, x, y))
    return out


def layout_for(faces: list[list[float]], w: int, h: int) -> tuple[str, int, int]:
    """(kind, crop width, crop x) for one cut. kind: fill (9:16 crop), tall
    (3:4 crop over a blurred band), stack (two people, see stack_windows) or
    blur (whole frame)."""
    fill = (h * 9 // 16) // 2 * 2
    tall = (h * 3 // 4) // 2 * 2
    big = [f for f in faces if (f[3] - f[1]) >= FACE_MIN * h]
    if not big:
        return "tall", tall, (w - tall) // 2
    pad = max(f[2] - f[0] for f in big) * 0.25
    x1 = max(0.0, min(f[0] for f in big) - pad)
    x2 = min(float(w), max(f[2] for f in big) + pad)
    cx = (x1 + x2) / 2
    for kind, cw in (("fill", fill), ("tall", tall)):
        if x2 - x1 <= cw:
            x = int(min(max(cx - cw / 2, 0), w - cw)) // 2 * 2
            return kind, cw, x
    if len(big) == 2 or (len(big) > 2 and _two_people(big)):
        return "stack", 0, 0
    return "blur", w, 0


def _two_people(faces: list[list[float]]) -> bool:
    """Boxes from several sample frames of one cut: two people when they fall in
    two groups by x (the same person found in each frame)."""
    xs = sorted((f[0] + f[2]) / 2 for f in faces)
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    big = max(gaps) if gaps else 0
    width = max(f[2] - f[0] for f in faces)
    return big > width * 1.5 and sum(1 for g in gaps if g > width * 1.5) == 1


def segment_filter(kind: str, cw: int, x: int, h: int, windows: list | None = None) -> str:
    if kind == "stack" and windows and len(windows) == 2:
        (aw, ah, ax, ay), (bw, bh, bx, by) = windows
        half = H // 2
        return (f"[0:v]split[a][b];[a]crop={aw}:{ah}:{ax}:{ay},scale={W}:{half}[top];"
                f"[b]crop={bw}:{bh}:{bx}:{by},scale={W}:{half}[bot];"
                f"[top][bot]vstack,drawbox=x=0:y={half - 3}:w={W}:h=6:color=white@0.9:t=fill,"
                f"setsar=1,format=yuv420p[v]")
    if kind == "fill":
        return f"[0:v]crop={cw}:{h}:{x}:0,scale={W}:{H},setsar=1,format=yuv420p[v]"
    if kind == "tall":
        th = W * 4 // 3
        return (f"[0:v]split[a][b];[a]{BG}[bg];[b]crop={cw}:{h}:{x}:0,scale={W}:{th}[fg];"
                f"[bg][fg]overlay=0:(H-h)/2,setsar=1,format=yuv420p[v]")
    return video_filter("blur").replace("format=yuv420p[v]", "setsar=1,format=yuv420p[v]")


def probe(src: Path, ffmpeg: str = "ffmpeg") -> tuple[float, int, int, list[float]]:
    """(duration, width, height, cut times) from one ffmpeg pass."""
    proc = subprocess.run([ffmpeg, "-hide_banner", "-i", str(src), "-an", "-vf",
                           f"select='gt(scene,{SCENE})',showinfo", "-f", "null", "-"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=FFMPEG_TIMEOUT_S)
    err = proc.stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    m = re.search(r"Video: .*?, (\d{2,5})x(\d{2,5})", err)
    w, h = (int(m.group(1)), int(m.group(2))) if m else (1280, 720)
    cuts = sorted({round(float(t), 3) for t in re.findall(r"pts_time:([\d.]+)", err)})
    return dur, w, h, [t for t in cuts if 0.2 < t < dur - 0.2]


def plan(src: Path, ffmpeg: str = "ffmpeg") -> list[dict]:
    """The cuts of a video with the framing of each: [{start, end, kind, cw, x}]."""
    from . import avatar
    dur, w, h, cuts = probe(src, ffmpeg)
    if dur <= 0:
        raise ShortsError(f"cannot read the length of {src}")
    edges = [0.0, *cuts, dur]
    segs = [{"start": a, "end": b} for a, b in zip(edges, edges[1:]) if b - a > 0.04]
    times = []
    for g in segs:
        a, b = g["start"], g["end"]
        g["t"] = [a + (b - a) * f for f in ((0.5,) if b - a < 0.6 else (0.2, 0.5, 0.8))]
        times += g["t"]
    found = avatar.face_tool("boxes", str(src), *[f"{t:.3f}" for t in times]) or []
    by_t = {round(float(r["t"]), 3): r.get("faces") or [] for r in found}
    for g in segs:
        faces = [f for t in g["t"] for f in by_t.get(round(t, 3), [])]
        g["kind"], g["cw"], g["x"] = layout_for(faces, w, h)
        g["h"] = h
        if g["kind"] == "stack":
            people = faces
            if len([f for f in faces if (f[3] - f[1]) >= FACE_MIN * h]) > 2:
                # several frames: one box per person, the mean of their group
                xs = sorted(faces, key=lambda f: (f[0] + f[2]) / 2)
                gaps = [((b[0] + b[2]) - (a[0] + a[2])) / 2 for a, b in zip(xs, xs[1:])]
                cut = gaps.index(max(gaps)) + 1
                people = [[sum(f[i] for f in grp) / len(grp) for i in range(4)] for grp in (xs[:cut], xs[cut:])]
            g["windows"] = stack_windows(people, w, h)
    if not found:
        log.warning("no face data (engine Python missing?): vertical copy keeps the whole frame")
        for g in segs:
            g["kind"], g["cw"], g["x"] = "blur", w, 0
    return segs


def make_smart(src: Path, dst: Path, ffmpeg: str = "ffmpeg") -> Path:
    """Each cut framed on its faces, joined, with the source's own sound."""
    segs = plan(src, ffmpeg)
    tmp = Path(tempfile.mkdtemp(prefix="kino-smart-", dir=str(dst.parent)))
    try:
        parts = []
        for i, g in enumerate(segs):
            part = tmp / f"p{i:04d}.mp4"
            cmd = [ffmpeg, "-v", "error", "-y", "-ss", f"{g['start']:.3f}"]
            if i < len(segs) - 1:
                cmd += ["-to", f"{g['end']:.3f}"]
            cmd += ["-i", str(src), "-an", "-filter_complex", segment_filter(g["kind"], g["cw"], g["x"], g["h"], g.get("windows")),
                    "-map", "[v]", "-c:v", "libx264", "-crf", "20", "-preset", "medium", str(part)]
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=FFMPEG_TIMEOUT_S)
            if proc.returncode != 0:
                raise ShortsError(f"ffmpeg failed on cut {i + 1}: {proc.stderr[-400:]}")
            parts.append(part)
        lst = tmp / "list.txt"
        lst.write_text("".join(f"file '{q.name}'\n" for q in parts), encoding="utf-8")
        proc = subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                               "-i", str(src), "-map", "0:v", "-map", "1:a?", "-c:v", "copy", "-c:a", "aac",
                               "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(dst)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=FFMPEG_TIMEOUT_S)
        if proc.returncode != 0:
            raise ShortsError(f"ffmpeg join failed: {proc.stderr[-400:]}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    kinds = [g["kind"] for g in segs]
    log.info("shorts (smart): %d cuts, %d full screen, %d 3:4, %d stacked pairs, %d whole frame: %s",
             len(segs), kinds.count("fill"), kinds.count("tall"), kinds.count("stack"), kinds.count("blur"), dst)
    return dst


def command(src: Path, dst: Path, mode: str = "blur", ffmpeg: str = "ffmpeg") -> list[str]:
    return [ffmpeg, "-v", "error", "-y", "-i", str(src),
            "-filter_complex", video_filter(mode), "-map", "[v]", "-map", "0:a?",
            "-c:v", "libx264", "-crf", "21", "-preset", "medium",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(dst)]


def make(src: Path, mode: str = "blur", dst: Path | None = None, ffmpeg: str = "ffmpeg") -> Path:
    """Write <name>_shorts.mp4 next to the source (or to dst) and return its path."""
    src = Path(src)
    if not src.exists():
        raise ShortsError(f"{src} not found")
    dst = Path(dst) if dst else src.with_name(f"{src.stem}_shorts.mp4")
    if mode == "smart":
        try:
            return make_smart(src, dst, ffmpeg)
        except subprocess.TimeoutExpired as e:
            raise ShortsError(f"ffmpeg did not finish in {FFMPEG_TIMEOUT_S // 60} min") from e
    try:
        proc = subprocess.run(command(src, dst, mode, ffmpeg), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=FFMPEG_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        raise ShortsError(f"ffmpeg did not finish in {FFMPEG_TIMEOUT_S // 60} min") from e
    if proc.returncode != 0:
        raise ShortsError(f"ffmpeg failed: {proc.stderr[-600:]}")
    log.info("shorts (%s): %s", mode, dst)
    return dst
