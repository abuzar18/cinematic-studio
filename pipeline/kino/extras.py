"""Extras: what goes around and on top of a finished video, ready to post.

  Pictures  intro      a picture or a short clip before the film (a title card, a channel opener)
            outro      a picture or a short clip after it (an end banner: who made it, a handle)
            side       a picture shown small, framed, in a corner for the whole video
                       (the "thumbnail" look: the expert, the product, the channel face)
            logo       a small picture in a corner the whole time (no frame), the watermark;
                       logo_opacity makes it (and the brand text) see-through
            channel_icon  the end card: over the last seconds the channel's icon pops in,
                       round with a white ring, with the channel name and a Subscribe
                       button (endcard = center, over a dimmed picture, or corner)
  Text      brand      a small name or @handle in the logo's corner the whole time
            subtitles  the spoken lines, from the .srt next to the video (the script's words);
                       subtitle_style "pop" lights each word up as it is said
            caption    one line on screen the whole time (a credit, a handle, a topic)
            hook       big words in the first seconds ("Wait for the end!")
            cta        words in the last seconds of the film ("Follow for part 2")
            progress   a thin bar along the bottom that fills as the video plays
  Sound     music      a track under the film, quieter whenever someone speaks
            loudness   the whole copy brought to YouTube's level (-14 LUFS); on by default
            clean_voice  rumble and hiss taken out, speech evened out
  Picture   polish     a touch more contrast, colour and sharpness on the film itself
  Posting   cover      a cover picture to upload as the thumbnail: 1280x720 for the normal
                       video and 1080x1920 for the Short, from a picture or the best frame,
                       with big words on it if given
            posting    a title, a description and hashtags written by the AI writer

The film itself is never touched: every finished video (the film, the fast cut,
the vertical copy, every language) gets a copy named <name>_post.mp4 next to it.
A picture is fitted to the video's own size (a 16:9 film or a 9:16 Short) over a
blurred copy of itself, so a square or vertical banner never gets cut off. Text
goes through libass (with HarfBuzz and FriBidi), so Urdu script joins and runs
right to left like it should. The video model never sees any of this: it cannot
draw text, and a picture given to it would be redrawn, not shown as it is.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Callable

log = logging.getLogger("kino.extras")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
POSITIONS = ("top", "bottom")
CORNERS = ("top-right", "top-left", "bottom-right", "bottom-left")
SIDE_SIZES = {"small": 0.22, "medium": 0.30, "large": 0.38}      # of the video's short side
MUSIC_LEVELS = {"low": -22.0, "medium": -17.0, "high": -13.0}    # dB under the film's own sound
COVERS = ("", "frame", "picture")
ENDCARDS = ("center", "corner")
SUBTITLE_STYLES = ("classic", "pop")
FFMPEG_TIMEOUT_S = 3600
POST_SUFFIX = "_post"
FADE_S = 0.4
LOUDNESS = "loudnorm=I=-14:TP=-1.5:LRA=11"                       # YouTube plays at about -14 LUFS


class ExtrasError(RuntimeError):
    """Extras could not be added; the video without them is still there."""


def _clean(text: object, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


@dataclass
class Extras:
    intro: str = ""
    intro_s: float = 3.0
    outro: str = ""
    outro_s: float = 4.0
    subtitles: bool = False
    caption: str = ""
    caption_pos: str = "top"
    logo: str = ""
    logo_pos: str = "top-right"
    side: str = ""
    side_pos: str = "bottom-right"
    side_size: str = "medium"
    hook: str = ""
    hook_s: float = 3.0
    cta: str = ""
    cta_s: float = 3.0
    progress: bool = False
    music: str = ""
    music_level: str = "low"
    loudness: bool = True
    cover: str = ""
    cover_pic: str = ""
    cover_text: str = ""
    posting: bool = False
    brand: str = ""
    logo_opacity: int = 100
    channel_icon: str = ""
    channel_name: str = ""
    endcard: str = "center"
    endcard_s: float = 4.0
    subscribe_text: str = "Subscribe"
    subtitle_style: str = "classic"
    polish: bool = False
    clean_voice: bool = False
    # scene number -> short words shown while that scene plays ("Social Withdrawal"),
    # from a script's "Screen text:" lines; timed by the fast cut (<video>.labels.srt)
    labels: dict = field(default_factory=dict)

    def video_changes(self) -> bool:
        """Anything that needs a new video copy (a cover or posting text alone does not)."""
        return bool(self.subtitles or self.labels or self.extra_changes())

    def extra_changes(self) -> bool:
        """Changes other than subtitles (a video without an .srt still gets these)."""
        return bool(self.intro or self.outro or self.caption.strip() or self.logo or self.brand.strip()
                    or self.side or self.hook.strip() or self.cta.strip() or self.progress or self.music
                    or self.channel_icon or self.polish or self.clean_voice)

    def any(self) -> bool:
        return self.video_changes() or bool(self.cover) or bool(self.posting)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Extras":
        names = {f.name for f in fields(cls)}
        e = cls(**{k: v for k, v in (d or {}).items() if k in names})
        e.check()
        return e

    def check(self) -> None:
        """Refuse what cannot work before any rendering starts."""
        for name in ("intro", "outro"):
            p = getattr(self, name)
            if p:
                if Path(p).suffix.lower() not in IMAGE_EXTS | VIDEO_EXTS:
                    raise ExtrasError(f"{name}: use a picture (png, jpg, webp) or a video (mp4, mov, mkv, webm)")
                if not Path(p).is_file():
                    raise ExtrasError(f"{name}: {p} not found")
            secs = float(getattr(self, f"{name}_s"))
            if not 1 <= secs <= 15:
                raise ExtrasError(f"{name}: show it for 1 to 15 seconds")
        for name in ("logo", "side", "cover_pic", "channel_icon"):
            p = getattr(self, name)
            if p and (Path(p).suffix.lower() not in IMAGE_EXTS or not Path(p).is_file()):
                raise ExtrasError(f"{name.replace('_', ' ')}: use a png, jpg or webp picture that exists")
        if self.endcard not in ENDCARDS:
            raise ExtrasError("end card: center or corner")
        if not 2 <= float(self.endcard_s) <= 10:
            raise ExtrasError("end card: show it for 2 to 10 seconds")
        if not 20 <= int(self.logo_opacity) <= 100:
            raise ExtrasError("watermark: 20 to 100 % visible")
        if self.subtitle_style not in SUBTITLE_STYLES:
            raise ExtrasError("subtitle style: classic or pop")
        self.brand = _clean(self.brand, 40)
        self.channel_name = _clean(self.channel_name, 40)
        self.subscribe_text = _clean(self.subscribe_text, 24)
        if self.music and (Path(self.music).suffix.lower() not in AUDIO_EXTS or not Path(self.music).is_file()):
            raise ExtrasError("music: use an mp3, wav, m4a, aac, ogg or flac file that exists")
        if self.caption_pos not in POSITIONS:
            raise ExtrasError("caption position: top or bottom")
        for name in ("logo_pos", "side_pos"):
            if getattr(self, name) not in CORNERS:
                raise ExtrasError(f"{name.split('_')[0]} corner: one of {', '.join(CORNERS)}")
        if (self.logo or self.brand.strip()) and self.side and self.logo_pos == self.side_pos:
            raise ExtrasError("the watermark and the side picture are in the same corner; pick another corner for one")
        if self.side_size not in SIDE_SIZES:
            raise ExtrasError(f"side picture size: {', '.join(SIDE_SIZES)}")
        if self.music_level not in MUSIC_LEVELS:
            raise ExtrasError(f"music level: {', '.join(MUSIC_LEVELS)}")
        if self.cover not in COVERS:
            raise ExtrasError("cover: frame or picture")
        if self.cover == "picture" and not self.cover_pic:
            raise ExtrasError("cover: add the picture for it, or use the best frame")
        for name in ("hook_s", "cta_s"):
            if not 1 <= float(getattr(self, name)) <= 10:
                raise ExtrasError(f"{name.split('_')[0]}: show it for 1 to 10 seconds")
        # up to 3 lines (a contact strip: handle / email / phones)
        self.caption = "\n".join(_clean(x, 120) for x in str(self.caption or "").splitlines() if x.strip())[:240]
        self.hook = _clean(self.hook, 80)
        self.cta = _clean(self.cta, 80)
        self.cover_text = _clean(self.cover_text, 40)
        if not isinstance(self.labels, dict):
            raise ExtrasError("screen text: one line per scene")
        self.labels = {str(int(k)): "\n".join(_clean(x, 60) for x in str(v).splitlines() if x.strip())[:120]
                       for k, v in list(self.labels.items())[:40] if str(k).isdigit() and str(v).strip()}


# ---- what the writers should know ---------------------------------------------------
def framing_note(ex: "Extras") -> str:
    """A note for every writer (story, scenes, shot prompts) about what goes on top of
    the film after it is rendered, so the shots leave room for it and the video model
    never tries to draw it. "" when nothing is added on screen."""
    on_top = []
    corners: list[str] = []
    if ex.logo or ex.brand.strip():
        on_top.append(f"a small watermark in the {ex.logo_pos.replace('-', ' ')} corner")
        corners.append(ex.logo_pos)
    if ex.side:
        on_top.append(f"a framed photo in the {ex.side_pos.replace('-', ' ')} corner")
        corners.append(ex.side_pos)
    if ex.subtitles:
        on_top.append("subtitles along the bottom")
    if ex.caption.strip():
        on_top.append(f"one line of text at the {ex.caption_pos}")
    if ex.hook.strip():
        on_top.append(f"big hook words at the top for the first {ex.hook_s:g} seconds")
    if ex.channel_icon:
        on_top.append(f"a channel end card over the last {ex.endcard_s:g} seconds"
                      + (" in the middle of the picture" if ex.endcard == "center" else ""))
    elif ex.cta.strip():
        on_top.append("closing words over the last seconds")
    if not on_top:
        return ""
    rules = ["Keep faces and the main action in the centre of the frame"
             + (f", away from the {' and '.join(c.replace('-', ' ') for c in corners)} corner" + ("s" if len(corners) > 1 else "")
                if corners else "") + ".",
             "Never write text, captions, logos, watermarks, signs, subscribe buttons or channel names into a shot: "
             "they are added afterwards and the video model would only draw them wrongly."]
    if ex.hook.strip():
        rules.append("The first shot opens on something striking that works with the hook words above it.")
    if ex.channel_icon or ex.cta.strip():
        rules.append("The last shot is calm and steady (a warm wide shot or a held reaction, no new action or line "
                     "in its final seconds), so the closing card can sit over it.")
    return ("AFTER THE RENDER these are put on top of the video: " + "; ".join(on_top) + ". "
            + " ".join(rules))


# ---- settings written inside a script -------------------------------------------------
_LINE = re.compile(r"^\s*[-*]?\s*(extras|subtitles|captions?|on-?screen text|caption position|text position|"
                   r"hook text|hook|end text|call to action|progress bar|cover text|thumbnail text|"
                   r"start picture|end picture|end banner|start banner|side picture|thumbnail|logo|music|"
                   r"cover|posting text|watermark|brand|channel name|subtitle style|end card|channel icon|"
                   r"polish|clean voice|screen text|scene text|labels?)\s*:\s*(.*?)\s*$", re.I)
_SCENE = re.compile(r"^\s*#*\s*scene\s+(\d+)\b", re.I)
_YES = {"on", "yes", "true", "1", "y", "haan", "han", "ji"}
_NO = {"off", "no", "false", "0", "n", "nahi", "nahin"}


def _yes_no(val: str) -> bool | None:
    word = (val.lower().split(" ") or [""])[0].strip(".,!")
    return True if word in _YES else False if word in _NO else None


def script_extras(text: str) -> tuple[str, dict]:
    """Settings the script writer put in the script (see docs\\SCRIPT-WRITER-PROMPT.md):

        Extras:
        Subtitles: on
        Caption: Ayesha Khan, Clinical Psychologist
        Caption position: bottom
        Hook text: Aap bhi thak jaate ho?
        End text: Follow for part 2
        Progress bar: on
        Cover text: Zehni Thakan
        Posting text: on
        End picture: my banner (I add it in the Studio)

    Returns the script without those lines (the story writer must not turn them into
    shots) and the settings found. Picture and music lines are only reminders: the
    files themselves are added in the Studio or with --outro, --side, --music."""
    found: dict = {}
    keep: list[str] = []
    scene = 1
    for line in text.splitlines():
        sm = _SCENE.match(line)
        if sm:
            scene = int(sm.group(1))
        m = _LINE.match(line)
        if not m:
            keep.append(line)
            continue
        key = m.group(1).lower().replace("-", "")
        val = m.group(2).strip().strip('"“”')
        yn = _yes_no(val)
        if key == "subtitles" and yn is not None:
            found["subtitles"] = yn
        elif key in ("caption", "captions", "onscreen text") and val:
            if key == "captions" and yn is not None:
                found["subtitles"] = yn                     # "Captions: on" means subtitles
            else:
                # a second "Caption:" line is a second line of the same caption (max 3)
                old = found.get("caption", "")
                found["caption"] = (old + "\n" if old and old.count("\n") < 2 else "") + _clean(val, 120)
        elif key in ("caption position", "text position") and val.lower() in POSITIONS:
            found["caption_pos"] = val.lower()
        elif key in ("hook", "hook text") and val and yn is None:
            found["hook"] = _clean(val, 80)
        elif key in ("end text", "call to action") and val and yn is None:
            found["cta"] = _clean(val, 80)
        elif key == "progress bar" and yn is not None:
            found["progress"] = yn
        elif key in ("cover text", "thumbnail text") and val and yn is None:
            found["cover_text"] = _clean(val, 40)
            found.setdefault("cover", "frame")
        elif key == "posting text" and yn is not None:
            found["posting"] = yn
        elif key in ("watermark", "brand") and val and yn is None:
            found["brand"] = _clean(val, 40)
        elif key == "channel name" and val and yn is None:
            found["channel_name"] = _clean(val, 40)
        elif key == "subtitle style" and val.lower().split(" ")[0] in SUBTITLE_STYLES:
            found["subtitle_style"] = val.lower().split(" ")[0]
            found.setdefault("subtitles", True)
        elif key == "polish" and yn is not None:
            found["polish"] = yn
        elif key == "clean voice" and yn is not None:
            found["clean_voice"] = yn
        elif key in ("screen text", "scene text", "label", "labels") and val and yn is None:
            # "Screen text: Social Withdrawal | Avoiding Social Activities" inside Scene 3
            found.setdefault("labels", {})[str(scene)] = "\n".join(
                x.strip() for x in re.split(r"\s*\|\s*", val) if x.strip())
    return "\n".join(keep).strip(), found


# ---- looking at a video ------------------------------------------------------------
@dataclass
class Probe:
    width: int
    height: int
    fps: float
    duration: float
    audio: bool


def probe(path: Path, ffprobe: str = "ffprobe") -> Probe:
    try:
        p = subprocess.run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        info = json.loads(p.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        raise ExtrasError(f"could not read {path.name}: {e}") from e
    streams = info.get("streams") or []
    v = next((x for x in streams if x.get("codec_type") == "video"), None)
    if not v:
        raise ExtrasError(f"{path.name} has no picture")
    num, _, den = str(v.get("avg_frame_rate") or v.get("r_frame_rate") or "24/1").partition("/")
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 24.0
    try:
        dur = float((info.get("format") or {}).get("duration") or v.get("duration") or 0)
    except ValueError:
        dur = 0.0
    return Probe(int(v["width"]), int(v["height"]), fps if 1 <= fps <= 120 else 24.0, dur,
                 any(x.get("codec_type") == "audio" for x in streams))


# ---- text: one .ass file for every line of text ----------------------------------------
def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, sec = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{sec:05.2f}"


def _ass_text(s: str) -> str:
    s = s.replace("\\", "\\\\").replace("{", "(").replace("}", ")")
    return "\\N".join(x.strip() for x in s.strip().splitlines() if x.strip())


def read_srt(path: Path) -> list[tuple[float, float, str]]:
    """(start, end, text) for every cue of an .srt."""
    def secs(x: str) -> float:
        h, m, rest = x.strip().replace(".", ",").split(":")
        s, _, ms = rest.partition(",")
        return int(h) * 3600 + int(m) * 60 + int(s) + int((ms or "0")[:3].ljust(3, "0")) / 1000
    cues = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig", errors="replace").replace("\r", "")):
        rows = [r for r in block.split("\n") if r.strip()]
        k = next((i for i, r in enumerate(rows) if "-->" in r), None)
        if k is None:
            continue
        a, _, b = rows[k].partition("-->")
        try:
            cues.append((secs(a), secs(b.split()[0]), "\n".join(rows[k + 1:])))
        except (ValueError, IndexError):
            continue
    return cues


_STYLE_FORMAT = ("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
                 "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
                 "Alignment, MarginL, MarginR, MarginV, Encoding\n")


def _style(name: str, size: int, primary: str, back: str, border_style: int, outline: int, shadow: int,
           align: int, margin_lr: int, margin_v: int, outline_colour: str = "&H00000000") -> str:
    # libass paints an opaque box (border style 3) in the outline colour
    return (f"Style: {name},Arial,{size},{primary},&H00FFFFFF,{outline_colour},{back},-1,0,0,0,100,100,0,0,"
            f"{border_style},{outline},{shadow},{align},{margin_lr},{margin_lr},{margin_v},1\n")


def side_box(ex: "Extras", w: int, h: int) -> tuple[int, int, int]:
    """(size with frame, frame width, distance from the top or bottom edge) of the side picture."""
    short = min(w, h)
    border = max(3, round(short * 0.006))
    size = round(short * SIDE_SIZES.get(ex.side_size, 0.30)) + 2 * border
    edge = round(h * 0.13) if (ex.side_pos.startswith("bottom") and h > w) else round(short * 0.035)
    return size, border, edge


def ass_file(w: int, h: int, duration: float, cues: list[tuple[float, float, str]],
             caption: str, caption_pos: str, hook: str = "", hook_s: float = 3.0,
             cta: str = "", cta_s: float = 3.0, side: tuple[int, str, int] | None = None,
             style: str = "classic", brand: tuple[str, int, int, int, int] | None = None,
             endcard: dict | None = None, labels: list[tuple[float, float, str]] | None = None) -> str:
    """Styles sized to the video. A Short (tall) keeps its text clear of the app's own
    buttons at the top and bottom; the hook sits under the caption, the closing text in
    the middle, the subtitles low. side = (box size, corner, edge distance) of the side
    picture: text moves clear of it (up on a Short, narrower on a wide video)."""
    short = min(w, h)
    tall = h > w
    sub, cap, big = round(short * 0.058), round(short * 0.040), round(short * 0.078)
    sub_lr, sub_v = round(w * 0.06), round(h * (0.20 if tall else 0.07))
    hook_v = round(h * (0.20 if tall else 0.12))
    if side:
        box, corner, edge = side
        gap = round(short * 0.02)
        if corner.startswith("bottom"):
            if tall:
                sub_v = max(sub_v, edge + box + gap)
            else:
                sub_lr = max(sub_lr, box + 2 * round(short * 0.035))
        elif tall:
            hook_v = max(hook_v, edge + box + gap)
    white, yellow = "&H00FFFFFF", "&H0000FFFF"
    pop = style == "pop"
    sub_size = round(sub * 1.1) if pop else sub
    cta_center = not (endcard and endcard["center"])        # a centred end card takes the middle
    head = ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
            f"PlayResX: {w}\nPlayResY: {h}\n\n[V4+ Styles]\n" + _STYLE_FORMAT
            # pop: words start white (secondary) and turn yellow (primary) as they are said
            + _style("Sub", sub_size, yellow if pop else white, "&H64000000", 1,
                     max(2, round(sub_size * (0.12 if pop else 0.08))), 1, 2, sub_lr, sub_v)
            + _style("Cap", cap, white, "&H80000000", 3, max(2, round(cap * 0.25)), 0,
                     8 if caption_pos == "top" else 2, round(w * 0.05), round(h * (0.11 if tall else 0.04)))
            + _style("Hook", big, yellow, "&H80000000", 1, max(3, round(big * 0.10)), 2, 8, round(w * 0.06), hook_v)
            + _style("Cta", round(big * 0.8), white, "&HA0000000", 3, max(3, round(big * 0.25)), 0,
                     5 if cta_center else 8, round(w * 0.08), 0 if cta_center else hook_v)
            + _style("Brand", round(short * 0.034), white, "&H80000000", 1, max(2, round(short * 0.004)), 1, 7, 0, 0)
            # scene labels: white words on a sage-green box, where the hook was (the hook goes first)
            + _style("Label", round(short * 0.046), white, "&H285E7A4F", 3, max(3, round(short * 0.012)), 0,
                     8, round(w * 0.08), hook_v, outline_colour="&H205E7A4F")
            + _style("Dim", 20, "&H60000000", "&HFF000000", 1, 0, 0, 7, 0, 0)
            + _style("Name", round(short * 0.062), white, "&H80000000", 1, max(2, round(short * 0.005)), 2, 8, 0, 0)
            + _style("Pill", (endcard or {}).get("pill_size") or 20, white, "&HFF000000", 3,
                     max(4, round(((endcard or {}).get("pill_size") or 20) * 0.38)), 0, 8, 0, 0)
            + "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    ev = []
    for a, b, t in cues:
        if b > a and t.strip():
            body = _karaoke(t, a, b) if pop else _ass_text(t)
            ev.append(f"Dialogue: 1,{_ts(a)},{_ts(b)},Sub,,0,0,0,,{body}")
    end_all = _ts(duration + 1)
    for a, b, t in labels or []:
        if hook.strip():
            a = max(a, min(hook_s, max(1.0, duration)))
        if cta.strip():
            b = min(b, max(0.0, duration - cta_s))
        if b - a >= 0.5 and t.strip():
            ev.append(f"Dialogue: 2,{_ts(a)},{_ts(b)},Label,,0,0,0,,{{\\fad(250,200)}}{_ass_text(t)}")
    if caption.strip():
        ev.append(f"Dialogue: 2,{_ts(0)},{end_all},Cap,,0,0,0,,{{\\fad(500,0)}}{_ass_text(caption)}")
    if brand:
        text, x, y, an, alpha = brand
        ev.append(f"Dialogue: 2,{_ts(0)},{end_all},Brand,,0,0,0,,{{\\an{an}\\pos({x},{y})\\alpha&H{alpha:02X}&}}"
                  f"{_ass_text(text)}")
    if hook.strip():
        end = min(hook_s, max(1.0, duration))
        ev.append(f"Dialogue: 3,{_ts(0)},{_ts(end)},Hook,,0,0,0,,"
                  f"{{\\fad(120,250)\\fscx60\\fscy60\\t(0,180,\\fscx112\\fscy112)\\t(180,320,\\fscx100\\fscy100)}}"
                  f"{_ass_text(hook)}")
    if cta.strip():
        start = max(0.0, duration - cta_s)
        ev.append(f"Dialogue: 3,{_ts(start)},{end_all},Cta,,0,0,0,,"
                  f"{{\\fad(250,0)\\fscx80\\fscy80\\t(0,220,\\fscx100\\fscy100)}}{_ass_text(cta)}")
    if endcard:
        s = endcard["start"]
        if endcard["center"]:
            ev.append(f"Dialogue: 0,{_ts(s)},{end_all},Dim,,0,0,0,,{{\\an7\\pos(0,0)\\p1\\fad(400,0)}}"
                      f"m 0 0 l {w} 0 {w} {h} 0 {h}{{\\p0}}")
        if endcard.get("name"):
            x, y = endcard["name"]
            ev.append(f"Dialogue: 4,{_ts(s + 0.35)},{end_all},Name,,0,0,0,,{{\\an8\\pos({x},{y})\\fad(300,0)"
                      f"\\fscx70\\fscy70\\t(0,250,\\fscx100\\fscy100)}}{_ass_text(endcard['name_text'])}")
        if endcard.get("pill"):
            x, y = endcard["pill"]
            # a red button that pops in, then gives one small pulse
            ev.append(f"Dialogue: 4,{_ts(s + 0.7)},{end_all},Pill,,0,0,0,,{{\\an8\\pos({x},{y})\\3c&H1C1CE6&"
                      f"\\fad(150,0)\\fscx20\\fscy20\\t(0,200,\\fscx115\\fscy115)\\t(200,350,\\fscx100\\fscy100)"
                      f"\\t(1300,1500,\\fscx108\\fscy108)\\t(1500,1700,\\fscx100\\fscy100)}}"
                      f"{_ass_text(endcard['pill_text'])}")
    return head + "\n".join(ev) + "\n"


def _karaoke(text: str, a: float, b: float) -> str:
    """Each word lights up in turn (\\kf), its share of the time by its length; the
    line pops in slightly."""
    words = text.split()
    total = sum(len(x) for x in words) or 1
    cs = max(1, round((b - a) * 100 * 0.9))           # done a little before the line ends
    out = ["{\\fscx85\\fscy85\\t(0,120,\\fscx100\\fscy100)}"]
    for word in words:
        out.append(f"{{\\kf{max(1, round(cs * len(word) / total))}}}{_ass_text(word)} ")
    return "".join(out).rstrip()


def mark_edge(pos: str, w: int, h: int) -> int:
    """Distance from the top or bottom edge for a corner watermark: a Short keeps it clear
    of the app's own buttons (search at the top, the title and buttons at the bottom)."""
    if h <= w:
        return round(min(w, h) * 0.035)
    return round(h * 0.13) if pos.startswith("bottom") else round(h * 0.06)


