"""Identity plates: clean pictures of a real person, made from their photos.

Why (Anorexia reel, 4 Dec 2026): the engine gives each person ONE picture per
shot and copies everything in it. Our photo crops were small, side-on and had the
name embroidered on the coat, so shots drifted to other faces and printed
garbled text ("FIZZ3"). The engine already supports three framing plates per
person (`plate:close|medium|full`, ltx_refs._plate_for_shot): a close-up shot
gets the close plate, a wide shot the full one. We never gave it any.

Here Qwen-Image redraws the person from their photos, same face, in the film's
outfit, in a pose the writer picks from the script, on a plain background with
no text. Every candidate is scored against the real photos with the engine's own
ArcFace check (face_tool.py in the engine's Python); the best one above
`[film] plate_min` becomes the plate. A plate that never gets there is left out,
and the engine falls back to the nearest plate or the photo itself.

The opening frames (opening_frames._refs) then start from the plate that fits the
shot, and the engine's writer poses the person per shot, so the face stays while
the pose, direction and seating change.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path

from .engine import Engine, EngineError
from .looks import positive_look

log = logging.getLogger("kino.avatar")

ENGINE_ROOT = Path(os.environ.get("KINO_ENGINE_ROOT", r"E:\Kinoloom"))
FACE_TOOL = Path(__file__).with_name("face_tool.py")

# framing words and Qwen size per plate (portrait sizes Qwen-Image 2.1 handles well)
PLATES = {
    "medium": ("a waist-up medium shot", (896, 1152)),
    "close": ("a head-and-shoulders close-up portrait", (1024, 1024)),
    "full": ("a full-length shot from head to feet", (768, 1344)),
}
NEUTRAL = {
    "close": "looking straight at the camera with a relaxed, natural expression",
    "medium": "standing with the body turned slightly, face toward the camera",
    "full": "standing naturally, face toward the camera",
}
TRIES = 2          # rounds of candidates per plate
PER_TRY = 2        # candidates per round


def engine_python() -> Path:
    env = os.environ.get("KINO_ENGINE_PY")
    return Path(env) if env else ENGINE_ROOT / "tool" / ".venv" / "Scripts" / "python.exe"


def face_tool(*args: str, timeout_s: int = 600):
    """Run face_tool.py in the engine's Python; returns its JSON (the last line:
    InsightFace prints its own lines first). None when it cannot run."""
    py = engine_python()
    if not py.is_file():
        log.warning("engine Python not found at %s: faces are not checked", py)
        return None
    try:
        proc = subprocess.run([str(py), "-I", str(FACE_TOOL), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout_s,
                              env={**os.environ, "KINO_ENGINE_ROOT": str(ENGINE_ROOT)})
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("face check did not run: %s", e)
        return None
    lines = [x for x in proc.stdout.splitlines() if x.strip()]
    if proc.returncode != 0 or not lines:
        log.warning("face check failed: %s", (proc.stderr or proc.stdout)[-300:])
        return None
    try:
        return json.loads(lines[-1])
    except ValueError:
        log.warning("face check gave no JSON: %s", lines[-1][:200])
        return None


def likeness(photos: list[Path], images: list[Path]) -> dict[str, float | None]:
    """Mean ArcFace likeness of each image to the person's photos."""
    args = []
    for p in photos:
        args += ["--ref", str(p)]
    res = face_tool("score", *args, *[str(i) for i in images]) or {}
    return {str(i): res.get(str(i)) for i in images}


_TEXT_WORDS = re.compile(r"\b(embroider\w*|name tag|badge|logo|printed name|lettering)\b[^,.;]*", re.I)


def clean_look(look: str) -> str:
    """The look without words that make the picture model draw text on clothes."""
    return re.sub(r"\s{2,}", " ", _TEXT_WORDS.sub("", look or "")).strip(" ,.;")


# "holding a clipboard" in a person's description became part of their fixed look,
# so the engine put the clipboard in her hands in every shot (Anorexia reel, 4 Dec
# 2026). What someone holds belongs to a shot's action, not to who they are.
_PROP_CLAUSE = re.compile(r",?\s*\b(?:holding|carrying|clutching|gripping|with an? \w+ in (?:her|his|their) hands?)\b[^,.;]*", re.I)


def fixed_look(look: str) -> str:
    """The look a person keeps in every shot: only what is there (kino.looks), no text
    on clothes, no prop in hand."""
    return clean_look(_PROP_CLAUSE.sub("", positive_look(look or "")))


