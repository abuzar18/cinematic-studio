"""After the render: check every shot's faces, find out WHY a shot lost someone,
and fix it the way that cause needs, with the whole story in view.

Why (Anorexia reel, 4 Dec 2026): the engine's face QA reads only the last 5
frames and passes a shot when ANY face looks like ANY cast picture, so Mehwish
turning into Ayesha still passed; and the only retry it offers is the same prompt
with the next seed, which the user tried by hand without any change.

Here every shot is checked at five moments of its clip and on its opening frame,
person by person, against each person's own picture (their plate, else their
photo, else their casting portrait), using the engine's ArcFace through
face_tool.py. Each failed shot gets a cause:

  frame      the opening frame itself shows the wrong face: a new opening-image
             prompt is written (the face large, toward the camera), so the
             engine makes a new frame with fresh candidates
  duplicate  two faces in one moment look like the same person: the prompt is
             rewritten with who stands where and each one's look
  drift      the frame is right but the clip loses the face: the prompt is
             rewritten with less head turning, a closer framing and slower action
  missing    a person who should be there is never seen: rewritten so they face
             the camera at medium or closer

The rewrite is asked of our writer with the ENGINE'S OWN BRIEF for that shot
(the film's logline and scenes, the story so far, the shot before and after,
the cast sheet, the model's rules, the reply format) plus a FIX NOTE that says
what went wrong, measured. The reply goes back through the engine's prompt
import, which checks it against the render request, and the shot renders
again with a new seed. A shot that still fails after [film] face_retries rounds
is reported with its scores, never looped on.
"""

from __future__ import annotations

import json
import logging
import re
import statistics
from pathlib import Path

from . import avatar
from .engine import Engine, EngineError

log = logging.getLogger("kino.fixer")

FACE_MIN = 0.07           # faces smaller than this share of the frame height are not judged
TIMES = (0.15, 1.2, 2.4, 3.6, 4.7)


# ---------------------------------------------------------------- checking

def assign(faces: list[dict], h: int, people: list[str]) -> tuple[dict[str, float], bool]:
    """Greedy match of the big faces of one moment to people by likeness.
    Returns ({person: likeness of their face}, duplicate) where duplicate means two
    big faces both looked most like the same person (both at least 0.3)."""
    big = [f for f in faces if (f["box"][3] - f["box"][1]) >= FACE_MIN * h and f.get("sims")]
    best_of = [max(people, key=lambda n: f["sims"].get(n, -1)) for f in big] if people else []
    dup = any(best_of.count(n) > 1 and sum(1 for f, b in zip(big, best_of) if b == n and f["sims"].get(n, 0) >= 0.3) > 1
              for n in set(best_of))
    pairs = sorted(((f["sims"].get(n, -1.0), i, n) for i, f in enumerate(big) for n in people), reverse=True)
    used_f, out = set(), {}
    for sim, i, n in pairs:
        if i in used_f or n in out:
            continue
        used_f.add(i)
        out[n] = sim
    return out, dup


def verdict(want: list[str], frame: list[dict], clip: list[dict], passing: float) -> dict:
    """The cause of a shot's trouble from its tracked faces (face_tool track)."""
    per: dict[str, list[float]] = {n: [] for n in want}
    dups = 0
    for s in clip:
        got, dup = assign(s["faces"], s["h"], want)
        dups += dup
        for n, v in got.items():
            per[n].append(v)
    frame_got = {}
    for s in frame:
        frame_got, _ = assign(s["faces"], s["h"], want)
    scores = {n: (round(statistics.median(v), 3) if v else None) for n, v in per.items()}
    seen = {n: len(v) for n, v in per.items()}
    out = {"scores": scores, "frame": {n: round(v, 3) for n, v in frame_got.items()}, "duplicates": dups,
           "seen": seen, "cause": "ok", "who": []}
    low = [n for n, v in scores.items() if v is not None and v < passing]
    unseen = [n for n in want if seen[n] == 0 and len(clip) >= 3]
    if dups >= 2:
        out["cause"], out["who"] = "duplicate", want
    elif frame and any(frame_got.get(n, 0) < passing for n in low):
        out["cause"], out["who"] = "frame", [n for n in low if frame_got.get(n, 0) < passing]
    elif low:
        out["cause"], out["who"] = "drift", low
    elif unseen and len(want) > 1:
        out["cause"], out["who"] = "missing", unseen
    return out