def logo_dims(path: str, short: int, ffprobe: str = "ffprobe") -> tuple[int, int]:
    """(width, height) the logo is drawn at: fitted inside a square of 16 % of the short side."""
    box = round(short * 0.16)
    try:
        p = probe(Path(path), ffprobe)
        f = min(box / p.width, box / p.height)
        return max(2, round(p.width * f)), max(2, round(p.height * f))
    except (ExtrasError, ZeroDivisionError, OSError):
        return box, box


def brand_spot(ex: "Extras", w: int, h: int, logo_h: int) -> tuple[str, int, int, int, int] | None:
    """(text, x, y, alignment, alpha) of the brand text: in the logo's corner, under the
    logo at the top or above it at the bottom."""
    if not ex.brand.strip():
        return None
    short = min(w, h)
    pad = round(short * 0.035)
    edge = mark_edge(ex.logo_pos, w, h)
    shift = logo_h + round(short * 0.012) if ex.logo else 0
    right = "right" in ex.logo_pos
    x = w - pad if right else pad
    if ex.logo_pos.startswith("top"):
        y, an = edge + shift, 9 if right else 7
    else:
        y, an = h - edge - shift, 3 if right else 1
    alpha = round(255 * (1 - int(ex.logo_opacity) / 100))
    return ex.brand.strip(), x, y, an, alpha