def plate_prompt(name: str, look: str, kind: str, pose: str, photos: int = 1) -> str:
    framing = PLATES[kind][0]
    pics = "Picture 1 shows" if photos <= 1 else f"Pictures 1 to {photos} show"
    look = fixed_look(look)
    return (f"{pics} {name}. Make {framing} of exactly this person: the same face, eyes, eyebrows, nose, "
            f"lips, jawline, skin tone, hairline and age; do not beautify or change the face. "
            f"{name} is {pose or NEUTRAL[kind]}. " + (f"Look: {look}. " if look else "") +
            "Soft even daylight, plain light grey background, sharp focus on the face, natural skin "
            "texture, photorealistic photograph. No text, no letters, no name tag, no embroidery, "
            "no logos, no watermark.")


POSE_ASK = """You plan reference pictures of real people for a short film. Read the script.
For each person below write one short pose for each framing (close, medium, full) that fits how
they mostly appear in the script: sitting at a desk, standing, turned toward someone, and so on.
Rules: the face stays clearly visible and turned at most three-quarters from the camera; nothing
in front of the face; no text; no other people; one sentence of at most 20 words per pose.
Reply with JSON only, no other words:
{{"<name>": {{"close": "...", "medium": "...", "full": "..."}}}}

People: {people}

Script:
{script}
"""


