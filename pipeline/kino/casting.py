"""Casting: one portrait per character and one picture per location, made before
any shot renders and attached as the engine's reference pictures.

Without them the video model invents every face from text, shot by shot, so a
boy can come back as a girl after a cut (seen on 28 Nov 2026: all 9 rendered
shots logged "character ... has no usable reference image"). With them, every
shot the character is in gets the same picture to copy.

Stills come from the engine's Image Studio, by default Z-Image Turbo (Apache-2.0,
fine for monetized videos; Qwen-Image 2.1 is non-commercial). Anything the cast
already has (product photos, pictures you uploaded) is kept, never replaced.
Copies land in <run folder>/cast so you can see who was cast.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from . import layout
from .engine import Engine, EngineError

log = logging.getLogger("kino.casting")

PORTRAIT = (
    "Photorealistic cinematic portrait photograph of {name}: {body}. Wearing {outfit}. "
    "Front view, head and upper body, looking at the camera, natural relaxed expression, "
    "soft even daylight, plain light grey studio background, sharp focus, natural skin texture, "
    "35mm film still, no text."
)
PLACE = (
    "Photorealistic cinematic establishing shot of {descriptor}. {lighting} "
    "Wide angle, eye level, no people, natural colours, sharp detail, 35mm film still, no text."
)


def _wait_for_image(eng: Engine, before: set[str], timeout_s: int, prompt: str = "") -> str:
    """Wait for the Image Studio job to finish and return the new file's name.
    Only a picture made from this prompt counts: a picture you make in the Studio's
    Make a picture tab at the same time must not become someone's face."""
    t0 = time.monotonic()
    key = prompt[:60]
    time.sleep(3)
    while time.monotonic() - t0 < timeout_s:
        st = eng.image_status()
        if not st.get("running"):
            new = [str(i.get("file")) for i in eng.image_list()          # newest first
                   if str(i.get("file")) not in before and key in str(i.get("prompt") or "")]
            if new:
                return new[0]
            if st.get("failed") or st.get("message"):
                raise EngineError(f"still failed: {st.get('message') or st}")
        time.sleep(5)
    raise EngineError(f"still not ready after {timeout_s}s")


def make_still(eng: Engine, prompt: str, model: str, size: tuple[int, int], out: Path,
               timeout_s: int = 900) -> Path:
    """Render one still in the Image Studio and save it to `out`."""
    before = set(eng.image_files())
    res = eng.image_generate(prompt, model, size[0], size[1])
    if res.get("ok") is False:
        raise EngineError(f"still refused: {res.get('error')}")
    name = _wait_for_image(eng, before, timeout_s, prompt)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(eng.image_bytes(name))
    return out


ANIMAL_WORDS = ("cat", "kitten", "dog", "puppy", "goat", "parrot", "bird", "cow", "horse",
                "sheep", "hen", "chicken", "camel", "donkey", "monkey", "fish", "rabbit")


ORIGIN_WORDS = ("pakistani", "indian", "desi", "south asian", "bangladeshi", "afghan", "punjabi", "sindhi",
                "pashtun", "british", "english", "american", "european", "arab", "african", "black", "white",
                "asian", "chinese", "japanese", "korean", "turkish", "iranian", "latino", "hispanic")


def person_body(body: str, people: str) -> str:
    """Prefix the people's origin ("Pakistani") to a human's description, unless the
    script already says where they're from or the character is an animal. Zoya came
    out European on 29 Nov 2026 because her script never said."""
    b = body.strip()
    low = f" {b.lower()} "
    if not people or any(f" {w}" in low for w in ANIMAL_WORDS) or any(f" {w} " in low or f" {w}," in low
                                                                       for w in ORIGIN_WORDS):
        return b
    return f"{people} {b}"


def ensure_cast_refs(eng: Engine, pid: str, workdir: Path, model: str = "zimage", people: str = "") -> dict:
    """Give every character and location of the project a reference picture.
    Returns {"made": [...], "kept": [...], "failed": [...]}; a failure is logged
    and skipped, never fatal: the film still renders, only less consistently."""
    bible = (eng.project(pid).get("story") or {}).get("bible") or {}

    def rows(key: str) -> list[dict]:
        # the story bible holds lists; the cast bible holds {id: record}; take either
        v = bible.get(key) or []
        return [r for r in (v.values() if isinstance(v, dict) else v) if isinstance(r, dict)]
    out_dir = layout.cast(workdir)
    report: dict[str, list[str]] = {"made": [], "kept": [], "failed": []}

    for ch in rows("characters"):
        cid, name = str(ch.get("id") or ""), str(ch.get("name") or ch.get("id") or "")
        if not cid:
            continue
        try:
            has = eng.character_refs(pid, cid)
        except EngineError as e:
            log.warning("cast: could not check %s (%s); making a portrait", name, e)
            has = []
        if has:
            report["kept"].append(cid)
            continue
        prompt = PORTRAIT.format(name=name, body=person_body(str(ch.get("body") or name), people),
                                 outfit=ch.get("outfit") or "everyday clothes")
        try:
            t0 = time.monotonic()
            img = make_still(eng, prompt, model, (832, 1216), out_dir / f"{cid}.png")
            eng.upload_character_refs(pid, cid, [img])
            report["made"].append(cid)
            log.info("cast: portrait of %s in %.0fs", name, time.monotonic() - t0)
        except (EngineError, OSError) as e:
            report["failed"].append(cid)
            log.warning("cast: no portrait for %s: %s", name, e)

    for loc in rows("locations"):
        lid = str(loc.get("id") or "")
        if not lid:
            continue
        try:
            has = eng.location_refs(pid, lid)
        except EngineError as e:
            log.warning("cast: could not check location %s (%s); making a picture", lid, e)
            has = []
        if has:
            report["kept"].append(lid)
            continue
        prompt = PLACE.format(descriptor=loc.get("descriptor") or lid.replace("_", " "),
                              lighting=(str(loc.get("lighting") or "") + ".").lstrip("."))
        try:
            img = make_still(eng, prompt, model, (1344, 768), out_dir / f"loc_{lid}.png")
            eng.upload_location_refs(pid, lid, [img])
            report["made"].append(lid)
            log.info("cast: location %s done", lid)
        except (EngineError, OSError) as e:
            report["failed"].append(lid)
            log.warning("cast: no picture for location %s: %s", lid, e)
    return report
