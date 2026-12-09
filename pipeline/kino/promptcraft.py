"""Make the writers' prompts right BEFORE anything renders, for any writer.

Why (4 Dec 2026, Anorexia reel review): shots came out as talking portraits:
"Ayesha gives a confident slight nod", a listener nobody saw, a clipboard in a
hand in every shot, feelings named instead of acted, camera shake from the
look line. Flagging after the render (kino.fixer) costs a re-render per shot;
most of it can be caught in the text.

Three things here, each plain code so it works the same for a strong writer
(Claude) and the weakest one (Ollama qwen3:8b):

1. trim_architect: the engine's story prompt is written for fantasy action
   (weapons, loadouts, power levels 1-10, a finale at level 10, scenes of 25-40
   shots, 2 lines of 25 words per shot). A cast without powers or weapons gets
   those parts removed, and the rules that fight ours are brought in line, so a
   small model is not pulled two ways.
2. Story check: the story's shot list is read in code against rules that hold
   for every film (act the line, say where people look, show the listener,
   hands out of close-ups, no text in the picture...). Only the failing shots
   go back to the writer, each with its named problem, and the fixed entries
   are patched in. A weak model cannot review 40 rules at once, but it fixes
   one named problem reliably (the practice in published video-prompt skills:
   measure, don't let the writer grade itself).
3. Shot prompts: before the render, every take's video prompts and opening
   image are written through the engine's own brief, checked the same way,
   repaired, given a fixed head-count and no-text line, and imported. The
   engine always keeps imported prompts (movie_prompts.HAND), so the render
   uses exactly these.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from .engine import Engine, EngineError

log = logging.getLogger("kino.promptcraft")

SIZES = ("extreme_close_up", "close_up", "medium_close_up", "medium", "medium_wide", "wide", "extreme_wide")
CAMERAS = ("static", "slow_push_in", "dolly", "pan", "crane", "handheld", "orbit", "pull_back", "tracking")
CLOSE = ("extreme_close_up", "close_up")


# ------------------------------------------------------------ 1. story prompt

def _cut_section(text: str, start: str, end: str) -> str:
    """Remove from the heading `start` up to (not including) the heading `end`."""
    i = text.find(start)
    j = text.find(end, i + 1) if i >= 0 else -1
    return text[:i] + text[j:] if 0 <= i < j else text


def trim_architect(text: str, has_powers: bool) -> str:
    """The engine's story prompt without what only a fantasy-action film needs,
    and with its rules made to agree with ours (one short line per shot)."""
    out = text
    if not has_powers:
        out = _cut_section(out, "### Weapons (per character)", "### Places (named variants of a location)")
        out = _cut_section(out, "### Powers + levels", "### Reference budget")
        out = "\n".join(line for line in out.split("\n") if not re.match(
            r"\s*- (powers|weapon/loadout|level):", line))
        out = out.replace("- Level must **escalate across the film** and peak in the finale.", "")
    swaps = (
        ("scenes are 25–40 shots (≈2–3 minutes)", "scenes are as long as the story needs"),
        ("(25-40 shots per scene)", ""),
        ("≤ 2 lines per shot, ≤ 25 words each", "at most 1 line per shot, 10 words or fewer"),
        ("Dialogue <= 2 lines per shot, <= 25 words", "Dialogue: at most 1 line per shot, 10 words or fewer"),
        ("\"<25 words>\"", "\"<10 words or fewer>\""),
    )
    for old, new in swaps:
        out = out.replace(old, new)
    if out != text:
        log.info("story prompt trimmed: %d -> %d characters", len(text), len(out))
    return out


# How bodies show feelings, to copy rather than invent (a small model writes
# "looks worried" when it has nothing better to reach for).
BODY_LANGUAGE = {
    "worried": "brows pull together, lips press, fingers twist together, a glance down then up",
    "surprised": "eyebrows shoot up, mouth falls slightly open, leans back a little, a quick breath in",
    "curious": "head tilts, leans forward, eyes narrow slightly, one eyebrow lifts",
    "thoughtful": "eyes drift to the side, a slow nod, lips purse, fingers rest on the chin",
    "serious": "sits up straight, steady eyes, jaw set, a slow deliberate nod",
    "calm": "slow breath out, shoulders drop, soft eyes, hands resting open",
    "happy": "a wide smile reaching the eyes, shoulders lift, leans in",
    "laughing": "head tips back, shoulders shake, a hand to the chest",
    "sad": "eyes lower, shoulders sink, a slow swallow, lips tremble",
    "angry": "jaw clenches, nostrils flare, leans forward, a sharp finger point",
    "annoyed": "eye roll, arms cross, a short breath out through the nose",
    "nervous": "rubs the back of the neck, eyes dart, a tight smile, shifts weight",
    "confident": "chin up, open shoulders, one firm nod, an open-palm gesture",
    "tender": "softens the face, a small smile, a gentle hand on the other's arm",
    "embarrassed": "looks away, covers the mouth, a sheepish half smile",
    "playful": "raised eyebrows, a sideways grin, a light nudge with the elbow",
    "scared": "freezes, eyes wide, steps back, hands come up to the chest",
    "relieved": "a long breath out, shoulders drop, eyes close for a moment, a small laugh",
}
LISTENER_REACTIONS = ("nods slowly", "eyebrows lift", "a small smile", "leans in", "eyes widen",
                      "frowns slightly", "lets out a breath", "glances at the other person")


def craft_block() -> str:
    """Body-language cues and one worked example, added to the story request."""
    cues = "; ".join(f"{k}: {v}" for k, v in BODY_LANGUAGE.items())
    return (
        "\n\nBODY LANGUAGE TO COPY (use these instead of naming a feeling): " + cues
        + ". Listener reactions: " + ", ".join(LISTENER_REACTIONS) + "."
        + "\nEXAMPLE. Weak: [\"close_up\",\"static\",\"ayesha\",\"surprised\",\"Ayesha looks surprised and speaks\","
        "null,\"standard\"]. Strong: [\"medium_close_up\",\"static\",\"ayesha\",\"surprised\",\"Ayesha's eyebrows "
        "shoot up; she puts the clipboard down and turns her open hand toward Mehwish, off-screen left\",null,"
        "\"standard\",{\"end\":\"Ayesha's open hand held toward Mehwish\"}]."
        + "\nBEFORE YOU ANSWER, CHECK EVERY SHOT: (1) the action has a body movement, not only 'speaks' or a "
        "feeling; (2) a solo shot says where the person looks; (3) a hand gesture is in a medium close-up or "
        "wider; (4) one face per shot where the moment allows: a line to the camera is a solo shot, two people only when the moment needs both; (5) a "
        "listener in `with` has a reaction; (6) no text, signs or screens; (7) not the same shot size and camera "
        "as the shot before. Fix any shot that fails, then reply."
    )


# ------------------------------------------------------------ lookalikes

_STOP = {"a", "an", "the", "and", "with", "over", "of", "in", "on", "wearing", "woman", "man", "girl", "boy",
         "as", "her", "his", "their", "reference", "photos", "exactly", "same", "face", "hair", "skin", "build"}


# words that say who someone is, not what the camera sees
_INNER = {"calm", "empathetic", "warm", "thoughtful", "kind", "caring", "friendly", "funny", "shy", "smart",
          "clever", "confident", "serious", "cheerful", "naughty", "brave", "quiet", "loud", "gentle", "strict",
          "loving", "curious", "clinical", "psychologist", "doctor", "teacher", "student", "pakistani", "indian"}


def _words(look: str, name: str = "") -> set[str]:
    from .avatar import fixed_look
    # only what is there: "no glasses" in a prompt makes the model draw glasses (kino.looks)
    text = fixed_look(look).lower()
    drop = _STOP | _INNER | set(re.findall(r"[a-z]+", name.lower()))
    return {w for w in re.findall(r"[a-z_]+", text) if w not in drop and len(w) > 2}


def lookalikes(people: dict[str, tuple[str, str]], limit: float = 0.5) -> list[tuple[str, str, list[str], list[str]]]:
    """Pairs of cast members the video model may blend: their looks share most
    words (Anorexia reel: two 25-year-old Pakistani women, the same white coat
    over the same navy top, long dark hair; Mehwish became Ayesha in every LTX
    clip). people = {id: (name, look)}. Returns (name a, name b, only a, only b)."""
    out = []
    ids = list(people)
    for k, a in enumerate(ids):
        for b in ids[k + 1:]:
            wa, wb = _words(people[a][1], people[a][0]), _words(people[b][1], people[b][0])
            if not wa or not wb:
                continue
            if len(wa & wb) / len(wa | wb) >= limit:
                out.append((people[a][0], people[b][0], sorted(wa - wb), sorted(wb - wa)))
    return out


def lookalike_rule(pairs) -> str:
    """A rule that makes the writer keep look-alike people apart in every shot."""
    if not pairs:
        return ""
    parts = []
    for a, b, only_a, only_b in pairs:
        da = ", ".join(only_a[:6]).replace("_", " ") or "their own face"
        db = ", ".join(only_b[:6]).replace("_", " ") or "their own face"
        parts.append(f"{a} and {b} look alike to the video model. Every time both are on screen, say who is on "
                     f"the LEFT and who is on the RIGHT, and name the visible difference each time ({a}: {da}; "
                     f"{b}: {db}). Prefer one face per shot for their close-ups.")
    return "LOOKALIKES: " + " ".join(parts)


# ------------------------------------------------------------ 2. story check

MOVES = re.compile(
    r"\b(lean|turn|lift|open|raise|lower|put|place|rest|reach|point|gesture|tilt|step|walk|sit|stand|rise|"
    r"shrug|cross|fold|touch|pass|hand|hold|grab|wave|clap|laugh|sigh|breathe|exhale|inhale|straighten|"
    r"shift|slide|pick|drop|push|pull|hug|run|jump|throw|enter|wipe|adjust|bow|press|squeeze|pat|rub|"
    r"glance|peek|spin|nudge|cover|tap|swallow|freeze|back|fling|toss|set|draw|close|widen|shoot|slump|"
    r"stretch|kneel|crouch|bend|duck|clutch|nod|shake|smile|frown|grin|flinch|roll|cross|look|show|"
    r"offer|give|take|move|bring|come|go)\w*\b", re.I)
WEAK_ONLY = re.compile(r"^\W*\w+(\s+\w+)?\s+(speaks|says|talks|asks|answers|explains|replies|nods|smiles|listens|"
                       r"looks)\b[^,;.]{0,40}$", re.I)
LABEL = re.compile(r"\b(feels?|feeling|a look of|a sense of|seems? to|appears? to|an? expression of|"
                   r"with a look of)\b", re.I)
HANDS = re.compile(r"\b(gestur\w*|palms?|(open|raised|lifted|empty) hands?|hands? (rises?|lifts?|opens?|goes up|comes up)|"
                   r"(lifts?|raises?|opens?|spreads?|turns?) (a |one |both |her |his |their )?(empty |open )?hands?|"
                   r"claps?|points?|waves?)\b", re.I)
FINE = re.compile(r"\b(writes?|writing|types?|typing|texts?|texting|scrolls?|signs the|reads the|dials?|"
                  r"threads?|ties a|buttons up)\b", re.I)
TEXT = re.compile(r"\b(signs?|signboard|poster|label|banner|caption|logo|headline|written on|screen shows|"
                  r"letters?|subtitles?)\b", re.I)
GAZE = re.compile(r"\b(toward|towards|at the camera|into the camera|to the camera|into the lens|at (her|him|them)|"
                  r"off-screen|off screen|across|over \w+'s shoulder|"
                  r"(eyes|gaze|looks?|looking|glances?|stares?|staring|turns?|faces?|facing|watch\w*)\b[^.;]{0,25}?"
                  r"\b(on|at|to|toward|towards|into|up|down|away|left|right))\b", re.I)
SLOWMO = re.compile(r"slow[- ]motion", re.I)


# ------------------------------------------------------------ subjects
# Not every shot has a face: a product ad has the product (cast id "product"),
# a pet film an animal, an establishing shot only a place. Rules about bodies,
# gaze, hands and faces apply to people only; a product keeps its own label.

ANIMAL = re.compile(r"\b(cat|kitten|dog|puppy|goat|kid goat|cow|calf|horse|donkey|sheep|lamb|parrot|bird|hen|"
                    r"chicken|rooster|duck|rabbit|bunny|fish|camel|buffalo|monkey|lion|tiger|bear|elephant|"
                    r"squirrel|mouse|owl)\b", re.I)


def subject_kinds(characters: dict, photo_cast: dict | None = None) -> dict[str, str]:
    """{cast id: "person" | "animal" | "product"} from the engine bible's characters.
    The product (and an object from a photo) is cast id "product"; a photo person
    is always a person; others are animals when their body names one."""
    out = {}
    for cid, rec in (characters or {}).items():
        rec = rec if isinstance(rec, dict) else {}
        if cid == "product":
            out[cid] = "product"
        elif cid in (photo_cast or {}):
            out[cid] = "person"
        else:
            body = f"{rec.get('body') or ''} {rec.get('name') or ''}"
            out[cid] = "animal" if ANIMAL.search(body) and not re.search(r"\b(man|woman|boy|girl|person)\b", body, re.I) \
                else "person"
    return out


def people_in(ids, kinds: dict[str, str] | None) -> list[str]:
    """The ids that are people (unknown ids count as people, the old behaviour)."""
    return [i for i in ids if (kinds or {}).get(i, "person") == "person"]


def shot_ids(shot: dict) -> list[str]:
    return [str(c.get("id")) for c in shot.get("characters") or [] if isinstance(c, dict) and c.get("id")]


# things that move in a shot without a person: products, places, animals
THING_MOVES = re.compile(r"\b(rotat\w*|spins?|turns?|pours?|drips?|steam\w*|rises?|falls?|swirl\w*|splash\w*|"
                         r"glint\w*|gleam\w*|flicker\w*|sway\w*|rustl\w*|flutter\w*|blow\w*|drift\w*|slides?|"
                         r"rolls?|opens?|closes?|lands?|bounces?|fizz\w*|bubbl\w*|melts?|light (moves|sweeps)|"
                         r"sweeps?|reveals?|walks?|runs?|jumps?|wags?|purrs?|pounces?|stretches|blinks?)\b", re.I)


def story_shots(data: dict) -> list[dict]:
    """The shots of a story reply in order, with ids like the engine's
    (<scene>_<nnn>): {id, scene, entry (the compact list), line, take, at}."""
    out = []
    for sc in ((data.get("shots") or {}).get("shots") or []):
        if not isinstance(sc, dict):
            continue
        scene = str(sc.get("scene") or "s??")
        n = 0
        for t, take in enumerate(sc.get("takes") or []):
            entries = take.get("shots") if isinstance(take, dict) else None
            for i, e in enumerate(entries or []):
                if not isinstance(e, list) or not e:
                    continue
                if e[0] == "D":
                    if out and out[-1]["scene"] == scene:
                        out[-1]["line"] = e[3] if len(e) > 3 else ""
                        out[-1]["speaker"] = e[1] if len(e) > 1 else ""
                    continue
                n += 1
                out.append({"id": f"{scene}_{n:03d}", "scene": scene, "entry": e, "line": "", "speaker": "",
                            "take": take, "at": i})
    return out


def _with(entry: list) -> list:
    extra = entry[7] if len(entry) > 7 and isinstance(entry[7], dict) else {}
    w = extra.get("with") or []
    return w if isinstance(w, list) else []


def _people(entry: list) -> list[str]:
    ids = [str(entry[2])] if len(entry) > 2 else []
    for w in _with(entry):
        ids.append(str(w[0] if isinstance(w, list) and w else w))
    return ids


def check_story(data: dict, scripted: bool, kinds: dict[str, str] | None = None) -> dict[str, list[str]]:
    """{shot id: [problems]} for shots that break the rules every film needs.
    kinds = subject_kinds(): body, gaze and hand rules apply to people only."""
    shots = story_shots(data)
    by_scene: dict[str, set] = {}
    for s in shots:
        by_scene.setdefault(s["scene"], set()).update(people_in(_people(s["entry"]), kinds))
    issues: dict[str, list[str]] = {}

    def add(sid, msg):
        issues.setdefault(sid, []).append(msg)

    prev = None
    for s in shots:
        e, sid = s["entry"], s["id"]
        if len(e) < 7:
            continue
        size, cam, action = str(e[0]), str(e[1]), str(e[4] or "")
        ids = _people(e)
        people = people_in(ids, kinds)
        product = any((kinds or {}).get(i) == "product" for i in ids)
        many = len(by_scene.get(s["scene"], ())) > 1
        if people:
            if not MOVES.search(action) or WEAK_ONLY.match(action):
                add(sid, "the action has no body movement: write what the body does from start to end "
                         "(leans in, puts something down, opens a hand on a key word, turns to someone)")
            elif s["line"] and len(action.split()) < 7:
                add(sid, "a speaking shot needs what the speaker's body does WHILE saying the line, not only a nod or smile")
        elif not (MOVES.search(action) or THING_MOVES.search(action)) and cam == "static":
            add(sid, "nothing moves: give the shot one visible motion (the camera pushes in or orbits, steam rises, "
                     "the product turns, light sweeps across)")
        if LABEL.search(action):
            add(sid, "a feeling is named: show it with the body instead (see BODY LANGUAGE)")
        if people and size in CLOSE and HANDS.search(action):
            add(sid, f"a hand gesture in a {size.replace('_', ' ')} is out of frame: use medium_close_up or wider, "
                     "or move the feeling into the face")
        if FINE.search(action):
            add(sid, "fine hand work (writing, typing, phones) renders badly: show the moment another way")
        if TEXT.search(action) and not product:
            add(sid, "text, signs or screens in the picture render badly: show it without words")
        if SLOWMO.search(action):
            add(sid, "no slow motion: real-time speed")
        if len(people) > 3:
            add(sid, "more than 3 people who matter: put the rest in the background or split the shot")
        if len(action.split()) > 30 or action.lower().count(" then ") >= 2:
            add(sid, "too much for 5 seconds: one main action")
        if many and len(people) == 1 and len(ids) == 1 and not GAZE.search(action):
            add(sid, "a solo shot in a scene with others: say where the person looks (e.g. toward Mehwish, off-screen left)")
        if s["line"] and s["speaker"] and s["speaker"] not in ids:
            add(sid, f"the speaker {s['speaker']} is not on screen: make them the lead or put them in `with`")
        if s["line"] and any(not isinstance(w, list) for w in _with(e)):
            add(sid, "a listener in `with` has no reaction: write [id, emotion, reaction] (a nod, a smile, eyes widen)")
        if not scripted and s["line"] and len(str(s["line"]).split()) > 12:
            add(sid, "the line is over 12 words: shorten it or split it across two shots")
        if prev is not None and prev["scene"] == s["scene"] and list(prev["entry"][:2]) == [size, cam]:
            add(sid, "the same shot size and camera as the shot before: change one of them")
        prev = s
    return issues


def repair_request(data: dict, issues: dict[str, list[str]]) -> str:
    """A short, focused request: only the failing shots, with their problems."""
    shots = {s["id"]: (k, s) for k, s in enumerate(story_shots(data))}
    order = [s for s in story_shots(data)]
    parts = []
    for sid, probs in issues.items():
        k, s = shots[sid]
        before = order[k - 1]["entry"][4] if k > 0 and len(order[k - 1]["entry"]) > 4 else "(start of the film)"
        after = order[k + 1]["entry"][4] if k + 1 < len(order) and len(order[k + 1]["entry"]) > 4 else "(end)"
        parts.append(
            f"{sid}: {json.dumps(s['entry'], ensure_ascii=False)}"
            + (f"\n  line said in it: {json.dumps(s['line'], ensure_ascii=False)} (by {s['speaker']})" if s["line"] else "")
            + f"\n  shot before: {before}\n  shot after: {after}"
            + "".join(f"\n  PROBLEM: {p}" for p in probs))
    return (
        "You wrote the shot list of a short film. These shots break rules the video model needs. Rewrite ONLY "
        "these shots. Keep each shot's lead character (3rd value), its moment in the story and its dialogue line "
        "(the line is not part of the entry; do not add it). Change only what each PROBLEM asks.\n\n"
        + "\n\n".join(parts)
        + craft_block()
        + "\n\nReply with JSON only, one key per shot id, the value the full corrected entry in the same compact "
        "format [shot_size, camera, character_id, emotion, primary_action, power_or_null, tier, extra]. "
        "In extra always give \"with\": everyone else in the shot as [id, emotion, reaction], or [] when the "
        "lead is alone:\n"
        '{"' + next(iter(issues)) + '": ["medium_close_up", "static", "...", "...", "...", null, "standard", '
        '{"with": []}]}'
    )


def json_objects(reply: str) -> dict:
    """Every JSON object in a reply, merged. Small models often answer with one
    object per line ({"s01_002": [...]} then {"s01_003": [...]}) or wrap them in
    ``` fences; one json.loads over the whole reply then reads nothing."""
    dec, out, k = json.JSONDecoder(), {}, 0
    while True:
        k = reply.find("{", k)
        if k < 0:
            return out
        try:
            obj, end = dec.raw_decode(reply, k)
        except ValueError:
            k += 1
            continue
        if isinstance(obj, dict):
            out.update(obj)
        k = end


def apply_repairs(data: dict, reply: str) -> list[str]:
    """Patch the corrected entries into `data` in place. Returns the shot ids changed.
    An entry is taken only if it keeps the shot's lead and uses valid sizes and cameras."""
    fixes = json_objects(reply)
    done = []
    for s in story_shots(data):
        new = fixes.get(s["id"]) if isinstance(fixes, dict) else None
        old = s["entry"]
        if not (isinstance(new, list) and len(new) >= 7 and str(new[2]) == str(old[2])
                and new[0] in SIZES and new[1] in CAMERAS and isinstance(new[4], str) and new[4].strip()):
            continue
        new = list(new)
        new[5] = old[5]                          # a power stays the story's call
        if len(old) > 7 and isinstance(old[7], dict):
            merged = dict(old[7])
            if len(new) > 7 and isinstance(new[7], dict):
                merged.update({k: v for k, v in new[7].items() if v not in (None, "")})
            new = new[:7] + [merged]
        s["take"]["shots"][s["at"]] = new
        done.append(s["id"])
    return done


def polish_story(reply: str, writer, folder: Path, scripted: bool, rounds: int = 2,
                 kinds: dict[str, str] | None = None) -> str:
    """The story reply with its failing shots fixed by the writer (up to `rounds`
    focused requests). Returns the reply unchanged when it cannot be read."""
    i, j = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[i:j + 1]) if 0 <= i < j else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return reply
    report = []
    for n in range(1, rounds + 1):
        issues = check_story(data, scripted, kinds)
        report.append({"round": n, "issues": issues})
        if not issues:
            break
        log.info("story check round %d: %d shot(s) to fix: %s", n, len(issues), ", ".join(issues))
        ask = repair_request(data, issues)
        try:
            answer = writer.write(ask, folder)
        except Exception as e:  # noqa: BLE001 - the story goes on as written
            log.warning("story fix request failed: %s", str(e)[:200])
            break
        (folder / f"story_fix_{n}.txt").write_text(ask + "\n\n=== REPLY ===\n" + answer, encoding="utf-8")
        changed = apply_repairs(data, answer)
        log.info("story check round %d: fixed %d shot(s)", n, len(changed))
        if not changed:
            break
    left = check_story(data, scripted, kinds)
    report.append({"left": left})
    (folder / "story_check.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    if left:
        log.info("story check: %d shot(s) still have notes (kept): %s", len(left), ", ".join(left))
    return reply[:i] + json.dumps(data, ensure_ascii=False) + reply[j + 1:]


# ------------------------------------------------------------ 3. shot prompts

TIMING = re.compile(r"\b(then|as (she|he|they)|while|on the word|after|before|finally|at the end|a moment later|"
                    r"first|until|pauses?|a beat|now|slowly|as the camera)\b", re.I)
SHAKE = re.compile(r"\b(handheld|shak(e|y|ing)|jitter\w*)\b", re.I)
PROMPT_LABEL = re.compile(r"\b(a look of|a sense of|an? expression of|conveying|feels?|feeling of|"
                          r"with a (\w+ )?(look|air) of)\b", re.I)


# "no glasses", "without a logo": LTX runs at cfg 1.0 with an empty negative
# prompt, so the noun is drawn (Behind the Silence, 5 Dec 2026: 76 prompts said
# "no glasses", the glasses appeared). Quoted dialogue is not checked.
NEGATION = re.compile(r"\b(?:no|without|never|not)\s+(?:a |an |any |the |visible |other )?"
                      r"(?!non-diegetic|one\b|longer|more|less|only|moving|quite|yet|just|until|even|too)([a-z][a-z-]+)", re.I)
_QUOTED = re.compile(r"[\"“][^\"”]*[\"”]")


def negations(text: str) -> list[str]:
    return [m.group(0) for m in NEGATION.finditer(_QUOTED.sub(" ", text or ""))]


def drop_negations(text: str) -> str:
    """Take out the "no X" clauses a writer left ("..., no glasses,", "with no logo")."""
    out = re.sub(r"\s*(?:,|;|\band\b|\bwith\b)?\s*\b(?:no|without)\s+[^,.;\"“]*?(?=[,.;]|$)", "", text, flags=re.I)
    return re.sub(r"\s+([,.;])", r"\1", re.sub(r",\s*,", ",", out)).strip()


def check_prompt(text: str, shot: dict, family: str = "ltx", kinds: dict[str, str] | None = None) -> list[str]:
    """Problems in one shot's video prompt."""
    out = []
    ids = shot_ids(shot)
    product = any((kinds or {}).get(i) == "product" for i in ids)
    words = len(text.split())
    if family == "ltx" and not 70 <= words <= 200:
        out.append(f"{words} words: LTX wants one paragraph of about 80 to 180 words")
    if PROMPT_LABEL.search(text):
        out.append(f"a feeling is named ('{PROMPT_LABEL.search(text).group(0)}'): describe what the face and body do")
    if (shot.get("camera") != "handheld" and SHAKE.search(_QUOTED.sub(" ", text))
            and not re.search(r"\b(no|without) (camera )?shake", text, re.I)):
        out.append("camera shake or handheld: the camera is steady (tripod or slow dolly)")
    if SLOWMO.search(text) and not re.search(r"\b(no|never) slow motion", text, re.I):
        out.append("slow motion: real-time speed")
    if family == "ltx" and negations(text):
        out.append(f"says what is NOT there ({', '.join(negations(text)[:3])}): the video model draws every noun it "
                   "reads; say only what IS there")
    if len(TIMING.findall(text)) < 2:
        out.append("no pacing: say what happens first, next and at the end ('then', 'on the word ...', 'a beat later')")
    if shot.get("dialogue") and not GAZE.search(text):
        out.append("where the speaker looks is not said")
    if (people_in(ids, kinds) and str(shot.get("shot_size")) in CLOSE and HANDS.search(text)
            and not re.search(r"\b(into|in) (the )?frame\b", text, re.I)):
        out.append("a hand gesture in a close-up is out of frame: keep it in the face, or say the hand rises into frame")
    if TEXT.search(text) and not product and not re.search(r"no (on-screen )?text", text, re.I):
        out.append("text, signs or screens render badly: leave them out")
    return out


def check_image(text: str, shot: dict, kinds: dict[str, str] | None = None) -> list[str]:
    """Problems in an opening image prompt. Gaze, hands and posing are judged
    only when people are in the shot (a product or a place has none)."""
    out = []
    if negations(text):
        out.append(f"says what is NOT there ({', '.join(negations(text)[:3])}): say only what IS there")
    if not people_in(shot_ids(shot), kinds):
        return out
    if not GAZE.search(text):
        out.append("say where each person looks (toward the other person, or into the camera only when the shot says so)")
    if str(shot.get("shot_size")) not in CLOSE and not re.search(r"\bhands?\b", text, re.I):
        out.append("say where the hands are (resting on the table, starting a gesture): a portrait with hidden hands looks posed")
    if re.search(r"\b(smiles? at the camera|poses?|portrait)\b", text, re.I) and "camera" not in str(shot.get("primary_action", "")).lower():
        out.append("it reads as a posed portrait: show the first instant of the action instead")
    return out


def head_count(shot: dict, names: dict[str, str], kinds: dict[str, str] | None = None) -> str:
    """A fixed line for the opening image: who is in it, each once, plain surfaces.
    Worded positively: the picture and video models draw the nouns they read, so
    "no text" or "no reflections" puts text and reflections in (kino.looks)."""
    ids = shot_ids(shot)
    name = lambda i: names.get(i, i.replace("_", " ").title())  # noqa: E731
    who = [name(i) for i in people_in(ids, kinds)]
    products = [name(i) for i in ids if (kinds or {}).get(i) == "product"]
    others = [name(i) for i in ids if (kinds or {}).get(i) == "animal"]
    plain = (f" The only lettering in the picture is on {products[0]}, exactly as in its photos; walls and "
             "clothes are plain." if products else " Every wall, sign and piece of clothing is plain and unmarked.")
    parts = []
    if who:
        n = len(who)
        parts.append(f"Exactly {'one person' if n == 1 else f'{n} people'} in the frame: {', '.join(who)}, each shown "
                     "once; every visible hand belongs to them.")
    if others:
        parts.append(f"{', '.join(others)} appears once.")
    if products:
        parts.append(f"{products[0]} appears once, its shape, colour and label exactly as in its photos.")
    return (" " + " ".join(parts) if parts else "") + plain


_BLOCK = re.compile(r"^(Shot\s+[\w-]+|Opening image \(for Shot\s+[\w-]+\))\s*:\s*", re.M | re.I)


def split_reply(reply: str) -> dict[str, str]:
    """{"Shot s01_001": text, "Opening image (for Shot s01_001)": text}."""
    marks = list(_BLOCK.finditer(reply))
    out = {}
    for k, m in enumerate(marks):
        end = marks[k + 1].start() if k + 1 < len(marks) else len(reply)
        label = re.sub(r"\s+", " ", m.group(1).strip())
        out[label] = reply[m.end():end].strip()
    return out


def join_reply(blocks: dict[str, str]) -> str:
    return "\n\n".join(f"{k}: {v}" for k, v in blocks.items())


def wanted_labels(brief: str) -> list[str]:
    """The block labels the brief's REPLY FORMAT asks for."""
    tail = brief[brief.rfind("REPLY FORMAT"):] if "REPLY FORMAT" in brief else ""
    return [re.sub(r"\s+", " ", m.group(1).strip()) for m in _BLOCK.finditer(tail)]


def reply_issues(blocks: dict[str, str], shots: dict[str, dict], family: str,
                 wanted: list[str] | None = None, kinds: dict[str, str] | None = None) -> dict[str, list[str]]:
    out = {}
    for label in wanted or []:
        if label not in blocks:
            out[label] = ["missing: write this block too"]
    for label, text in blocks.items():
        m = re.search(r"Shot\s+([\w-]+)", label)
        sid = m.group(1) if m else ""
        shot = shots.get(sid, {})
        probs = check_image(text, shot, kinds) if label.lower().startswith("opening")             else check_prompt(text, shot, family, kinds)
        if probs:
            out[label] = probs
    return out


def finish_blocks(blocks: dict[str, str], shots: dict[str, dict], names: dict[str, str],
                  kinds: dict[str, str] | None = None) -> dict[str, str]:
    """Add the fixed head-count line to every opening image."""
    out = {}
    for label, text in blocks.items():
        if label.lower().startswith("opening") and "appears once" not in text and "Exactly " not in text                 and "plain and unmarked" not in text:
            sid = re.search(r"Shot\s+([\w-]+)", label)
            text = text.rstrip() + head_count(shots.get(sid.group(1) if sid else "", {}), names, kinds)
        out[label] = text
    return out


def fix_block_request(label: str, text: str, problems: list[str], shot: dict, names: dict[str, str]) -> str:
    """A short request for one prompt and its named problems. A small model
    ignores 'fix these' at the end of an 8000-character brief (qwen3:8b sent the
    same paragraph back three times, 4 Dec 2026); one prompt, one list works."""
    who = ", ".join(names.get(str(c.get("id")), str(c.get("id"))) for c in shot.get("characters") or []
                    if isinstance(c, dict))
    kind = "opening image (a still picture: no motion, no sound)" if label.lower().startswith("opening") \
        else "video prompt (one paragraph, present tense)"
    return (f"Rewrite this {kind} for a {str(shot.get('shot_size') or '').replace('_', ' ')} shot"
            + (f" of {who}" if who else "") + ". Keep everything it says that is right: the people and how they "
            "look, the place, the light, every quoted line word for word, the sound. Fix exactly these problems:\n"
            + "\n".join(f"{k}. {x}" for k, x in enumerate(problems, 1))
            + "\n\nTHE PROMPT:\n" + text + "\n\nReply with the rewritten prompt only, no label, no notes.")


def patch_block(label: str, text: str, problems: list[str], shot: dict, names: dict[str, str]) -> str:
    """Code-side fixes for what a writer left: plain sentences the model reads well."""
    add = []
    joined = " ".join(problems)
    if "camera shake" in joined:
        text = SHAKE.sub("steady", text)
        add.append("The camera is steady on a tripod.")
    if "slow motion" in joined:
        text = SLOWMO.sub("real-time", text)
        add.append("Everything moves at real-time speed.")
    if "where" in joined and "looks" in joined:
        ids = [str(c.get("id")) for c in shot.get("characters") or [] if isinstance(c, dict)]
        lead = names.get(ids[0], ids[0]) if ids else "The speaker"
        other = names.get(ids[1], ids[1]) if len(ids) > 1 else "the person they are talking to"
        add.append(f"{lead} looks at {other} while speaking.")
    if "is NOT there" in joined:
        text = drop_negations(text)
    if "text, signs" in joined:
        add.append("Every wall, sign and piece of clothing is plain and unmarked.")
    if "hands are" in joined:
        add.append("Their hands rest naturally in view.")
    return (text.rstrip() + " " + " ".join(add)).strip() if add else text


def write_take(eng: Engine, writer, pid: str, sid: str, shots: dict[str, dict], names: dict[str, str],
               folder: Path, rounds: int = 2, note: str = "", kinds: dict[str, str] | None = None) -> list[str]:
    """Write, check, repair and import the prompts of the take that holds `sid`.
    Returns the shot ids the engine saved ([] leaves the take to the engine).

    Repairs go one prompt at a time in a short request; a reply that does not
    lower the problems is dropped; whatever is left that code can fix (shake,
    slow motion, gaze, text, hands) is patched in."""
    res = eng.prompt_brief_full(pid, [sid])
    brief, want = str(res.get("text") or ""), [str(x) for x in res.get("shots") or [sid]]
    if not brief:
        return []
    if note:
        brief = brief.replace("\nREPLY FORMAT", "\n" + note + "\n\nREPLY FORMAT", 1)
    family = "h3" if "HOW H3" in brief or "[TIMELINE" in brief else "ltx"
    wanted = wanted_labels(brief)
    log_lines = []
    blocks: dict[str, str] = {}
    for attempt in range(2):                       # the whole take; a second try only if blocks are missing
        try:
            reply = writer.write(brief if attempt == 0 else brief + "\n\nWrite EVERY block of the reply format: "
                                 + ", ".join(x for x in wanted if x not in blocks), folder)
        except Exception as e:  # noqa: BLE001 - the engine then writes this take itself
            log.warning("%s: writer failed (%s); the engine writes this take", sid, str(e)[:200])
            break
        for k, v in split_reply(reply).items():
            blocks.setdefault(k, v)
        log_lines.append("=== REPLY ===\n" + reply)
        if all(x in blocks for x in wanted):
            break
    if not blocks:
        return []

    def sid_of(label):
        m = re.search(r"Shot\s+([\w-]+)", label)
        return m.group(1) if m else ""

    def probs_of(label, text):
        shot = shots.get(sid_of(label), {})
        return check_image(text, shot, kinds) if label.lower().startswith("opening")             else check_prompt(text, shot, family, kinds)

    for n in range(rounds):
        issues = {k: probs_of(k, v) for k, v in blocks.items()}
        issues = {k: v for k, v in issues.items() if v}
        log_lines.append(f"=== CHECK {n} ===\n" + json.dumps(issues, indent=1))
        if not issues:
            break
        better = 0
        for label, probs in issues.items():
            shot = shots.get(sid_of(label), {})
            try:
                new = writer.write(fix_block_request(label, blocks[label], probs, shot, names), folder)
            except Exception as e:  # noqa: BLE001
                log.info("%s: fix request failed (%s)", label, str(e)[:120])
                continue
            new = re.sub(r"^\s*(Shot\s+[\w-]+|Opening image \(for Shot\s+[\w-]+\))\s*:\s*", "", new.strip(), flags=re.I)
            log_lines.append(f"=== FIX {label} ===\n" + new)
            if new and len(probs_of(label, new)) < len(probs):
                blocks[label] = new
                better += 1
        if not better:
            break                                   # the writer is not getting further: stop asking
    for label, text in list(blocks.items()):
        probs = probs_of(label, text)
        if probs:
            blocks[label] = patch_block(label, text, probs, shots.get(sid_of(label), {}), names)
    left = {k: probs_of(k, v) for k, v in blocks.items()}
    log_lines.append("=== LEFT ===\n" + json.dumps({k: v for k, v in left.items() if v}, indent=1))
    (folder / f"prompts_{want[0]}.txt").write_text("\n\n".join(log_lines), encoding="utf-8")
    done = finish_blocks(blocks, shots, names, kinds)
    (folder / f"blocks_{want[0]}.json").write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
    out = eng.import_prompts(pid, join_reply(done))
    saved = [str(x) for x in out.get("saved") or []]
    if out.get("refused"):
        log.info("engine refused %s: %s", ", ".join(out["refused"]), str(out["refused"])[:300])
    return saved


def write_all(eng: Engine, writer, pid: str, folder: Path, rounds: int = 2,
              photo_cast: dict | None = None) -> dict:
    """Every shot that has no hand-written prompt yet, take by take in story order."""
    folder.mkdir(parents=True, exist_ok=True)
    rows = eng.shots(pid)
    shots = {str(r.get("shot_id")): (r.get("json") if isinstance(r.get("json"), dict) else {}) for r in rows}
    bible = eng.bible(pid)
    names = {cid: str((rec or {}).get("name") or cid) for cid, rec in (bible.get("characters") or {}).items()}
    kinds = subject_kinds(bible.get("characters") or {}, photo_cast)
    note = lookalike_rule(lookalikes({cid: (names[cid], str((rec or {}).get("body") or ""))
                                      for cid, rec in (bible.get("characters") or {}).items()
                                      if kinds.get(cid) == "person"}))
    done: set[str] = set()
    saved: list[str] = []
    for r in rows:
        sid = str(r.get("shot_id"))
        if sid in done or str(r.get("status")) not in ("pending", "queued", "prompt", "failed", ""):
            continue
        try:
            got = write_take(eng, writer, pid, sid, shots, names, folder, rounds, note, kinds)
        except EngineError as e:
            log.warning("%s: prompts not written here (%s); the engine writes them", sid, e)
            got = []
        done.add(sid)
        done.update(got)
        saved += got
    log.info("shot prompts written and checked here: %d of %d shots", len(saved), len(rows))
    return {"saved": saved, "total": len(rows)}
