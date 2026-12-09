"""Cinematic Studio: a small local web app over the pipeline, so nobody has to
remember flags. Pick what to make, give the story, choose options, press Start.

    python -m kino ui            (or double-click Studio.bat)

Listens on 127.0.0.1 only. Starting a film launches the same `python -m kino new`
the command line uses, in its own window, so closing the browser never stops a
render. Every input is checked against fixed lists or folders before it is used.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import brand, config, enginecheck, history, jobs, memory, series, studio, voice
from .engine import Engine, EngineError

log = logging.getLogger("kino.ui")

REPO = config.REPO
PIPELINE = REPO / "pipeline"
STORIES = REPO / "stories"
PRODUCTS = REPO / "products"
PAGE = Path(__file__).with_name("ui.html")
ENGINE_ROOT = Path(os.environ.get("KINO_ENGINE_ROOT", r"E:\Kinoloom"))
WRITERS = ("", "gemini", "claude", "codex", "ollama")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
SEC_PER_SHOT_MIN = 5.0          # LTX-2.5 720p continuous takes on 32 GB, measured ~4.5-6
H3_SHOT_MIN = 20.0              # MiniMax H3 hero shot
CAST_MIN = 10.0
MAX_BODY = 150 * 1024 * 1024    # six 20 MB photos as base64, with room to spare

# per-film choices; the first entry of each is "use the settings file"
LANGUAGES = [("", "As the script is written"), ("Roman Urdu", "Roman Urdu (Urdu in English letters)"),
             ("Urdu", "Urdu"), ("Hindi", "Hindi"), ("Punjabi", "Punjabi"), ("English", "English")]
VIDEO_MODELS = [("ltx25_s6_cq_720", "LTX-2.5, 720p: fast, ~5 min a shot (recommended for drafts)"),
                ("ltx25_s6_cq", "LTX-2.5, 1080p: sharper, about 2-3x slower")]
CLOSEUP_MODELS = [("minimax_h3_singularity32", "MiniMax H3: best faces and lip-sync, ~20 min a shot"),
                  ("same", "Same as normal shots: fastest")]
SLOWER_1080 = 2.5

# what each preset is for, in plain words, for the menu (the settings file holds the real notes)
PRESET_BLURBS = {
    "kids": ("Kids banter", "2-3 cute siblings plotting, teasing and giggling. Live action."),
    "kids3d": ("Kids jokes, 3D cartoon", "The 3D cartoon kids-jokes look that trends on Pakistani Shorts."),
    "desi": ("Desi family comedy", "Ammi, Abbu, brother and sister: nok-jhok, remote fights, slipper threats."),
    "talk": ("Conversation", "Someone speaks in every shot. Best for dialogue-heavy scripts."),
    "explain": ("Experts explain", "Doctors, teachers or a brand talk to the viewer: calm close-ups, real people."),
    "mystery": ("Mystery / story", "A strange detail, rising tension, a twist at the end."),
    "ad": ("Product ad", "Problem, product hero shot, happy result, packshot. Add product photos."),
}


def safe_name(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9 _-]+", "", text).strip().replace(" ", "-").lower()
    return s[:60] or "story"


def options(s: config.Settings) -> dict:
    """Everything the page needs to draw its menus."""
    presets = []
    for name, p in sorted(s.presets.items()):
        title, blurb = PRESET_BLURBS.get(name, (name.title(), str(p.get("genre", ""))))
        presets.append({"id": name, "title": title, "blurb": blurb,
                        "duration": int(p.get("duration_s", 0) or s.duration_s),
                        "look": "3D cartoon" if p.get("look") else "live action"})
    presets.insert(0, {"id": "", "title": "General film", "blurb": "2-3 characters talking and reacting, film-style cuts.",
                       "duration": s.duration_s, "look": "live action"})
    stories = sorted(p.name for p in STORIES.glob("*.txt")) if STORIES.is_dir() else []
    products = sorted(p.name for p in PRODUCTS.iterdir() if p.is_dir()) if PRODUCTS.is_dir() else []
    from .cli import writer_available
    writers = [{"id": w, "ready": True if not w else writer_available(s, w)} for w in WRITERS]
    up = engine_up(s)
    return {"presets": presets, "stories": stories, "products": products, "writers": writers,
            "default_writer": s.writer, "story_writer": s.story_writer, "hero": s.video_models.get("hero", ""),
            "languages": [{"id": k, "label": v} for k, v in LANGUAGES], "language": s.language,
            "video_models": [{"id": k, "label": v} for k, v in VIDEO_MODELS], "video_model": s.video_family,
            "closeup_models": [{"id": k, "label": v} for k, v in CLOSEUP_MODELS],
            "closeup_model": s.video_models.get("hero") or "same",
            "image_models": image_models(s, up), "image_sizes": list(studio.IMAGE_SIZES),
            "engine_up": up, "kits": brand.kits(), "engine_undone": enginecheck.missing()}


def image_models(s: config.Settings, up: bool) -> list[dict]:
    """The picture models, marked ready when the engine says their files are there."""
    live: dict = {}
    if up:
        try:
            with urllib.request.urlopen(f"{s.api_url}/api/images/stacks", timeout=3) as r:
                live = json.load(r).get("stacks") or {}
        except (OSError, ValueError):
            live = {}
    return [{"id": k, "name": n, "note": note, "refs": k.startswith("qwen"),
             "ready": bool(live.get(k, {}).get("available", True)) if live else None}
            for k, (n, note) in studio.IMAGE_MODELS.items()]


def estimate(duration_s: int, hero_h3: bool, full_hd: bool = False) -> dict:
    shots = max(1, round(duration_s / 5))
    hero = round(shots * 0.15) if hero_h3 else 0
    per_shot = SEC_PER_SHOT_MIN * (SLOWER_1080 if full_hd else 1.0)
    minutes = CAST_MIN + (shots - hero) * per_shot + hero * H3_SHOT_MIN
    return {"shots": shots, "minutes": round(minutes)}


def _pick(req: dict, key: str, allowed: list[tuple[str, str]], what: str) -> str:
    v = str(req.get(key) or "")
    if v and v not in {k for k, _ in allowed}:
        raise ValueError(f"unknown {what}")
    return v


def _short(req: dict, key: str, n: int = 80) -> str:
    """A one-line free-text field (names, look notes): trimmed, no line breaks."""
    return re.sub(r"\s+", " ", str(req.get(key) or "")).strip()[:n]


def build_args(req: dict, s: config.Settings) -> list[str]:
    """Turn the page's choices into `kino new` arguments. Raises ValueError on
    anything outside the menus, so nothing typed can reach the command line
    except the idea text, which travels as one plain argument."""
    a = ["new"]
    preset = str(req.get("preset") or "")
    if preset and preset not in s.presets:
        raise ValueError("unknown preset")
    story = str(req.get("story_file") or "")
    idea = str(req.get("idea") or "").strip()
    if story:
        p = (STORIES / story).resolve()
        if p.parent != STORIES.resolve() or p.suffix != ".txt" or not p.is_file():
            raise ValueError("story file must be one of the files in stories\\")
        a += ["--idea-file", str(p)]
    elif idea:
        if len(idea) > 20000:
            raise ValueError("idea too long; save it as a story file instead")
        a.append(idea)
    elif req.get("person_upload") or req.get("place_upload") or req.get("product_upload") or req.get("people"):
        a.append("A short film built around the uploaded photos.")
    else:
        raise ValueError("give an idea or pick a story file")
    dur = int(req.get("duration") or 0)
    if dur and not 5 <= dur <= 300:
        raise ValueError("duration must be 5-300 seconds")
    if preset:
        a += ["--preset", preset]
    if dur:
        a += ["--duration", str(dur)]
    writer = str(req.get("writer") or "")
    if writer not in WRITERS:
        raise ValueError("unknown writer")
    if writer:
        a += ["--writer", writer]
    title = str(req.get("title") or "").strip()
    if title:
        a += ["--title", title[:80]]
    product = str(req.get("product") or "")
    if product:
        d = (PRODUCTS / product).resolve()
        if d.parent != PRODUCTS.resolve() or not d.is_dir():
            raise ValueError("product must be a folder in products\\")
        imgs = [str(x) for x in sorted(d.iterdir()) if x.suffix.lower() in IMAGE_EXTS]
        if not imgs:
            raise ValueError(f"no photos in products\\{product}")
        a += ["--product-image", *imgs, "--product-name", str(req.get("product_name") or product)[:60]]
    pu = str(req.get("product_upload") or "")
    if pu and not product:
        mode = str(req.get("item_mode") or "ad")
        if mode not in ("ad", "object"):
            raise ValueError("unknown use for the object")
        imgs = [str(x) for x in studio.upload_files("product", pu)]
        a += ["--product-image", *imgs, "--item-mode", mode]
        if _short(req, "product_name", 60):
            a += ["--product-name", _short(req, "product_name", 60)]
    for key in ("genre", "tone"):
        if _short(req, key, 80):
            a += [f"--{key}", _short(req, key, 80)]
    if req.get("no_style"):
        a.append("--no-style")
    for kind in ("person", "place"):
        uid = str(req.get(f"{kind}_upload") or "")
        if uid:
            a += [f"--{kind}-image", *[str(x) for x in studio.upload_files(kind, uid)]]
            if _short(req, f"{kind}_name", 60):
                a += [f"--{kind}-name", _short(req, f"{kind}_name", 60)]
            if _short(req, f"{kind}_desc", 200):
                a += [f"--{kind}-desc", _short(req, f"{kind}_desc", 200)]
    a += people_args(req.get("people"))
    lang = _pick(req, "language", LANGUAGES, "language")
    if lang:
        a += ["--language", lang]
    sw = str(req.get("story_writer") or "")
    if sw not in WRITERS:
        raise ValueError("unknown story writer")
    if sw:
        a += ["--story-writer", sw]
    vm = _pick(req, "video_model", VIDEO_MODELS, "video model")
    if vm:
        a += ["--video-model", vm]
    cm = _pick(req, "closeup_model", CLOSEUP_MODELS, "close-up model")
    if cm:
        a += ["--closeup-model", cm]
    sm = str(req.get("shorts_mode") or "")
    if sm not in ("", "smart", "crop", "blur", "off"):
        raise ValueError("unknown vertical option")
    if sm:
        a += ["--shorts-mode", sm]
    if req.get("no_plates"):
        a.append("--no-plates")
    after = str(req.get("after") or "")
    if after:
        a += ["--after", _film_dir(after, s).name]
    if req.get("checkpoints"):
        a.append("--checkpoints")
    if req.get("story_only"):
        a.append("--story-only")
    ex = req.get("extras")
    kit = kit_choice(ex)
    if kit:
        a += ["--brand-kit", kit]
    return a + extras_flags(ex)


def people_args(people: object) -> list[str]:
    """--cast-person / --cast-look for each person box (up to 3: name + their own photos)."""
    if not people:
        return []
    if not isinstance(people, list) or len(people) > 3:
        raise ValueError("up to 3 people with photos")
    a: list[str] = []
    names = set()
    for i, p in enumerate(people, 1):
        if not isinstance(p, dict) or not p.get("upload"):
            continue                                  # an empty box
        name = _short(p, "name", 60)
        if not name:
            raise ValueError(f"person {i}: give their name, as the script calls them (e.g. Ayesha)")
        if name.lower() in names:
            raise ValueError(f"two people are called {name}; give each their own name")
        names.add(name.lower())
        a += ["--cast-person", name, *[str(x) for x in studio.upload_files("person", str(p["upload"]))]]
        look = _short(p, "desc", 200)
        if look:
            a += ["--cast-look", f"{name}={look}"]
    return a


def kit_choice(ex: object) -> str:
    """The brand kit the box picked: a kit's slug, "none", or "" (not said)."""
    k = str(ex.get("kit") or "") if isinstance(ex, dict) else ""
    if k and k != brand.NONE:
        brand.get(k)                    # raises BrandError (a ValueError) for a kit that is gone
    return k


