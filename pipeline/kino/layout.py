"""Where everything of one film lives, so every step puts its files in the same place.

projects\\<film>\\
    state.json, run.log.jsonl      what the driver knows (stays at the top)
    story\\     the idea, the prompt the writer got and every reply it gave
    raw\\
        cast\\  a picture of each person (<id>.png) and place (loc_<id>.png)
        audio\\ the film's own sound (original.m4a), the same without voices
                (background.wav) and the voices alone (vocals.wav)
    clips\\     every shot clip as rendered (hard links to the engine's files: no extra space)
        extras\\ start/end pictures and the logo for the posting copies
    final\\     what you post: the film, the fast cut, vertical copies, every language
                with its subtitles, the all-languages file, and each one's
                <name>_post.mp4 with the extras (banners, subtitles, caption, logo)
    work\\      working files a rerun reuses (translations, spoken lines, mixes).
                Deleting it only costs time.

Films made before 3 Dec 2026 had everything at the top; organize() moves them
into this layout once and fixes the paths in state.json.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

log = logging.getLogger("kino.layout")

STORY, RAW, CLIPS, FINAL, WORK = "story", "raw", "clips", "final", "work"
DONE_MARK = "layout"           # state.json key once a folder is organized
VERSION = 1


def story(w: Path) -> Path:
    return _dir(w / STORY)


def cast(w: Path) -> Path:
    return _dir(w / RAW / "cast")


def audio(w: Path) -> Path:
    return _dir(w / RAW / "audio")


def extras(w: Path) -> Path:
    """Start/end pictures and the logo a film's posting copies use."""
    return _dir(w / RAW / "extras")


def clips(w: Path) -> Path:
    return _dir(w / CLIPS)


def final(w: Path) -> Path:
    return _dir(w / FINAL)


def work(w: Path, *parts: str) -> Path:
    return _dir(w.joinpath(WORK, *parts))


def _dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


def link_or_copy(src: Path, dst: Path) -> Path:
    """A hard link when both are on one drive (no extra space), else a copy."""
    if dst.exists():
        try:
            if os.path.samefile(src, dst):          # already this very file (a hard link)
                return dst
        except OSError:
            pass
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)
    return dst


def keep_clips(w: Path, rows: list[dict]) -> int:
    """Every rendered shot of the film into clips\\, named in story order."""
    n = 0
    for r in sorted(rows, key=lambda r: str(r.get("shot_id"))):
        src = Path(str(r.get("final_path") or r.get("video_path") or ""))
        if r.get("status") in ("passed", "review") and src.is_file():
            link_or_copy(src, clips(w) / f"{r.get('shot_id')}{src.suffix or '.mp4'}")
            n += 1
    return n


# ---- old folders into the layout ------------------------------------------------------
STORY_FILES = ("story_prompt.txt", "story_reply.txt", "codex_reply.txt")
AUDIO_FILES = ("original.m4a", "background.wav", "vocals.wav")
FINAL_SUFFIXES = (".mp4", ".srt")


def plan_moves(w: Path) -> list[tuple[Path, Path]]:
    """(from, to) for every file of an old-style film folder."""
    moves: list[tuple[Path, Path]] = []
    for f in w.iterdir() if w.is_dir() else []:
        if f.is_file():
            if f.name in STORY_FILES or (f.name.startswith("story_reply_") and f.suffix == ".txt"):
                moves.append((f, w / STORY / f.name))
            elif f.suffix.lower() in FINAL_SUFFIXES:
                moves.append((f, w / FINAL / f.name))
    if (w / "cast").is_dir():
        moves += [(f, w / RAW / "cast" / f.name) for f in (w / "cast").iterdir() if f.is_file()]
    old_dub = w / "dub"
    if old_dub.is_dir():
        for f in old_dub.iterdir():
            if f.is_file() and f.name in AUDIO_FILES:
                moves.append((f, w / RAW / "audio" / f.name))
            elif f.is_file():
                moves.append((f, w / WORK / "dub" / f.name))
            elif f.is_dir():
                moves += [(x, w / WORK / "dub" / f.name / x.relative_to(f)) for x in f.rglob("*") if x.is_file()]
    return moves


def _fix_paths(v: object, old_to_new: dict[str, str]) -> object:
    if isinstance(v, str):
        return old_to_new.get(os.path.normcase(v), v)
    if isinstance(v, list):
        return [_fix_paths(x, old_to_new) for x in v]
    if isinstance(v, dict):
        return {k: _fix_paths(x, old_to_new) for k, x in v.items()}
    return v


def organize(w: Path, state: dict | None = None, dry_run: bool = False) -> list[tuple[Path, Path]]:
    """Move an old film folder into the layout (once) and point state.json at the new
    places. Never overwrites: a file already at its new place stays where it was."""
    sf = w / "state.json"
    if state is None:
        if not sf.is_file():
            return []                       # not a film folder: leave it alone
        try:
            state = json.loads(sf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
    if state.get(DONE_MARK) == VERSION:
        return []
    moves = [(a, b) for a, b in plan_moves(w) if not b.exists()]
    if dry_run:
        return moves
    old_to_new, stuck = {}, []
    for a, b in moves:
        try:
            b.parent.mkdir(parents=True, exist_ok=True)
            a.replace(b)
        except OSError as e:                # open in a player, or a dub still writing it
            stuck.append(a.name)
            log.warning("could not move %s yet (%s); trying again next time", a.name, e)
            continue
        old_to_new[os.path.normcase(str(a))] = str(b)
    for d in (w / "cast", w / "dub"):
        _remove_empty(d)
    state.update(_fix_paths(state, old_to_new))
    if not stuck:
        state[DONE_MARK] = VERSION
    tmp = sf.with_name(f"state.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(sf)
    if old_to_new:
        log.info("organized %s: %d files into story/raw/final/work", w.name, len(old_to_new))
    return [(a, b) for a, b in moves if os.path.normcase(str(a)) in old_to_new]


def _remove_empty(d: Path) -> None:
    if not d.is_dir():
        return
    for sub in sorted((x for x in d.rglob("*") if x.is_dir()), key=lambda p: len(p.parts), reverse=True):
        try:
            sub.rmdir()
        except OSError:
            pass
    try:
        d.rmdir()
    except OSError:
        pass