def endcard_box(ex: "Extras", w: int, h: int, duration: float) -> dict | None:
    """Where the end card goes. center: a big round icon a little above the middle, the
    channel name and the Subscribe button under it, over a dimmed picture. corner: a
    smaller icon in a free corner with the button under it."""
    if not ex.channel_icon:
        return None
    short = min(w, h)
    start = max(0.3, duration - float(ex.endcard_s))
    gap = round(short * 0.025)
    card: dict = {"start": start, "center": ex.endcard == "center", "slide": round(short * 0.06),
                  "name_text": ex.channel_name.strip(), "pill_text": ex.subscribe_text.strip()}
    if card["center"]:
        d = round(short * 0.30)
        ring = max(4, round(d * 0.035))
        full = d + 2 * ring
        x, y = (w - full) // 2, round(h * 0.40) - full // 2
        pill_size = round(short * 0.050)
        ty = y + full + gap
        card["name"] = (w // 2, ty) if card["name_text"] else None
        py = ty + (round(short * 0.062 * 1.5) if card["name_text"] else 0) + round(pill_size * 0.4)
        card["corner"] = ""
    else:
        used = {ex.logo_pos} if (ex.logo or ex.brand.strip()) else set()
        if ex.side:
            used.add(ex.side_pos)
        corner = next((c for c in CORNERS if c not in used), "top-right")
        d = round(short * 0.15)
        ring = max(3, round(d * 0.04))
        full = d + 2 * ring
        pill_size = round(short * 0.034)
        pill_h = round(pill_size * 2.1) if card["pill_text"] else 0
        pad = round(short * 0.035)
        edge = mark_edge(corner, w, h)
        x = w - pad - full if "right" in corner else pad
        y = edge if corner.startswith("top") else h - edge - full - pill_h - gap
        card["name"] = None
        card["corner"] = corner
        py = y + full + round(pill_size * 0.5)
    card.update(d=d, ring=ring, full=full, x=x, y=y, pill_size=pill_size,
                pill=(x + full // 2, py) if card["pill_text"] else None)
    return card


def labels_for(video: Path) -> Path | None:
    """The scene labels of a video (<name>.labels.srt), or of the video a vertical copy came from."""
    for stem in (video.stem, re.sub(r"_shorts$", "", video.stem)):
        p = video.with_name(stem + ".labels.srt")
        if p.is_file():
            return p
    return None


def srt_for(video: Path) -> Path | None:
    """The subtitles that belong to a video: <name>.srt, or for a vertical copy
    (<name>_shorts.mp4) the .srt of the video it was made from (same timing)."""
    for stem in (video.stem, re.sub(r"_shorts$", "", video.stem)):
        p = video.with_name(stem + ".srt")
        if p.is_file():
            return p
    return None


# ---- the one ffmpeg command ---------------------------------------------------------
def _fit(label_in: str, label_out: str, w: int, h: int, fps: float) -> str:
    """Scale a picture or clip into w x h without cutting it: the same picture,
    blurred, fills the empty sides."""
    return (f"[{label_in}]split[{label_out}a][{label_out}b];"
            f"[{label_out}a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=24:2[{label_out}bg];"
            f"[{label_out}b]scale={w}:{h}:force_original_aspect_ratio=decrease[{label_out}fg];"
            f"[{label_out}bg][{label_out}fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={fps:g},format=yuv420p")


def _corner(pos: str, pad: int) -> tuple[str, str]:
    x = f"W-w-{pad}" if "right" in pos else str(pad)
    y = str(pad) if pos.startswith("top") else f"H-h-{pad}"
    return x, y


def build_command(src: Path, out: Path, ex: Extras, info: Probe, ass_name: str | None,
                  ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> list[str]:
    w, h, fps, dur = info.width, info.height, info.fps, max(info.duration, 0.1)
    short = min(w, h)
    args: list[str] = [ffmpeg, "-v", "error", "-y"]
    graph: list[str] = []
    n = 0

    def add_input(*a: str) -> int:
        nonlocal n
        args.extend(a)
        n += 1
        return n - 1

    main = add_input("-i", str(src))
    main_a = f"{main}:a" if info.audio else None
    if not main_a:
        k = add_input("-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000")
        main_a = f"{k}:a"
    v = f"{main}:v"
    pad = round(short * 0.035)
    if ex.polish:
        # gentle: a little contrast and colour, a light sharpen on the film's picture only
        graph.append(f"[{v}]eq=contrast=1.04:saturation=1.08,unsharp=5:5:0.45:5:5:0[vq]")
        v = "vq"
    if ex.side:
        sd = add_input("-i", ex.side)
        box, border, edge = side_box(ex, w, h)
        size = box - 2 * border
        x, y = _corner(ex.side_pos, pad)
        y = f"H-h-{edge}" if ex.side_pos.startswith("bottom") else str(edge)   # a Short: clear of the app's buttons
        graph.append(f"[{sd}:v]scale={size}:{size}:force_original_aspect_ratio=decrease,"
                     f"pad=iw+{2 * border}:ih+{2 * border}:{border}:{border}:color=white,format=rgba[sd];"
                     f"[{v}][sd]overlay={x}:{y}[vs]")
        v = "vs"
    if ex.logo:
        lg = add_input("-i", ex.logo)
        box = round(short * 0.16)
        edge = mark_edge(ex.logo_pos, w, h)
        x = f"W-w-{pad}" if "right" in ex.logo_pos else str(pad)
        y = str(edge) if ex.logo_pos.startswith("top") else f"H-h-{edge}"
        see = f",colorchannelmixer=aa={int(ex.logo_opacity) / 100:.2f}" if int(ex.logo_opacity) < 100 else ""
        graph.append(f"[{lg}:v]scale={box}:{box}:force_original_aspect_ratio=decrease,format=rgba{see}[lg];"
                     f"[{v}][lg]overlay={x}:{y}[vl]")
        v = "vl"
    if ex.progress:
        bar = max(4, round(h * 0.006))
        # a white strip slides in from the left: overlay reads t per frame (drawbox's "t" is its line width)
        graph.append(f"color=c=white@0.9:s={w}x{bar}:r={fps:g},format=rgba[bar];"
                     f"[{v}][bar]overlay=x=-w+w*t/{dur:.3f}:y=H-h:shortest=1:eval=frame[vp]")
        v = "vp"
    if ass_name:
        graph.append(f"[{v}]ass={ass_name}[vt]")
        v = "vt"
    card = endcard_box(ex, w, h, dur)
    if card:
        # the icon (made round beforehand by round_icon) fades in and glides up into place
        ic = add_input("-loop", "1", "-framerate", f"{fps:g}", "-t", f"{dur:.3f}", "-i", ex.channel_icon)
        s, full = card["start"], card["full"]
        graph.append(f"[{ic}:v]scale={full}:{full},format=rgba,fade=t=in:st={s:.3f}:d=0.45:alpha=1[ic];"
                     f"[{v}][ic]overlay=x={card['x']}:y='{card['y']}+{card['slide']}*pow(1-min(1,max(0,(t-{s:.3f})/0.6)),3)'"
                     f":eval=frame:enable='gte(t,{s:.3f})'[ve]")
        v = "ve"
    voice = ",highpass=f=80,afftdn=nr=10:nf=-40,acompressor=threshold=0.1:ratio=3:attack=10:release=200:makeup=1.5" \
        if ex.clean_voice else ""
    tail = max(0.0, dur - 0.12)
    graph.append(f"[{v}]scale={w}:{h},setsar=1,fps={fps:g},format=yuv420p[mv];"
                 f"[{main_a}]aresample=48000,aformat=channel_layouts=stereo{voice},"
                 f"afade=t=in:d=0.05,afade=t=out:st={tail:.3f}:d=0.12[ma0]")   # no click at either end
    ma = "ma0"
    if ex.music:
        mu = add_input("-stream_loop", "-1", "-i", ex.music)
        level = MUSIC_LEVELS[ex.music_level]
        out_at = max(0.0, dur - 1.5)
        # the film's own sound drives the music down whenever someone speaks
        graph.append(f"[{mu}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
                     f"volume={level}dB,afade=t=in:d=1,afade=t=out:st={out_at:.3f}:d=1.5[mus0];"
                     f"[{ma}]asplit=2[mspeech][mside];"
                     f"[mus0][mside]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400[mus];"
                     f"[mspeech][mus]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[ma1]")
        ma = "ma1"
    parts = []

    def piece(path: str, secs: float, tag: str) -> None:
        p = Path(path)
        if p.suffix.lower() in IMAGE_EXTS:
            k = add_input("-loop", "1", "-framerate", f"{fps:g}", "-t", f"{secs:.3f}", "-i", str(p))
            a = add_input("-f", "lavfi", "-t", f"{secs:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000")
            length = secs
        else:
            clip = probe(p, ffprobe)
            length = min(secs, clip.duration) if clip.duration else secs
            k = add_input("-t", f"{length:.3f}", "-i", str(p))
            if clip.audio:
                a = k
            else:
                a = add_input("-f", "lavfi", "-t", f"{length:.3f}", "-i",
                              "anullsrc=channel_layout=stereo:sample_rate=48000")
        fade_out = max(0.0, length - FADE_S)
        graph.append(_fit(f"{k}:v", tag, w, h, fps)
                     + f",fade=t=in:st=0:d={FADE_S},fade=t=out:st={fade_out:.3f}:d={FADE_S}[{tag}v];"
                     f"[{a}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{length:.3f}[{tag}a]")
        parts.append(tag)

    if ex.intro:
        piece(ex.intro, float(ex.intro_s), "in")
    order = list(parts) + ["m"]
    if ex.outro:
        piece(ex.outro, float(ex.outro_s), "out")
        order.append("out")
    labels = {"m": ("[mv]", f"[{ma}]")}
    for t in parts:
        labels[t] = (f"[{t}v]", f"[{t}a]")
    final_a = "[a]" if ex.loudness else "[ao]"
    graph.append("".join(labels[t][0] + labels[t][1] for t in order)
                 + f"concat=n={len(order)}:v=1:a=1[v]{final_a}")
    if ex.loudness:
        graph.append(f"[a]{LOUDNESS},aresample=48000[ao]")
    args += ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[ao]",
             "-c:v", "libx264", "-crf", "19", "-preset", "medium", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
    return args


def _run(cmd: list[str], cwd: Path | None = None) -> None:
    try:
        p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=FFMPEG_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        raise ExtrasError(f"ffmpeg did not finish in {FFMPEG_TIMEOUT_S // 60} min") from e
    except OSError as e:
        raise ExtrasError(f"ffmpeg could not start: {e}") from e
    if p.returncode != 0:
        tail = " ".join((p.stderr or "").strip().splitlines()[-3:])[:400]
        raise ExtrasError(f"ffmpeg failed: {tail}")


def apply(src: Path, ex: Extras, out: Path | None = None, srt: Path | None = None,
          ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> Path:
    """Write <src>_post.mp4 (or out) with the extras. Returns its path."""
    src = Path(src)
    ex.check()
    if not ex.video_changes():
        raise ExtrasError("no extras that change the video were chosen")
    out = Path(out) if out else src.with_name(src.stem + POST_SUFFIX + ".mp4")
    info = probe(src, ffprobe)
    cues = []
    if ex.subtitles:
        srt = srt or srt_for(src)
        if srt and srt.is_file():
            cues = read_srt(srt)
        else:
            log.info("no subtitles for %s (no .srt next to it); the rest is added", src.name)
    label_cues = []
    if ex.labels:
        lf = labels_for(src)
        if lf:
            label_cues = read_srt(lf)
        else:
            log.info("no scene labels for %s (only the fast cut and its vertical copy have them)", src.name)
    work = out.with_name(out.stem + ".extras")
    work.mkdir(parents=True, exist_ok=True)
    ass_name = None
    short = min(info.width, info.height)
    brand = brand_spot(ex, info.width, info.height, logo_dims(ex.logo, short, ffprobe)[1] if ex.logo else 0)
    card = endcard_box(ex, info.width, info.height, max(info.duration, 0.1))
    if cues or label_cues or ex.caption.strip() or ex.hook.strip() or ex.cta.strip() or brand or card:
        (work / "text.ass").write_text(ass_file(info.width, info.height, info.duration, cues, ex.caption,
                                                ex.caption_pos, ex.hook, float(ex.hook_s), ex.cta,
                                                float(ex.cta_s), _side_info(ex, info), style=ex.subtitle_style,
                                                brand=brand, endcard=card, labels=label_cues),
                                        encoding="utf-8")
        ass_name = "text.ass"           # ffmpeg runs inside work\: no drive letter to escape in the filter
    run_ex = _absolute(ex)
    if card:
        run_ex.channel_icon = str(round_icon(Path(run_ex.channel_icon), work / "icon.png", card["full"],
                                             card["ring"], ffmpeg).resolve())
    part = out.with_name(out.stem + ".part.mp4")
    _run(build_command(src.resolve(), part.resolve(), run_ex, info, ass_name, ffmpeg, ffprobe), work)
    if not part.is_file():
        raise ExtrasError("ffmpeg wrote nothing")
    if ex.loudness:
        level_fix(part, work, ffmpeg)
    part.replace(out)
    shutil.rmtree(work, ignore_errors=True)
    log.info("extras: %s", out)
    return out


def round_icon(src: Path, out: Path, full: int, ring: int, ffmpeg: str = "ffmpeg") -> Path:
    """The channel icon as a round PNG with a white ring and a soft edge, made once (a
    per-frame mask would cost seconds of work for every second of video). A see-through
    icon is laid on white first."""
    d = full - 2 * ring
    r0, r1 = d / 2, full / 2
    dist = "hypot(X-W/2,Y-H/2)"

    def chan(c: str) -> str:
        return f"{c}='if(lte({dist},{r0}),{c}(X,Y)*alpha(X,Y)/255+255*(1-alpha(X,Y)/255),255)'"
    vf = (f"format=rgba,scale={d}:{d}:force_original_aspect_ratio=increase,crop={d}:{d},"
          f"pad={full}:{full}:{ring}:{ring}:color=white@1,"
          f"geq={chan('r')}:{chan('g')}:{chan('b')}:a='255*clip({r1}-{dist},0,1)'")
    _run([ffmpeg, "-v", "error", "-y", "-i", str(src), "-vf", vf, "-frames:v", "1", str(out)])
    if not out.is_file():
        raise ExtrasError("the channel icon could not be prepared")
    return out


def _side_info(ex: "Extras", info: Probe) -> tuple[int, str, int] | None:
    if not ex.side:
        return None
    box, _, edge = side_box(ex, info.width, info.height)
    return box, ex.side_pos, edge


def measure_loudness(path: Path, ffmpeg: str = "ffmpeg") -> tuple[float, float]:
    """(integrated LUFS, true peak dBTP) of a file's sound."""
    try:
        p = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
                            "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p.stderr or "", re.S)
        d = json.loads(m.group(0)) if m else {}
        return float(d["input_i"]), float(d["input_tp"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as e:
        raise ExtrasError(f"could not measure the sound level: {e}") from e


def level_fix(video: Path, work: Path, ffmpeg: str = "ffmpeg", target: float = -14.0) -> None:
    """One-pass loudnorm lands within a couple of LU on short clips; measure the result
    and set it straight with a plain gain (picture copied, not re-encoded). Never
    raises: a copy 1-2 LU off target is still fine to post."""
    try:
        lufs, peak = measure_loudness(video, ffmpeg)
        gain = target - lufs
        if gain > 0:
            gain = min(gain, -1.0 - peak)          # never push the peaks over -1 dBTP
        if abs(gain) < 0.5:
            return
        tmp = work / "level.mp4"
        _run([ffmpeg, "-v", "error", "-y", "-i", str(video), "-map", "0", "-c:v", "copy",
              "-af", f"volume={gain:.2f}dB", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)])
        tmp.replace(video)
        log.info("sound level %.1f LUFS, set by %+.1f dB", lufs, gain)
    except (ExtrasError, OSError) as e:
        log.warning("sound level left as it is: %s", e)


def _absolute(ex: Extras) -> Extras:
    d = ex.to_dict()
    for k in FILE_FIELDS:
        if d[k]:
            d[k] = str(Path(d[k]).resolve())
    return Extras(**d)


# ---- cover pictures (the thumbnail you upload) ---------------------------------------
COVER_SIZES = {"wide": (1280, 720), "tall": (1080, 1920)}


def best_frame(video: Path, out: Path, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> Path:
    """The most detailed of five frames (the largest JPEG is the sharpest, busiest one;
    a frame mid-blink or mid-cut compresses small)."""
    dur = probe(video, ffprobe).duration or 5.0
    best, best_size = None, -1
    for i, at in enumerate((0.15, 0.3, 0.45, 0.6, 0.75)):
        f = out.with_name(f"{out.stem}.cand{i}.jpg")
        try:
            _run([ffmpeg, "-v", "error", "-y", "-ss", f"{dur * at:.2f}", "-i", str(video), "-frames:v", "1",
                  "-q:v", "2", str(f)])
        except ExtrasError:
            continue
        if f.is_file() and f.stat().st_size > best_size:
            best, best_size = f, f.stat().st_size
    if best is None:
        raise ExtrasError(f"no frame could be read from {video.name}")
    best.replace(out)
    for f in out.parent.glob(f"{out.stem}.cand*.jpg"):
        f.unlink(missing_ok=True)
    return out


def cover_ass(w: int, h: int, text: str) -> str:
    """Big words for a cover: thick outline, yellow, low on a wide cover and high on a
    tall one (the Shorts feed covers the bottom with the title)."""
    size = round(min(w, h) * (0.15 if w > h else 0.11))
    head = ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
            f"PlayResX: {w}\nPlayResY: {h}\n\n[V4+ Styles]\n" + _STYLE_FORMAT
            + _style("Cover", size, "&H0000FFFF", "&H80000000", 1, max(4, round(size * 0.09)), 3,
                     2 if w > h else 8, round(w * 0.05), round(h * (0.07 if w > h else 0.16)))
            + "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    return head + f"Dialogue: 0,0:00:00.00,0:00:10.00,Cover,,0,0,0,,{_ass_text(text.upper())}\n"


def make_cover(source: Path, out: Path, shape: str, text: str = "", ffmpeg: str = "ffmpeg") -> Path:
    """A cover JPEG of the right size from a picture (fitted over a blurred copy of
    itself, so nothing is cut off), with the words on it."""
    w, h = COVER_SIZES[shape]
    work = out.with_name(out.stem + ".cover")
    work.mkdir(parents=True, exist_ok=True)
    vf = _fit("0:v", "c", w, h, 1).replace("fps=1,", "")
    if text.strip():
        (work / "cover.ass").write_text(cover_ass(w, h, text), encoding="utf-8")
        vf += "[cv];[cv]ass=cover.ass"
    part = out.with_name(out.stem + ".part.jpg")
    _run([ffmpeg, "-v", "error", "-y", "-loop", "1", "-t", "1", "-i", str(Path(source).resolve()),
          "-filter_complex", vf, "-frames:v", "1", "-q:v", "2", str(part.resolve())], work)
    part.replace(out)
    shutil.rmtree(work, ignore_errors=True)
    log.info("cover: %s", out)
    return out


# ---- a film's finished videos -------------------------------------------------------
FILE_FIELDS = ("intro", "outro", "logo", "side", "music", "cover_pic", "channel_icon")


def keep_files(ex: Extras, folder: Path) -> Extras:
    """Copy the pictures and music into the film's own folder (raw\\extras\\), so the
    film keeps them after the upload folder is cleaned up."""
    folder.mkdir(parents=True, exist_ok=True)
    d = ex.to_dict()
    for k in FILE_FIELDS:
        if d[k]:
            src = Path(d[k])
            dst = folder / f"{k}{src.suffix.lower()}"
            if src.resolve() != dst.resolve():
                shutil.copyfile(src, dst)
            d[k] = str(dst)
    return Extras(**d)


def film_videos(state: dict) -> list[Path]:
    """Every finished video of a film that should get the extras (no _post copies)."""
    found: list[str] = [state.get("film") or state.get("master") or "", state.get("tight") or "",
                        state.get("shorts") or ""]
    for d in (state.get("dubs") or {}).values():
        found += [d.get("video") or "", d.get("shorts") or ""]
    out, seen = [], set()
    for f in found:
        p = Path(f) if f else None
        if p and p.is_file() and not p.stem.endswith(POST_SUFFIX) and str(p).lower() not in seen:
            seen.add(str(p).lower())
            out.append(p)
    return out


def _key(ex: Extras, video: Path) -> str:
    srt = srt_for(video)
    parts = [json.dumps(ex.to_dict(), sort_keys=True), str(video.stat().st_size), str(video.stat().st_mtime_ns)]
    lf = labels_for(video) if ex.labels else None
    for f in [getattr(ex, k) for k in FILE_FIELDS] + [str(srt) if srt and ex.subtitles else "", str(lf or "")]:
        if f and Path(f).is_file():
            parts.append(f"{f}:{Path(f).stat().st_size}:{Path(f).stat().st_mtime_ns}")
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def package_film(state: dict, notes: list[str] | None = None, no_subtitles: bool = False,
                 progress: Callable[[int, int, str], None] | None = None) -> dict[str, str]:
    """Add the film's extras (state["extras"]) to each finished video, and make its
    covers. A video whose copy is already up to date is skipped. Returns state["posts"].
    Never raises: a failure is logged and noted, and the plain videos stay as they are."""
    ex_d = state.get("extras") or {}
    posts = dict(state.get("posts") or {})
    if not ex_d:
        return posts
    try:
        ex = Extras.from_dict(ex_d)
    except (ExtrasError, TypeError, ValueError) as e:
        log.warning("extras skipped: %s", e)
        if notes is not None:
            notes.append(f"extras skipped: {e}")
        return posts
    if no_subtitles:
        ex.subtitles = False
    videos = film_videos(state)
    if ex.video_changes():
        text_only = not ex.extra_changes()
        for i, video in enumerate(videos):
            if text_only and not srt_for(video) and not (ex.labels and labels_for(video)):
                continue          # only subtitles chosen, and this video has none (the uncut film)
            key = _key(ex, video)
            rec = posts.get(str(video)) or {}
            if rec.get("key") == key and Path(rec.get("out", "")).is_file():
                continue
            if progress:
                progress(i + 1, len(videos), video.name)
            try:
                out = apply(video, ex)
                posts[str(video)] = {"out": str(out), "key": key}
            except ExtrasError as e:
                log.warning("extras not added to %s: %s", video.name, e)
                if notes is not None:
                    notes.append(f"extras not added to {video.name}: {e}")
    state["posts"] = posts
    if ex.cover:
        state["covers"] = film_covers(state, ex, notes)
    return posts


def film_covers(state: dict, ex: Extras, notes: list[str] | None = None) -> dict[str, str]:
    """One cover per shape: wide from the fast cut (or the film), tall from the vertical copy."""
    covers = dict(state.get("covers") or {})
    wide = next((Path(p) for p in (state.get("tight"), state.get("film"), state.get("master"))
                 if p and Path(p).is_file()), None)
    tall = Path(state["shorts"]) if state.get("shorts") and Path(state["shorts"]).is_file() else None
    for shape, video in (("wide", wide), ("tall", tall)):
        if not video:
            continue
        base = re.sub(r"(_tight)?(_shorts)?$", "", video.stem)
        out = video.with_name(f"{base}_cover{'' if shape == 'wide' else '_vertical'}.jpg")
        key = hashlib.sha1(json.dumps([ex.cover, ex.cover_text, ex.cover_pic, str(video),
                                       video.stat().st_mtime_ns], sort_keys=True).encode()).hexdigest()[:16]
        if (covers.get(shape) or {}).get("key") == key and out.is_file():
            continue
        try:
            if ex.cover == "picture":
                source = Path(ex.cover_pic)
            else:
                source = best_frame(video, out.with_name(out.stem + ".frame.jpg"))
            make_cover(source, out, shape, ex.cover_text)
            if ex.cover != "picture":
                source.unlink(missing_ok=True)
            covers[shape] = {"out": str(out), "key": key}
        except (ExtrasError, OSError) as e:
            log.warning("cover not made from %s: %s", video.name, e)
            if notes is not None:
                notes.append(f"cover not made from {video.name}: {e}")
    return covers


# ---- posting text -------------------------------------------------------------------
POSTING_PROMPT = """You write the YouTube posting text for a short film. Reply with JSON only:
{{"title": "...", "description": "...", "hashtags": ["#...", ...]}}
Rules: title under 60 characters, the main topic first, no clickbait lies, no emojis in the title.
Description: 2-4 short sentences: what happens or what the viewer learns, then one line asking
people to follow or comment. Hashtags: 5-8, the topic first, then the niche, then #shorts.
Write the title and description in {language}{script_note}. Keep names exactly as in the script.
{credit}
Film title: {title}
The script or idea:
{idea}
"""


def posting_prompt(state: dict, caption: str = "") -> str:
    language = state.get("language") or "the language the script is written in"
    roman = "roman" in language.lower()
    ex = state.get("extras") or {}
    credit = [f"Mention this credit in the description: {caption}" if caption else ""]
    channel = " ".join(x for x in (str(ex.get("channel_name") or "").strip(), str(ex.get("brand") or "").strip()) if x)
    if channel:
        credit.append(f"The channel is {channel}: the follow line names it, and one hashtag may be its name.")
    return POSTING_PROMPT.format(
        language=language, script_note=" (Latin letters, as spoken)" if roman else "",
        credit="\n".join(x for x in credit if x),
        title=state.get("title") or "", idea=str(state.get("idea") or "")[:3000])


def parse_posting(reply: str) -> dict:
    m = re.search(r"\{.*\}", reply or "", re.S)
    if not m:
        raise ExtrasError("the writer sent no posting text")
    try:
        d = json.loads(m.group(0))
    except ValueError as e:
        raise ExtrasError("the writer's posting text was not readable") from e
    tags = [t if str(t).startswith("#") else f"#{t}" for t in (d.get("hashtags") or []) if str(t).strip()]
    tags = [re.sub(r"\s+", "", t) for t in tags][:8]
    title = _clean(d.get("title"), 100)
    if not title:
        raise ExtrasError("the writer sent no title")
    return {"title": title, "description": str(d.get("description") or "").strip()[:2000], "hashtags": tags}


def posting_text(p: dict) -> str:
    return (f"TITLE\n{p['title']}\n\nDESCRIPTION\n{p['description']}\n\n{' '.join(p['hashtags'])}\n\n"
            f"HASHTAGS\n{' '.join(p['hashtags'])}\n")