CORNER_LIST = ("top-right", "top-left", "bottom-right", "bottom-left")


def extras_flags(ex: object) -> list[str]:
    """`kino` extras flags from the page's extras box, checked here: files only from
    uploads/extra and uploads/music, every other value from the menus or as plain
    text that travels as one argument."""
    if not ex:
        return []
    if not isinstance(ex, dict):
        raise ValueError("extras: unexpected value")
    a: list[str] = []
    for name, kind in (("intro", "extra"), ("outro", "extra"), ("side", "extra"), ("logo", "extra"),
                       ("music", "music"), ("cover_pic", "extra"), ("channel_icon", "extra")):
        uid = str(ex.get(f"{name}_upload") or "")
        if uid:
            a += [f"--{name.replace('_', '-')}", str(studio.upload_files(kind, uid)[0])]
    def has(name: str) -> bool:            # picked now, or kept from before (a film's card, a series)
        return bool(ex.get(f"{name}_upload") or ex.get(f"{name}_have"))
    for name, default, top in (("intro", 3, 15), ("outro", 4, 15)):
        if has(name):
            try:
                secs = float(ex.get(f"{name}_s") or default)
            except (TypeError, ValueError) as e:
                raise ValueError(f"{name}: seconds must be a number") from e
            if not 1 <= secs <= top:
                raise ValueError(f"{name}: show it for 1 to {top} seconds")
            a += [f"--{name}-s", f"{secs:g}"]
    if has("side"):
        a += ["--side-pos", _menu(ex, "side_pos", CORNER_LIST, "bottom-right"),
              "--side-size", _menu(ex, "side_size", ("small", "medium", "large"), "medium")]
    mark = " ".join(str(ex.get("brand") or "").split())[:40]
    if mark:
        a += ["--watermark", mark]
    if has("logo") or mark:
        a += ["--logo-pos", _menu(ex, "logo_pos", CORNER_LIST, "top-right"),
              "--logo-opacity", _menu(ex, "logo_opacity", ("100", "80", "60", "40"), "100")]
    if has("channel_icon"):
        a += ["--endcard", _menu(ex, "endcard", ("center", "corner"), "center"),
              "--endcard-s", _menu(ex, "endcard_s", ("2", "3", "4", "5", "6", "8", "10"), "4"),
              "--subscribe-text", " ".join(str(ex.get("subscribe_text") or "").split())[:24]]
        name = " ".join(str(ex.get("channel_name") or "").split())[:40]
        if name:
            a += ["--channel-name", name]
    if has("music"):
        a += ["--music-level", _menu(ex, "music_level", ("low", "medium", "high"), "low")]
    for flag in ("subtitles", "progress", "posting", "polish", "clean_voice"):
        if ex.get(flag):
            a.append(f"--{flag.replace('_', '-')}")
    if ex.get("subtitles"):
        a += ["--subtitle-style", _menu(ex, "subtitle_style", ("classic", "pop"), "classic")]
    if ex.get("loudness") is False:
        a.append("--no-loudness")
    for name, limit in (("caption", 200), ("hook", 80), ("cta", 80), ("cover_text", 40)):
        text = " ".join(str(ex.get(name) or "").split())[:limit]
        if text:
            a += [f"--{name.replace('_', '-')}", text]
    if a.count("--caption"):
        a += ["--caption-pos", _menu(ex, "caption_pos", ("top", "bottom"), "top")]
    for name in ("hook", "cta"):                     # how long the hook / end text stays (1-10 s)
        if f"--{name}" in a:
            a += [f"--{name}-s", _menu(ex, f"{name}_s", ("1", "2", "3", "4", "5", "6", "8", "10"), "3")]
    cover = str(ex.get("cover") or "")
    if cover not in ("", "frame", "picture"):
        raise ValueError("cover: from the best frame or from a picture")
    if cover == "picture" and not ex.get("cover_pic_upload") and not ex.get("cover_pic_have"):
        raise ValueError("cover: add the picture for it, or use the best frame")
    if cover:
        a += ["--cover", cover]
    return a