def identity_pictures(eng: Engine, state: dict, engine_root: Path) -> dict[str, str]:
    """Each cast member's truest picture: their own photo, else their plate
    (medium), else the engine's first reference picture (casting portrait).
    The real photo is the truth; a plate is only as good as its own score."""
    out: dict[str, str] = {}
    for cid, photos in (state.get("person_photos") or {}).items():
        if photos and Path(photos[0]).is_file():
            out[cid] = photos[0]
    for cid, photo in (state.get("cast_photos") or {}).items():
        if cid not in out and Path(photo).is_file():
            out[cid] = photo
    for cid, plates in (state.get("plates") or {}).items():
        med = (plates or {}).get("medium") or {}
        if cid not in out and med.get("ok") and Path(str(med.get("file"))).is_file():
            out[cid] = str(med["file"])
    base = engine_root / "bible" / "projects" / state["pid"] / "refs" / "chars"
    if base.is_dir():
        for d in base.iterdir():
            if d.is_dir() and d.name not in out:
                pics = sorted(p for p in d.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
                if pics:
                    out[d.name] = str(pics[0])
    return out


def track(target: Path, people: dict[str, str], times) -> list[dict]:
    args = ["track", str(target), "--person", *[f"{n}={p}" for n, p in people.items()],
            "--at", *[f"{t:.2f}" for t in times]]
    return avatar.face_tool(*args) or []


def check_film(eng: Engine, state: dict, passing: float, engine_root: Path = avatar.ENGINE_ROOT) -> dict:
    """{shot id: verdict} for every rendered shot with judged people."""
    pics = identity_pictures(eng, state, engine_root)
    # faces are judged for people only: a product or an animal has no face ArcFace knows
    from .promptcraft import subject_kinds
    kinds = subject_kinds(eng.bible(state["pid"]).get("characters") or {}, state.get("photo_cast"))
    out = {}
    for r in eng.shots(state["pid"]):
        sid = str(r.get("shot_id"))
        sj = r.get("json") if isinstance(r.get("json"), dict) else {}
        want = [c.get("id") for c in (sj.get("characters") or [])
                if c.get("id") in pics and kinds.get(c.get("id"), "person") == "person"]
        clip = Path(str(r.get("final_path") or r.get("video_path") or ""))
        if not want or not clip.is_file():
            continue
        people = {n: pics[n] for n in want}
        frame_file, _info = avatar.opening_info(state["pid"], r)
        frame = []
        if frame_file is not None and frame_file.with_suffix(".png").is_file():
            frame = track(frame_file.with_suffix(".png"), people, (0,))
        v = verdict(want, frame, track(clip, people, TIMES), passing)
        v["clip"] = str(clip)
        out[sid] = v
    return out


# ---------------------------------------------------------------- fixing

NOTES = {
    "frame": ("The opening image showed the wrong face for {who}. Write a NEW opening image prompt: "
              "{who} large in frame (medium close-up or closer), face toward the camera, eyes visible, "
              "nothing in front of the face, plain light; every person described with their exact look "
              "from the cast sheet. Then write the shot's prompt to start from that image."),
    "duplicate": ("Two faces in this shot looked like the same person ({who}). Say who is on the LEFT "
                  "and who is on the RIGHT, describe each one with their own look from the cast sheet "
                  "every time they are named, never with the same words, and keep them apart. If the "
                  "line belongs to one person, frame only that person."),
    "drift": ("The face of {who} changed during the shot (it starts right, then becomes someone else). "
              "Keep {who} facing the camera with small head movements, no turning away, no hands or props "
              "across the face, a slower and simpler action, a static camera or a slow push in, and keep "
              "the framing at medium close-up or closer. Describe {who} with their exact look."),
    "missing": ("{who} should be in this shot but their face was never seen clearly. Put {who} facing the "
                "camera at medium shot or closer, with the face unobstructed."),
}


def image_prompt_from_brief(brief: str) -> str:
    m = re.search(r'opens on an image already made from this prompt: "(.*?)"\s*(?:\n|$)', brief, re.S)
    return m.group(1).strip() if m else ""


def fix_note(sid: str, v: dict, names: dict[str, str], round_no: int) -> str:
    who = " and ".join(names.get(n, n) for n in v["who"]) or "the people"
    scores = ", ".join(f"{names.get(n, n)} {s}" for n, s in v["scores"].items() if s is not None)
    note = NOTES[v["cause"]].format(who=who)
    stronger = (" This is the second try: make the framing tighter and the action simpler than before."
                if round_no > 1 else "")
    return (f"\n\nFIX THIS SHOT ({sid}). It was rendered and checked: face likeness to each person's own "
            f"picture (0-1, a good match is 0.4 or more): {scores or 'none measured'}. {note}{stronger} "
            "Keep the story, the dialogue (word for word), the place, the shot before and after exactly as "
            "the brief says; change only what makes the faces hold. Reply in the reply format only, with the "
            f"block \"Shot {sid}: ...\"" + (" and \"Opening image (for Shot " + sid + "): ...\"" ) + ".")


def rewrite(eng: Engine, writer, pid: str, sid: str, v: dict, names: dict[str, str], round_no: int,
            folder: Path) -> bool:
    """Ask the writer for a fixed prompt with the engine's full brief; store it.
    True when the engine took the new prompt."""
    brief = eng.prompt_brief(pid, [sid])
    if not brief:
        return False
    old_image = image_prompt_from_brief(brief)
    text = brief + fix_note(sid, v, names, round_no)
    if v["cause"] != "frame" and old_image:
        text += f'\nKeep the opening image prompt as it is: "{old_image}"'
    last = ""
    for attempt in (1, 2):
        ask = text if attempt == 1 else text + f"\n\nThe engine refused your last reply: {last}. Fix that."
        try:
            reply = writer.write(ask, folder)
        except Exception as e:  # noqa: BLE001 - the shot then renders again with a new seed only
            log.warning("%s: writer failed (%s)", sid, str(e)[:200])
            return False
        if "opening image" not in reply.lower() and old_image:
            reply += f"\nOpening image (for Shot {sid}): {old_image}"
        (folder / f"fix_{sid}_r{round_no}_{attempt}.txt").write_text(ask + "\n\n=== REPLY ===\n" + reply,
                                                                     encoding="utf-8")
        try:
            res = eng.import_prompts(pid, reply)
        except EngineError as e:
            res = {"ok": False, "error": str(e)}
        if res.get("ok") and sid in (res.get("saved") or []):
            return True
        last = str((res.get("refused") or {}).get(sid) or res.get("error") or res)[:400]
        log.info("%s: new prompt refused (%s)", sid, last)
    return False


# Causes a new prompt can fix. "drift" (the opening frame is right, the clip then
# loses the face) is left alone: on Behind the Silence (5 Dec 2026) two rounds of
# rewritten prompts for drift shots gave no gain (round 1 -> round 2 medians moved
# both ways by about the seed noise), and each re-render also re-made the good
# shots of the same take. Drift comes from the video model holding identity only
# on frame 0, which words cannot change.
FIXABLE = ("frame", "duplicate", "missing")
SYSTEMIC_SHARE = 0.5      # more failing shots than this, mostly drift: report, don't re-render


def plan_round(report: dict) -> tuple[dict, str]:
    """(shots worth re-rendering, reason when the round is skipped)."""
    bad = {sid: v for sid, v in report.items() if v["cause"] != "ok"}
    if not report or not bad:
        return {}, ""
    drift = sum(1 for v in bad.values() if v["cause"] == "drift")
    if len(bad) / len(report) > SYSTEMIC_SHARE and drift >= len(bad) / 2:
        return {}, (f"{len(bad)} of {len(report)} shots lose a face during the clip (drift {drift}): the video "
                    "model, not the prompts, is losing the faces; re-rendering would only re-roll the seeds")
    return {sid: v for sid, v in bad.items() if v["cause"] in FIXABLE}, ""


def fix_round(eng: Engine, state: dict, writer, folder: Path, passing: float, round_no: int) -> list[str]:
    """Check the film, rewrite and queue the shots a new prompt can fix.
    Returns the shots queued."""
    folder.mkdir(parents=True, exist_ok=True)
    report = check_film(eng, state, passing)
    (folder / f"face_check_r{round_no}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    names = {cid: name for cid, name in (state.get("photo_cast") or {}).items()}
    for sid, v in report.items():
        log.info("faces %s: %s %s", sid, v["cause"], v["scores"])
    bad, skipped = plan_round(report)
    if skipped:
        log.warning("no face fixes this round: %s", skipped)
        state["face_systemic"] = skipped
    left = [sid for sid, v in report.items() if v["cause"] == "drift"]
    if left and not skipped:
        log.info("drift shots kept as they are (a new prompt does not fix drift): %s", ", ".join(left))
    queued = []
    for sid, v in bad.items():
        took = rewrite(eng, writer, state["pid"], sid, v, names, round_no, folder) if writer else False
        try:
            eng.rerender_shot(state["pid"], sid)
            queued.append(sid)
            log.info("%s: %s (%s) -> %s, rendering again", sid, v["cause"], ", ".join(v["who"]),
                     "new prompt" if took else "same prompt, new seed")
        except EngineError as e:
            log.warning("%s not queued again: %s", sid, e)
    return queued