def parse_poses(reply: str, names: list[str]) -> dict[str, dict[str, str]]:
    """The writer's poses, cleaned; anything missing or odd gets the neutral pose."""
    out = {n: dict(NEUTRAL) for n in names}
    m = re.search(r"\{.*\}", reply or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    low = {str(k).strip().lower(): v for k, v in data.items()} if isinstance(data, dict) else {}
    for n in names:
        got = low.get(n.lower())
        if not isinstance(got, dict):
            continue
        for kind in PLATES:
            v = str(got.get(kind) or "").strip().rstrip(".")
            if 3 <= len(v) <= 220 and not re.search(r"\b(text|logo|caption)\b", v, re.I):
                out[n][kind] = v
    return out


def plan_poses(writer, script: str, names: list[str], folder: Path) -> dict[str, dict[str, str]]:
    """Ask the writer for poses that fit the script; neutral poses when it fails."""
    if writer is None or not script.strip():
        return {n: dict(NEUTRAL) for n in names}
    try:
        reply = writer.write(POSE_ASK.format(people=", ".join(names), script=script[:6000]), folder)
    except Exception as e:  # noqa: BLE001 - a plate in a neutral pose is still a good plate
        log.warning("pose plan failed (%s): neutral poses", str(e)[:200])
        reply = ""
    return parse_poses(reply, names)


def _new_images(eng: Engine, before: set[str], key: str, want: int, timeout_s: int) -> list[str]:
    """Wait for the Image Studio job and return the new pictures made from this prompt."""
    t0 = time.monotonic()
    time.sleep(3)
    while time.monotonic() - t0 < timeout_s:
        st = eng.image_status()
        if not st.get("running"):
            new = [str(i.get("file")) for i in eng.image_list()
                   if str(i.get("file")) not in before and key in str(i.get("prompt") or "")]
            if new:
                return new[:want]
            if st.get("failed") or st.get("message"):
                raise EngineError(f"plate failed: {st.get('message') or st}")
        time.sleep(5)
    raise EngineError(f"plate not ready after {timeout_s}s")


def make_plate(eng: Engine, name: str, look: str, kind: str, pose: str, photos: list[Path],
               out: Path, minimum: float, model: str = "qwen21_fast", timeout_s: int = 1200) -> dict:
    """Make candidates of one plate and keep the most alike. Returns
    {"file", "likeness", "ok"}; ok is False when no candidate reached `minimum`."""
    refs = eng.image_refs_upload(photos[:3])
    prompt = plate_prompt(name, look, kind, pose, len(refs))
    w, h = PLATES[kind][1]
    out.parent.mkdir(parents=True, exist_ok=True)
    best: dict = {"file": None, "likeness": None, "ok": False}
    for round_ in range(TRIES):
        before = set(eng.image_files())
        res = eng.image_generate(prompt, model, w, h, count=PER_TRY, refs=refs)
        if res.get("ok") is False:
            raise EngineError(f"plate refused: {res.get('error')}")
        files = _new_images(eng, before, prompt[:60], PER_TRY, timeout_s)
        cands = []
        for i, f in enumerate(files):
            p = out.with_name(f"{out.stem}_r{round_}c{i}.png")
            p.write_bytes(eng.image_bytes(f))
            cands.append(p)
        scores = likeness(photos, cands)
        for p in cands:
            s = scores.get(str(p))
            log.info("plate %s/%s candidate %s: likeness %s", name, kind, p.name, s)
            if s is not None and (best["likeness"] is None or s > best["likeness"]):
                best = {"file": p, "likeness": s, "ok": s >= minimum}
        if best["ok"]:
            break
    for p in out.parent.glob(f"{out.stem}_r*c*.png"):
        if best["file"] is not None and p == best["file"]:
            continue
        p.unlink(missing_ok=True)
    if best["file"] is not None:
        Path(best["file"]).replace(out)
        best["file"] = out
    return best


def register(eng: Engine, pid: str, cid: str, plates: dict[str, Path]) -> list[dict]:
    """Upload the plates and make them the person's references: medium leads
    (role primary), close and full follow, each tagged for the engine's framing
    match. Earlier plate entries are replaced; other entries stay after them."""
    entries = []
    for kind in PLATES:
        p = plates.get(kind)
        if not p:
            continue
        names = eng.upload_character_refs(pid, cid, [p])
        if names:
            entries.append({"type": "face", "file": names[0], "role": "primary" if not entries else "secondary",
                            "tag": f"plate:{kind}", "name": f"kino plate {kind}"})
    if not entries:
        return []
    try:
        old = [r for r in (eng.character(pid, cid).get("reference_images") or [])
               if isinstance(r, dict) and not str(r.get("tag") or "").startswith("plate:")]
    except EngineError:
        old = []
    for r in old:
        r = dict(r, role="secondary")
        entries.append(r)
    eng.update_character(pid, cid, reference_images=entries)
    return entries


def ensure_plates(eng: Engine, pid: str, workdir: Path, people: dict[str, dict], writer=None,
                  script: str = "", minimum: float = 0.45, model: str = "qwen21_fast",
                  done: dict | None = None) -> dict:
    """Plates for every photo person. `people` = {cid: {"name", "look", "photos": [paths]}}.
    `done` is what an earlier run made (state["plates"]); those are kept.
    Returns {cid: {kind: {"file", "likeness", "ok"}}}."""
    done = dict(done or {})
    todo = {cid: p for cid, p in people.items() if not done.get(cid) and p.get("photos")}
    if not todo:
        return done
    if not engine_python().is_file():
        log.warning("plates skipped: the engine's Python is not there to check faces")
        return done
    poses = plan_poses(writer, script, [p["name"] for p in todo.values()], workdir)
    for cid, p in todo.items():
        photos = [Path(x) for x in p["photos"] if Path(x).is_file()]
        if not photos:
            continue
        made, keep = {}, {}
        for kind in PLATES:
            out = workdir / "raw" / "cast" / cid / f"plate_{kind}.png"
            try:
                res = make_plate(eng, p["name"], p.get("look", ""), kind,
                                 poses.get(p["name"], NEUTRAL)[kind], photos, out, minimum, model)
            except EngineError as e:
                log.warning("plate %s/%s not made: %s", p["name"], kind, e)
                continue
            made[kind] = {"file": str(res["file"]) if res["file"] else "", "likeness": res["likeness"],
                          "ok": res["ok"]}
            if res["ok"]:
                keep[kind] = Path(res["file"])
            else:
                log.warning("plate %s/%s best likeness %s is under %s: not used", p["name"], kind,
                            res["likeness"], minimum)
        if keep:
            register(eng, pid, cid, keep)
            log.info("plates for %s: %s", p["name"], ", ".join(f"{k} {made[k]['likeness']:.2f}" for k in keep))
        done[cid] = made
    return done


# ---------------------------------------------------------------- after the render

def opening_info(pid: str, row: dict) -> tuple[Path | None, dict]:
    """The shot's opening frame record (likeness, weak), when it has one. The
    frames are kept as shots/opening/<pid>/<shot>_<key>.png (the shot record's
    `opening_frame` is the name it was uploaded under); the newest one counts."""
    sid = str(row.get("shot_id") or "")
    folder = ENGINE_ROOT / "shots" / "opening" / pid
    pngs = sorted(folder.glob(f"{sid}_*.png"), key=lambda q: q.stat().st_mtime) if sid and folder.is_dir() else []
    if not pngs:
        return None, {}
    p = pngs[-1].with_suffix(".json")
    try:
        return p, json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return p, {}