def _menu(ex: dict, key: str, allowed: tuple, default: str) -> str:
    v = ex.get(key) or default
    v = f"{v:g}" if isinstance(v, float) else str(v)
    if v not in allowed:
        raise ValueError(f"{key.replace('_', ' ')}: one of {', '.join(allowed)}")
    return v


def card_flags(ex: object) -> list[str]:
    """Flags for a box that shows what a film (or series) already has: files not
    picked again stay, everything else is said outright (off, empty, removed)."""
    if not isinstance(ex, dict):
        raise ValueError("extras: unexpected value")
    flags = extras_flags(ex)
    for flag in ("subtitles", "progress", "posting", "polish", "clean_voice"):
        if not ex.get(flag):
            flags.append(f"--no-{flag.replace('_', '-')}")
    if ex.get("loudness") is not False:
        flags.append("--loudness")
    if not ex.get("cover"):
        flags += ["--cover", "none"]
    drop = removed(ex)
    drop += [k for k in ("caption", "hook", "cta", "cover_text", "brand", "channel_name")
             if not " ".join(str(ex.get(k) or "").split())]
    return flags + (["--drop", *drop] if drop else [])


def removed(ex: dict) -> list[str]:
    """Pictures and music the box asked to remove (and did not replace)."""
    return [k for k in ("intro", "outro", "side", "logo", "music", "cover_pic", "channel_icon")
            if ex.get(f"{k}_remove") and not ex.get(f"{k}_upload")]


def extras_job_args(req: dict, s: config.Settings) -> list[str]:
    """`kino extras <film>` from a film card. With "Add my brand kit" only what the box
    sets outright is sent (an untouched off switch must not turn the kit's choice off)."""
    d = _film_dir(str(req.get("folder") or ""), s)
    if film_busy(d):
        raise ValueError("this film is busy (rendering or a language change); try when it ends")
    ex = req.get("extras")
    kit = kit_choice(ex)
    if kit and kit != brand.NONE:
        drop = removed(ex)
        return ["extras", d.name, "--brand-kit", kit, *extras_flags(ex), *(["--drop", *drop] if drop else [])]
    return ["extras", d.name, *card_flags(ex)]


def brand_action(req: dict) -> list[dict]:
    """The Brand tab: save (create or change) a kit, make one the default, or remove
    one (moved aside, not deleted). Returns every kit."""
    action = str(req.get("action") or "save")
    name = str(req.get("name") or "").strip()
    if action == "default":
        brand.set_default(name or brand.NONE)
    elif action == "remove":
        brand.remove(name)
    elif action == "save":
        if not name:
            raise ValueError("give the kit a name, e.g. \"My channel\" or \"Dr Rabia clinic\"")
        slug = str(req.get("slug") or "")           # "" = a new kit
        if slug:
            current = brand.get(slug)["extras"]
        else:
            slug = brand.slug_of(name)
            if any(k["slug"] == slug for k in brand.kits()):
                raise ValueError(f"a kit called '{name}' already exists; pick it from the list to change it")
            current = {}
        _save_extras(req.get("extras"), brand.folder(slug), current,
                     lambda new: brand.save(slug, new, title=name))
        if req.get("default") is not None:
            if req.get("default"):
                brand.set_default(slug)
            elif brand.default() == slug:
                brand.set_default(brand.NONE)
    else:
        raise ValueError("unknown brand kit action")
    return brand.kits()


def series_extras(req: dict) -> dict:
    """Save the extras every new episode of a series starts with."""
    import argparse
    from . import cli
    d = series.load(str(req.get("slug") or ""))
    box = req.get("extras")
    if isinstance(box, dict) and "kit" in box:
        kit = kit_choice(box)               # "" = the default kit, "none", or a kit
        series.update(d["slug"], lambda x: x.__setitem__("brand_kit", kit))
    return _save_extras(box, series.folder(d["slug"]) / "extras", d.get("extras"),
                        lambda new: series.update(d["slug"], lambda x: x.__setitem__("extras", new)))


def _save_extras(box: object, folder: Path, current: dict | None, store) -> dict:
    """The box's values (as a card: off and empty said outright) over current, files
    copied into folder; store(new) saves them."""
    import argparse
    from . import cli
    p = argparse.ArgumentParser(exit_on_error=False)
    cli.extras_args(p)
    try:
        a = p.parse_args(card_flags(box))
        new = cli.extras_from_args(a, folder, current)
    except (SystemExit, argparse.ArgumentError) as e:
        raise ValueError(str(e) or "extras: not saved") from e
    new = new if new is not None else current or {}
    store(new)
    return new


def runs(s: config.Settings, up: bool | None = None) -> list[dict]:
    """Every film folder, newest first, with the engine's live state when it is up.
    The engine is checked once: a refused connection costs ~2 s on Windows."""
    if up is None:
        up = engine_up(s)
    out = []
    for d in sorted(s.projects_dir.glob("*"), reverse=True):
        f = d / "state.json"
        if not f.is_file():
            continue
        try:
            st = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        item = {"folder": d.name, "folder_path": str(d), "title": st.get("title", d.name), "stage": st.get("stage"),
                "writer": st.get("writer"), "master": st.get("master"), "tight": st.get("tight"),
                "shorts": st.get("shorts"), "cast": (d / "raw" / "cast").is_dir() or (d / "cast").is_dir(),
                "language": st.get("language") or "", "running": studio.pid_alive(st.get("driver_pid")),
                # finished film without its fast cut or vertical copy: Resume makes them
                "can_finish": st.get("stage") == "assembled" and not (st.get("tight") and st.get("shorts")),
                "dubs": {k: v.get("shorts") or v.get("video") for k, v in (st.get("dubs") or {}).items()},
                "multi_audio": st.get("multi_audio") or "",
                "extras": st.get("extras") or {},
                "posts": [v.get("out") for v in (st.get("posts") or {}).values() if v.get("out")],
                "covers": [v.get("out") for v in (st.get("covers") or {}).values() if v.get("out")],
                "posting": st.get("posting") or ""}
        if up and st.get("stage") != "assembled":
            try:
                with urllib.request.urlopen(f"{s.api_url}/api/projects/{st['pid']}/eta", timeout=3) as r:
                    eta = json.load(r)
                item.update(remaining=eta.get("remaining"), eta_min=eta.get("eta_min"))
            except (OSError, ValueError, KeyError):
                pass
        out.append(item)
    return out[:30]


def engine_up(s: config.Settings) -> bool:
    """A plain TCP connect: answers in milliseconds either way, unlike an HTTP
    request that Windows retries for ~2 s when nothing listens."""
    import socket
    from urllib.parse import urlsplit
    u = urlsplit(s.api_url)
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 80), timeout=0.5):
            return True
    except OSError:
        return False


def start_engine() -> None:
    """Open E:\\Kinoloom\\start.bat in its own window, unless it is already up."""
    bat = ENGINE_ROOT / "start.bat"
    if not bat.is_file():
        raise ValueError(f"{bat} not found")
    subprocess.Popen(["cmd", "/c", "start", "Kinoloom engine", str(bat)], cwd=ENGINE_ROOT)


def wait_engine(s: config.Settings, timeout_s: int) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        if engine_up(s):
            time.sleep(5)                     # let it finish loading its routes
            return True
        time.sleep(3)
    return False


def _new_console() -> int:
    return getattr(subprocess, "CREATE_NEW_CONSOLE", 0)


JOB_KINDS = {"new": "Film", "resume": "Film", "dub": "Language change", "dub-video": "Dub my video",
             "shorts": "Vertical copy", "series": "Season plan", "extras": "Extras"}


def job_title(args: list[str]) -> str:
    """A first title for the Tasks panel; the job itself sends a better one once it knows."""
    kind = JOB_KINDS.get(args[0], args[0]) if args else "Job"
    if args[:2] == ["series", "plan"] and len(args) > 2:
        return f"Season plan: {args[2]}"
    if args and args[0] == "new" and "--series" in args:
        ep = args[args.index("--episode") + 1] if "--episode" in args else "next"
        return f"Episode {ep}: {args[args.index('--series') + 1]}"
    def val(flag: str) -> str:
        return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else ""
    what = val("--title") or (Path(args[1]).name if len(args) > 1 and not args[1].startswith("-") else "")
    to = val("--to")
    return " ".join(x for x in (kind + ":", what, f"-> {to}" if to else "") if x)


def start_film(args: list[str], base: Path | None = None) -> int:
    """Launch the run in its own window (it outlives the browser) and put it on the
    Tasks panel. Returns the PID."""
    job = jobs.create(args[0] if args else "job", job_title(args), args, base)
    jobs.prune(base)
    p = subprocess.Popen([sys.executable, "-m", "kino", *args], cwd=PIPELINE, creationflags=_new_console(),
                         env={**os.environ, "PYTHONUTF8": "1", jobs.ENV: job["id"]})
    jobs.update(job["id"], base, pid=p.pid, status="running")
    return p.pid


def job_list(base: Path | None = None) -> list[dict]:
    """Every job, newest first. A job whose window is gone without saying it finished
    was closed or killed: it shows as stopped."""
    out = []
    for j in jobs.all_jobs(base):
        if j.get("status") in ("starting", "running") and not studio.pid_alive(j.get("pid")):
            # give a just-launched job a few seconds to get its PID written
            if j.get("pid") or (j.get("started") or 0) < time.time() - 20:
                j = jobs.update(j["id"], base, status="stopped", ended=j.get("updated")) or j
        out.append(j)
    return out


def kill_tree(pid: int) -> None:
    """End the job's window and everything it started (ffmpeg, whisper)."""
    subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def stop_job(job_id: str, s: config.Settings, base: Path | None = None) -> None:
    """Stop a job. A film is also stopped in the engine (Resume carries on later);
    a dub or vertical copy simply ends and can be run again."""
    j = jobs.read(job_id, base)
    if not j:
        raise ValueError("no such task")
    film = j.get("film") or ""
    problem = ""
    if j.get("kind") in ("new", "resume") and film and not film_finished(film, s):
        try:
            stop_film(film, s)
        except NotInEngine:
            pass                                  # still writing the story: ending the window is enough
        except ValueError as e:
            problem = str(e)                      # end the window anyway, but say the engine goes on
    # only a window that is still ours: its old number may belong to another program now
    if j.get("pid") and studio.pid_alive(j["pid"]) and is_kino(int(j["pid"])):
        kill_tree(j["pid"])
    jobs.update(job_id, base, status="stopped", ended=time.time(),
                **({"message": f"window closed, but {problem}"} if problem else {}))
    if problem:
        raise ValueError(problem)


def retry_job(job_id: str, s: config.Settings, base: Path | None = None) -> int:
    """Run a finished, failed or stopped job again with the same choices. A film
    carries on from where it stopped instead of starting over."""
    j = jobs.read(job_id, base)
    if not j:
        raise ValueError("no such task")
    if j.get("status") in ("starting", "running"):
        raise ValueError("it is still running")
    args = list(j.get("args") or [])
    if j.get("kind") in ("new", "resume") and j.get("film"):
        args = ["resume", j["film"]]
    if not args or args[0] not in JOB_KINDS:
        raise ValueError("this task cannot be run again")
    if args[0] in ("resume", "dub", "extras") and len(args) > 1 and film_busy(_film_dir(args[1], s)):
        raise ValueError("this film is already running in its own window")
    if args[0] in ("new", "resume", "dub") and not engine_up(s):
        raise ValueError("start the engine first")
    return start_film(args, base)


def clear_jobs(job_id: str = "", base: Path | None = None) -> int:
    """Remove one finished task, or every finished one, from the list."""
    n = 0
    for j in jobs.all_jobs(base):
        if j.get("status") in ("starting", "running"):
            continue
        if not job_id or j["id"] == job_id:
            jobs.remove(j["id"], base)
            n += 1
    return n


def film_busy(d: Path) -> bool:
    """A film whose window (render, extras or a language change) is still open.
    Two windows on one film would overwrite each other's state.json."""
    try:
        st = json.loads((d / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return studio.driver_alive(st.get("driver_pid"))


# ---- series ------------------------------------------------------------------------
def series_view(s: config.Settings) -> list[dict]:
    """Every series with its episodes (planned and made) and what is next."""
    out = []
    for d in series.all_series():
        made = d.get("episodes") or {}
        eps = {int(e["n"]): {"n": int(e["n"]), "title": e.get("title") or "", "synopsis": e.get("synopsis") or "",
                             "scripted": bool(e.get("script"))} for e in d["plan"]["episodes"]}
        for k, rec in made.items():
            row = eps.setdefault(int(k), {"n": int(k), "title": rec.get("title") or "", "synopsis": "", "scripted": False})
            row.update(film=rec.get("film") or "", video=rec.get("video") or "",
                       status=series.episode_status(rec, s.projects_dir))
        out.append({"slug": d["slug"], "title": d["title"], "premise": d["premise"], "logline": d["plan"]["logline"],
                    "language": d.get("language") or "", "preset": d.get("preset") or "",
                    "episode_s": d.get("episode_s"), "next": series.next_number(d, s.projects_dir),
                    "folder": str(series.folder(d["slug"])), "extras": d.get("extras") or {}, "brand_kit": d.get("brand_kit") or "",
                    "cast": [{"id": k, "name": v.get("name") or k, "photo": bool(v.get("photo"))}
                             for k, v in (d.get("cast") or {}).items()],
                    "episodes": [eps[k] for k in sorted(eps)]})
    return out


def series_new(req: dict, s: config.Settings) -> dict:
    preset = str(req.get("preset") or "")
    if preset and preset not in s.presets:
        raise ValueError("unknown style")
    d = series.create(str(req.get("title") or ""), str(req.get("premise") or ""),
                      _pick(req, "language", LANGUAGES, "language"), preset, int(req.get("episode_s") or series.EPISODE_S))
    history.add("series", d["premise"], series=d["slug"], title=d["title"])
    return {"slug": d["slug"]}


def series_plan_args(req: dict) -> list[str]:
    slug = series.load(str(req.get("slug") or ""))["slug"]
    n = int(req.get("episodes") or 0)
    if not 1 <= n <= series.MAX_EPISODES:
        raise ValueError(f"plan 1-{series.MAX_EPISODES} episodes")
    a = ["series", "plan", slug, "--episodes", str(n)]
    story = str(req.get("story_file") or "")
    if story:
        p = (STORIES / story).resolve()
        if p.parent != STORIES.resolve() or p.suffix != ".txt" or not p.is_file():
            raise ValueError("the script must be one of the files in stories\\")
        a += ["--script-file", str(p)]
    w = str(req.get("writer") or "")
    if w not in WRITERS:
        raise ValueError("unknown writer")
    return a + (["--writer", w] if w else [])


def episode_args(req: dict, s: config.Settings) -> list[str]:
    d = series.load(str(req.get("slug") or ""))
    n = int(req.get("episode") or 0) or series.next_number(d, s.projects_dir)
    if not 1 <= n <= 999:
        raise ValueError("unknown episode")
    rec = (d.get("episodes") or {}).get(str(n)) or {}
    if series.episode_status(rec, s.projects_dir) == "making":
        raise ValueError(f"episode {n} is being made right now")
    a = ["new", "--series", d["slug"], "--episode", str(n)]
    notes = str(req.get("notes") or "").strip().lstrip("-").strip()  # a leading dash would read as a flag
    if len(notes) > 4000:
        raise ValueError("the notes are too long")
    if notes:
        a.append(notes)
    for key, flag, allowed in (("video_model", "--video-model", VIDEO_MODELS), ("closeup_model", "--closeup-model", CLOSEUP_MODELS)):
        v = _pick(req, key, allowed, key.replace("_", " "))
        if v:
            a += [flag, v]
    sw = str(req.get("story_writer") or "")
    if sw not in WRITERS:
        raise ValueError("unknown story writer")
    a += people_args(req.get("people"))       # new real people join the series cast after casting
    return a + (["--story-writer", sw] if sw else [])


def series_photo(slug: str, cid: str) -> Path:
    d = series.load(slug)
    rec = (d.get("cast") or {}).get(cid) or (d.get("places") or {}).get(cid) or {}
    base = series.folder(slug).resolve()
    p = (base / str(rec.get("photo") or "")).resolve()
    if not rec.get("photo") or base not in p.parents or not p.is_file():
        raise ValueError("no picture")
    return p


def resume_film(folder: str, s: config.Settings) -> int:
    d = _film_dir(folder, s)
    if film_busy(d):
        raise ValueError("this film is already running in its own window")
    return start_film(["resume", d.name])


DUBBED = REPO / "dubbed"
VERTICAL = REPO / "vertical"
MAX_VIDEO = 2 * 1024 ** 3


def _film_dir(folder: str, s: config.Settings) -> Path:
    d = (s.projects_dir / folder).resolve()
    if d.parent != s.projects_dir.resolve() or not (d / "state.json").is_file():
        raise ValueError("unknown film folder")
    return d


def film_speakers(folder: str, s: config.Settings) -> list[str]:
    """Who speaks in a finished film (cast ids), for the voice menus."""
    st = json.loads((_film_dir(folder, s) / "state.json").read_text(encoding="utf-8"))
    rows = Engine(s.api_url, s.request_timeout_s).shots(st["pid"])
    seen: list[str] = []
    for r in sorted(rows, key=lambda r: str(r.get("shot_id"))):
        for d in (r.get("json") or {}).get("dialogue") or []:
            c = str((d or {}).get("char") or "")
            if c and c not in seen:
                seen.append(c)
    return seen


def dub_args(req: dict, s: config.Settings) -> list[str]:
    """`kino dub` arguments from the page, checked against the menus."""
    d = _film_dir(str(req.get("folder") or ""), s)
    if film_busy(d):
        raise ValueError("this film is busy (rendering or another language); try when it ends")
    folder = d.name
    lang = str(req.get("language") or "")
    if not lang or lang not in {k for k, _ in LANGUAGES}:
        raise ValueError("pick a language")
    names = {v["name"] for v in voice.list_voices()} | {"original"}
    pairs = []
    for who, v in dict(req.get("voices") or {}).items():
        if not re.fullmatch(r"[a-z0-9_]{1,40}", str(who)) or str(v) not in names:
            raise ValueError(f"unknown voice choice for {who}")
        if v != "original":
            pairs.append(f"{who}={v}")
    a = ["dub", folder, "--to", lang]
    if req.get("fresh"):
        a.append("--fresh")
    return a + (["--voice", *pairs] if pairs else [])


def save_voice(name: str, f: dict) -> str:
    """A recording from the page (upload or the Record button) becomes a voice sample."""
    import base64
    data = base64.b64decode(str(f.get("data") or "").split(",", 1)[-1])
    if not 1000 < len(data) < 40 * 1024 * 1024:
        raise ValueError("the recording is empty or over 40 MB")
    ext = re.sub(r"[^a-z0-9]", "", Path(str(f.get("name") or "x.wav")).suffix.lower())[:5] or "wav"
    d = studio.UPLOADS / "voice"
    d.mkdir(parents=True, exist_ok=True)
    src = d / f"{voice.voice_name(name)}.{ext}"
    src.write_bytes(data)
    return str(voice.add_voice(name, src))


def save_video(name: str, stream, size: int) -> Path:
    """A video sent as the raw request body, written to disk in chunks."""
    if not 0 < size <= MAX_VIDEO:
        raise ValueError("the video is empty or over 2 GB")
    ext = Path(name).suffix.lower()
    if ext not in (".mp4", ".mov", ".mkv", ".webm", ".m4v"):
        raise ValueError("use an mp4, mov, mkv or webm video")
    from datetime import datetime
    d = studio.UPLOADS / "video" / f"{datetime.now():%Y%m%d-%H%M%S}-video"
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{safe_name(Path(name).stem)}{ext}"
    left = size
    with out.open("wb") as fh:
        while left:
            chunk = stream.read(min(left, 1 << 20))
            if not chunk:
                break
            fh.write(chunk)
            left -= len(chunk)
    if left:
        out.unlink(missing_ok=True)
        raise ValueError("the upload stopped halfway; try again")
    return out


def dub_video_args(req: dict) -> list[str]:
    uid = str(req.get("video_upload") or "")
    d = studio.upload_dir("video", uid)
    vids = [p for p in d.iterdir() if p.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm", ".m4v")]
    if not vids:
        raise ValueError("that video upload is gone")
    lang = str(req.get("language") or "")
    if not lang or lang not in {k for k, _ in LANGUAGES}:
        raise ValueError("pick a language")
    v = str(req.get("voice") or "original")
    if v != "original" and v not in {x["name"] for x in voice.list_voices()}:
        raise ValueError("unknown voice")
    DUBBED.mkdir(exist_ok=True)
    return ["dub-video", str(vids[0]), "--to", lang, "--voice", v, "--out", str(DUBBED)]


def shorts_video_args(req: dict) -> list[str]:
    """A vertical (9:16) copy of any uploaded video, saved in vertical\\."""
    uid = str(req.get("video_upload") or "")
    d = studio.upload_dir("video", uid)
    vids = [p for p in d.iterdir() if p.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm", ".m4v")]
    if not vids:
        raise ValueError("that video upload is gone")
    mode = str(req.get("mode") or "smart")
    if mode not in ("smart", "blur", "crop"):
        raise ValueError("unknown vertical option")
    return ["shorts", str(vids[0]), "--mode", mode, "--out", str(VERTICAL)]


def voice_status(s: config.Settings) -> dict:
    DUBBED.mkdir(exist_ok=True)
    VERTICAL.mkdir(exist_ok=True)
    spk = voice.make(s)
    if hasattr(spk, "wait_s"):
        spk.wait_s = 0          # the page asks often: look once, never wait
    if hasattr(spk, "exe"):
        spk.exe = ""            # and never open the app: only a real dub does that
    missing = spk.ready()
    if missing and getattr(spk, "auto", False):
        missing = "VoiceStudio is closed; a language change opens it by itself."
    return {"engine": spk.name, "missing": missing, "voices": voice.list_voices(),
            "dubbed": str(DUBBED), "vertical": str(VERTICAL)}


def stop_film(folder: str, s: config.Settings) -> None:
    """Press Stop in the engine for this film. Its window then ends on its own and
    is never restarted automatically; Resume carries on from the same shot."""
    d = (s.projects_dir / folder).resolve()
    if d.parent != s.projects_dir.resolve() or not (d / "state.json").is_file():
        raise ValueError("unknown film folder")
    st = json.loads((d / "state.json").read_text(encoding="utf-8"))
    if not st.get("pid"):
        raise NotInEngine("the film is not in the engine yet")
    # a Stop that never reached the engine left a film rendering on its own (3 Dec 2026):
    # ask until the engine says it stopped, and say so if it never does
    eng = Engine(s.api_url, min(s.request_timeout_s, 20))
    last = ""
    for attempt in range(STOP_TRIES):
        try:
            eng.stop(st["pid"])
            status = str(eng.project(st["pid"]).get("status") or "")
            if status not in STILL_GOING:
                return
            last = f"the engine still says {status}"
        except EngineError as e:
            last = str(e)
        time.sleep(STOP_WAIT_S)
    raise ValueError(f"the engine did not stop this film ({last}). Press Stop again, or open the engine page.")


def film_finished(folder: str, s: config.Settings) -> bool:
    """Assembled already: a stop sent to the engine would only mark it paused there."""
    try:
        st = json.loads((s.projects_dir / folder / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return st.get("stage") == "assembled"


def stop_running(folder: str, s: config.Settings) -> None:
    """Stop button of a film's own card: whatever is working on that film. A render is
    stopped in the engine; a finished film's dub or extras only have their window ended
    (a stop sent to the engine would mark a finished film as paused there)."""
    d = (s.projects_dir / folder).resolve()
    if d.parent != s.projects_dir.resolve() or not (d / "state.json").is_file():
        raise ValueError("unknown film folder")
    st = json.loads((d / "state.json").read_text(encoding="utf-8"))
    problem = ""
    if st.get("stage") != "assembled":
        try:
            stop_film(folder, s)
        except NotInEngine:
            pass
        except ValueError as e:
            problem = str(e)
    pid = st.get("driver_pid")
    if pid and pid != os.getpid() and studio.pid_alive(pid) and is_kino(int(pid)):
        kill_tree(int(pid))
    if problem:
        raise ValueError(f"window closed, but {problem}")


is_kino = studio.is_kino


STOP_TRIES, STOP_WAIT_S = 3, 1.0
STILL_GOING = {"running", "rendering"}


class NotInEngine(ValueError):
    """The film is still being written: there is nothing to stop in the engine."""


OPENABLE = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".m4a", ".wav", ".mp3", ".srt", ".txt", ".png", ".jpg",
            ".jpeg", ".webp", ".json", ".jsonl", ".log"}


def open_path(path: str, s: config.Settings) -> None:
    """Open a film, folder or story in Windows, only inside this project or the engine output."""
    p = Path(path).resolve()
    allowed = [REPO.resolve(), (ENGINE_ROOT / "output").resolve(), s.projects_dir.resolve()]
    inside = any(p == a or a in p.parents for a in allowed)
    # folders and media only: opening a .bat or .ps1 from here would run it
    if not inside or not p.exists() or (p.is_file() and p.suffix.lower() not in OPENABLE):
        raise ValueError("not allowed")
    os.startfile(str(p))  # type: ignore[attr-defined]  # Windows only


def save_story(name: str, text: str) -> str:
    STORIES.mkdir(exist_ok=True)
    if not text.strip():
        raise ValueError("the story is empty")
    p = STORIES / f"{safe_name(name)}.txt"
    p.write_text(text.strip() + "\n", encoding="utf-8")
    return p.name


def local_host(name: str | None) -> bool:
    return (name or "").lower() in ("127.0.0.1", "localhost")


def make_handler(settings_loader) -> type[BaseHTTPRequestHandler]:
    def engine() -> Engine:
        s = settings_loader()
        return Engine(s.api_url, s.request_timeout_s)

    maker = studio.ImageMaker(engine)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            log.debug(fmt, *args)

        def _send(self, code: int, body, ctype: str = "application/json") -> None:
            raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _local_origin(self) -> bool:
            # a page on another site must not drive this server: the Origin must be this
            # PC exactly ("http://127.0.0.1.evil.com" passed the old prefix test)
            origin = self.headers.get("Origin", "")
            return not origin or local_host(urllib.parse.urlsplit(origin).hostname)

        def _local_host(self) -> bool:
            # DNS rebinding: a site whose name points at 127.0.0.1 still sends its own Host
            return local_host(urllib.parse.urlsplit("//" + self.headers.get("Host", "")).hostname)

        def _q(self, key: str) -> str:
            return (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get(key) or [""])[0]

        def do_GET(self) -> None:
            if not self._local_host():
                self._send(403, {"error": "local use only"})
                return
            try:
                self._get()
            except Exception as e:  # noqa: BLE001 - answer the page instead of dropping the connection
                log.exception("GET %s failed", self.path)
                self._send(500, {"error": str(e)[:300]})

        def _get(self) -> None:
            s = settings_loader()
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif path == "/api/options":
                self._send(200, options(s))
            elif path == "/api/runs":
                up = engine_up(s)
                self._send(200, {"runs": runs(s, up), "engine_up": up})
            elif path == "/api/jobs":
                self._send(200, {"jobs": job_list()})
            elif path == "/api/series":
                self._send(200, {"series": series_view(s)})
            elif path == "/api/series-photo":
                try:
                    pic = series_photo(self._q("slug"), self._q("id"))
                except (ValueError, series.SeriesError):
                    self._send(404, {"error": "no picture"})
                    return
                self._send(200, pic.read_bytes(), "image/png" if pic.suffix == ".png" else "image/jpeg")
            elif path == "/api/history":
                self._send(200, {"prompts": history.recent(40)})
            elif path == "/api/voices":
                self._send(200, voice_status(s))
            elif path == "/api/voice-sample":
                try:
                    self._send(200, voice.sample_for(self._q("name")).read_bytes(), "audio/wav")
                except (voice.VoiceError, ValueError):
                    self._send(404, {"error": "no such voice"})
            elif path == "/api/film-speakers":
                try:
                    self._send(200, {"speakers": film_speakers(self._q("folder"), s)})
                except (ValueError, OSError, EngineError) as e:
                    self._send(400, {"error": f"start the engine first ({e})"[:200]})
            elif path == "/api/images":
                self._send(200, {"jobs": maker.status(), "gallery": studio.gallery(), "folder": str(studio.IMAGES)})
            elif path == "/api/picture":
                try:
                    pic = studio.gallery_file(self._q("name"))
                except ValueError:
                    self._send(404, {"error": "no such picture"})
                    return
                ctype = {".png": "image/png", ".webp": "image/webp"}.get(pic.suffix.lower(), "image/jpeg")
                self._send(200, pic.read_bytes(), ctype)
            elif path == "/api/story":
                p = (STORIES / self._q("name")).resolve()
                if p.parent == STORIES.resolve() and p.is_file():
                    self._send(200, {"text": p.read_text(encoding="utf-8")})
                else:
                    self._send(404, {"error": "no such story"})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._local_origin() or not self._local_host():
                self._send(403, {"error": "local use only"})
                return
            s = settings_loader()
            try:
                size = int(self.headers.get("Content-Length", 0))
                if self.path.startswith("/api/upload-video"):
                    out = save_video(self._q("name") or "video.mp4", self.rfile, size)
                    self._send(200, {"ok": True, "id": out.parent.name, "file": out.name})
                    return
                if size > MAX_BODY:
                    raise ValueError("too much data at once; send fewer or smaller photos")
                req = json.loads(self.rfile.read(size) or b"{}")
                path = self.path
                if path == "/api/estimate":
                    cm = str(req.get("closeup_model") or s.video_models.get("hero") or "same")
                    vm = str(req.get("video_model") or s.video_family)
                    self._send(200, estimate(int(req.get("duration") or s.duration_s), cm != "same",
                                             vm == "ltx25_s6_cq"))
                elif path == "/api/command":
                    args = build_args(req, s)
                    self._send(200, {"command": command_text(args)})
                elif path == "/api/start":
                    args = build_args(req, s)             # check the choices before starting anything
                    if not engine_up(s):
                        # start the engine for the user and wait for it (about a minute)
                        start_engine()
                        if not wait_engine(s, 180):
                            raise ValueError("the engine did not start within 3 minutes; look at its window")
                    self._send(200, {"ok": True, "pid": start_film(args), "command": command_text(args)})
                elif path == "/api/series/new":
                    self._send(200, {"ok": True, **series_new(req, s)})
                elif path == "/api/series/plan":
                    self._send(200, {"ok": True, "pid": start_film(series_plan_args(req))})
                elif path == "/api/series/episode":
                    args = episode_args(req, s)
                    if not engine_up(s):
                        start_engine()
                        if not wait_engine(s, 180):
                            raise ValueError("the engine did not start within 3 minutes; look at its window")
                    self._send(200, {"ok": True, "pid": start_film(args)})
                elif path == "/api/resume":
                    self._send(200, {"ok": True, "pid": resume_film(str(req.get("folder")), s)})
                elif path == "/api/dub":
                    args = dub_args(req, s)
                    if not engine_up(s):
                        raise ValueError("start the engine first (it knows who says what in each shot)")
                    self._send(200, {"ok": True, "pid": start_film(args)})
                elif path == "/api/brand":
                    self._send(200, {"ok": True, "kits": brand_action(req)})
                elif path == "/api/series/extras":
                    self._send(200, {"ok": True, "extras": series_extras(req)})
                elif path == "/api/extras":
                    self._send(200, {"ok": True, "pid": start_film(extras_job_args(req, s))})
                elif path == "/api/shorts-video":
                    self._send(200, {"ok": True, "pid": start_film(shorts_video_args(req)), "out": str(VERTICAL)})
                elif path == "/api/dub-video":
                    self._send(200, {"ok": True, "pid": start_film(dub_video_args(req))})
                elif path == "/api/voice-add":
                    self._send(200, {"ok": True, "sample": save_voice(str(req.get("name") or ""), dict(req.get("file") or {}))})
                elif path == "/api/jobs/stop":
                    stop_job(str(req.get("id") or ""), s)
                    self._send(200, {"ok": True})
                elif path == "/api/jobs/retry":
                    self._send(200, {"ok": True, "pid": retry_job(str(req.get("id") or ""), s)})
                elif path == "/api/jobs/clear":
                    self._send(200, {"ok": True, "removed": clear_jobs(str(req.get("id") or ""))})
                elif path == "/api/stop":
                    stop_running(str(req.get("folder")), s)
                    self._send(200, {"ok": True})
                elif path == "/api/upload":
                    self._send(200, {"ok": True, **studio.save_upload(str(req.get("kind")), list(req.get("files") or []))})
                elif path == "/api/image":
                    if not engine_up(s):
                        start_engine()
                        if not wait_engine(s, 180):
                            raise ValueError("the engine did not start within 3 minutes; look at its window")
                    ref = str(req.get("ref_upload") or "")
                    refs = studio.upload_files("ref", ref) if ref else []
                    job = maker.submit(str(req.get("prompt") or ""), str(req.get("model") or ""),
                                       str(req.get("size") or ""), int(req.get("count") or 1), refs,
                                       str(req.get("follow") or "close"), str(req.get("purpose") or ""))
                    history.add("picture", str(req.get("prompt") or ""), model=job.model, size=job.size,
                                photos=len(refs), follow=str(req.get("follow") or "close") if refs else "")
                    self._send(200, {"ok": True, "job": job.id})
                elif path == "/api/open":
                    open_path(str(req.get("path")), s)
                    self._send(200, {"ok": True})
                elif path == "/api/save-story":
                    self._send(200, {"ok": True, "file": save_story(str(req.get("name") or "story"), str(req.get("text") or ""))})
                elif path == "/api/start-engine":
                    start_engine()
                    self._send(200, {"ok": True})
                else:
                    self._send(404, {"error": "not found"})
            except (ValueError, OSError, voice.VoiceError) as e:
                self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001 - answer the page instead of dropping the connection
                log.exception("POST %s failed", self.path)
                self._send(500, {"error": str(e)[:300]})

    return Handler


def command_text(args: list[str]) -> str:
    """The same film as a run.ps1 command, shown on the review step so it can be reused."""
    out, i = [".\\run.ps1"], 0
    flag = {"--idea-file": "-IdeaFile", "--preset": "-Preset", "--duration": "-Duration", "--writer": "-Writer",
            "--title": "-Title", "--product-name": "-ProductName", "--checkpoints": "-Checkpoints",
            "--story-only": "-StoryOnly", "--shorts-mode": "-ShortsMode", "--language": "-Language",
            "--story-writer": "-StoryWriter", "--video-model": "-VideoModel", "--closeup-model": "-CloseupModel",
            "--person-name": "-PersonName", "--person-desc": "-PersonDesc", "--place-name": "-PlaceName",
            "--place-desc": "-PlaceDesc", "--genre": "-Genre", "--tone": "-Tone", "--no-style": "-NoStyle",
            "--item-mode": "-ItemMode", "--after": "-After", "--intro": "-Intro", "--intro-s": "-IntroSeconds", "--hook-s": "-HookSeconds", "--cta-s": "-EndTextSeconds",
            "--outro": "-Outro", "--outro-s": "-OutroSeconds", "--subtitles": "-Subtitles", "--caption": "-Caption",
            "--caption-pos": "-CaptionPos", "--logo": "-Logo", "--logo-pos": "-LogoPos", "--side": "-SidePicture",
            "--side-pos": "-SidePos", "--side-size": "-SideSize", "--hook": "-Hook", "--cta": "-EndText",
            "--progress": "-ProgressBar", "--music": "-Music", "--music-level": "-MusicLevel",
            "--no-loudness": "-NoLoudness", "--cover": "-Cover", "--cover-pic": "-CoverPicture",
            "--cover-text": "-CoverText", "--posting": "-PostingText", "--watermark": "-Watermark",
            "--logo-opacity": "-LogoOpacity", "--channel-icon": "-ChannelIcon", "--channel-name": "-ChannelName",
            "--endcard": "-EndCard", "--endcard-s": "-EndCardSeconds", "--subscribe-text": "-SubscribeText",
            "--subtitle-style": "-SubtitleStyle", "--polish": "-Polish", "--clean-voice": "-CleanVoice",
            "--no-brand-kit": "-NoBrandKit", "--no-plates": "-NoPlates", "--brand-kit": "-UseBrandKit"}
    folders = {"--product-image": "-ProductImage", "--person-image": "-PersonImage", "--place-image": "-PlaceImage"}
    rest = args[1:]
    while i < len(rest):
        x = rest[i]
        if x == "--cast-person":                 # name, then that person's photos (one upload folder)
            j = i + 2
            while j < len(rest) and not rest[j].startswith("--"):
                j += 1
            out.append(f'-Person "{rest[i + 1]}={Path(rest[i + 2]).parent}"')
            i = j
            continue
        if x == "--cast-look":
            out.append(f'-PersonLook "{rest[i + 1]}"')
            i += 2
            continue
        if x in folders:
            j = i + 1
            while j < len(rest) and not rest[j].startswith("--"):
                j += 1
            out.append(f'{folders[x]} "{Path(rest[i + 1]).parent}"')
            i = j
            continue
        if x in flag:
            if x in ("--checkpoints", "--story-only", "--no-style", "--subtitles", "--progress", "--no-loudness",
                     "--posting", "--polish", "--clean-voice", "--no-brand-kit"):
                out.append(flag[x])
                i += 1
            else:
                val = rest[i + 1]
                if x == "--idea-file":
                    val = ".\\stories\\" + Path(val).name
                plain = re.fullmatch(r"[A-Za-z0-9_.:\-]+", val) and not val.startswith("-")
                out.append(f"{flag[x]} {val}" if plain else f'{flag[x]} "{val}"')   # @, $, spaces: quoted
                i += 2
            continue
        out.append(f'-Idea "{x}"')
        i += 1
    return " ".join(out)


def serve(port: int = 8770, open_browser: bool = True) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(config.load))
    url = f"http://127.0.0.1:{port}/"
    log.info("Cinematic Studio on %s (close this window to stop it; films keep rendering)", url)
    if open_browser:
        webbrowser.open(url)
    # frees RAM held by idle engine parts every minute, so a render (or Chrome)
    # is not starved by a picture engine that finished an hour ago
    stop = threading.Event()
    try:
        keeper = memory.Keeper(config.load().api_url)
        threading.Thread(target=keeper.run_forever, args=(stop,), daemon=True, name="memory").start()
    except (OSError, KeyError, ValueError) as e:
        log.warning("memory keeper not started: %s", e)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        srv.server_close()
