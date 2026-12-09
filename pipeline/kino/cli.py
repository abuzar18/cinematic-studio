"""Command line: python -m kino new|resume|status. Every run keeps a state file,
so a crash, reboot or closed window resumes where it stopped."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import avatar, brand, casting, config, fixer, framecheck, looks, promptcraft, review, enginecheck, history, jobs, layout, memory, notify, series, shorts, voice, writers
from .engine import FINISHED, NEEDS_YOU, STOPPED, Engine, EngineError

log = logging.getLogger("kino")

STAGES = ("created", "story", "cast", "rendering", "assembled")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "level": record.levelname, "logger": record.name,
                           "msg": record.getMessage()}, ensure_ascii=False)


def setup_logging(workdir: Path | None, verbose: bool) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(message)s", "%H:%M:%S"))
    root.addHandler(console)
    rep = jobs.reporter()
    if rep.on and not any(isinstance(h, jobs.JobLogHandler) for h in root.handlers):
        root.addHandler(jobs.JobLogHandler(rep))     # the Studio's Tasks panel shows the last lines
    if workdir:
        fh = logging.FileHandler(workdir / "run.log.jsonl", encoding="utf-8")
        fh.setFormatter(JsonFormatter())
        root.addHandler(fh)


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:48].rstrip("-") or "film")


def with_style(idea: str, style: str, off: bool = False, always: str = "") -> str:
    """The idea plus the standing director notes from settings: the preset or
    [film] style, then the [film] always rules. -NoStyle drops both."""
    notes = " ".join(n for n in (style, always) if n)
    if off or not notes:
        return idea
    return f"{idea.rstrip()}\n\nDirector notes: {notes}"


def safe_title(text: str) -> str:
    return re.sub(r'[:\\/*?"<>|\x00]', "", text).strip() or "film"


# ---- state ---------------------------------------------------------------
def load_state(workdir: Path) -> dict:
    f = workdir / "state.json"
    if not f.exists():
        raise SystemExit(f"no state.json in {workdir}")
    return json.loads(f.read_text(encoding="utf-8"))


def save_state(workdir: Path, state: dict) -> None:
    state["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = workdir / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(workdir / "state.json")


def reached(state: dict, stage: str) -> bool:
    return STAGES.index(state["stage"]) >= STAGES.index(stage)


# ---- steps ---------------------------------------------------------------
BRIDGE_OFFSET = {"claude": 0, "codex": 1, "ollama": 2, "gemini": 3}


def bridge_port(s: config.Settings, writer: str = "claude") -> int:
    """Each writer has its own port (claude = bridge_port, codex +1, ollama +2), so
    several bridges can run at once and switching writers needs no window closed."""
    return s.bridge_port + BRIDGE_OFFSET.get(writer, 0)


def bridge_url(s: config.Settings, writer: str = "claude") -> str:
    from .bridge import HOST
    return f"http://{HOST}:{bridge_port(s, writer)}/v1"


def bridge_writer(s: config.Settings, writer: str = "claude") -> str | None:
    """Which writer answers on that writer's port, or None when nothing does."""
    try:
        with urllib.request.urlopen(bridge_url(s, writer) + "/models", timeout=3) as r:
            return str(json.load(r)["data"][0]["id"])
    except (OSError, ValueError, KeyError, IndexError):
        return None


def bridge_up(s: config.Settings, writer: str = "claude") -> bool:
    return bridge_writer(s, writer) is not None


def ensure_bridge(s: config.Settings, writer: str) -> None:
    """Start the subscription bridge in its own window if it is not running.
    It must stay open while the film renders: the engine asks it for shot prompts."""
    running = bridge_writer(s, writer)
    if running == writer:
        return
    if running:
        raise writers.WriterError(
            f"port {bridge_port(s, writer)} answers as '{running}', not '{writer}'. "
            "Close that bridge window and run again.")
    log.info("starting the %s bridge on %s (leave that window open)", writer, bridge_url(s, writer))
    subprocess.Popen([sys.executable, "-m", "kino", "bridge", "--writer", writer,
                      "--port", str(bridge_port(s, writer))],
                     cwd=Path(__file__).resolve().parents[1],
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    for _ in range(30):
        if bridge_up(s, writer):
            return
        time.sleep(1)
    raise writers.WriterError(f"bridge did not start on port {bridge_port(s, writer)}")


def connect_writer(eng: Engine, s: config.Settings, state: dict) -> None:
    """Point the engine's AI writer at the chosen subscription (claude / codex)."""
    name = state["writer"]
    if name in BRIDGE_OFFSET:
        ensure_bridge(s, name)
        eng.set_ai_writer(state["pid"], bridge_url(s, name), name)


def builtin_story(eng: Engine, pid: str) -> None:
    """The engine writes outline then each scene, sending validator errors back for fixes."""
    eng.builtin_writer_start(pid)
    last = ""
    while True:
        job = eng.builtin_writer_status(pid).get("active") or {}
        msg = f"{job.get('stage', '')} {job.get('done', 0)}/{job.get('total', 0)} {job.get('message', '')}".strip()
        if msg != last:
            log.info("writer: %s", msg)
            last = msg
        if not job.get("running"):
            break
        time.sleep(10)
    if job.get("error"):
        raise EngineError(f"story writer failed: {job['error']}")


# A line of dialogue in a script: 'Zoya (anchor voice): "..."' or 'Ali: ...'
SCRIPT_LINE = re.compile(r"^\s*[-*]?\s*[A-Z][\w .'-]{0,30}(\([^)]*\))?\s*:\s*[\"“]", re.M)


def has_script(idea: str) -> bool:
    """True when the idea already holds written dialogue (2+ quoted speaker lines)."""
    return len(SCRIPT_LINE.findall(idea or "")) >= 2


# Common sense the video model cannot work out for itself. It only sees each shot's
# text and the place picture, never the dialogue's meaning: Ghar News (3 Dec 2026)
# said "the mithai box is empty" over a full box in 4 shots, and the same person
# showed up twice in 5 shots of Ghar and Mano Billi.
LOGIC_RULES = [
    "WHAT IS SAID IS WHAT WE SEE. If a line or the story says something about a visible thing "
    "(a box is empty, a plate is clean, a glass is broken, a door is locked, it is raining), the "
    "picture must show exactly that. The video model never hears the dialogue, so write the state in "
    "plain visual words: (1) in the location's descriptor, as it is when the scene opens, e.g. "
    "'an open mithai box on the dining table, completely EMPTY, only a few crumbs inside'; "
    "(2) inside the action text of EVERY shot where the thing can be seen, e.g. 'holds up the open, "
    "EMPTY mithai box'; (3) in the shot's \"end\" when it changes during the shot. Never describe "
    "a prop in a way that contradicts a line.",
    "Keep objects consistent: an item eaten, broken, moved or taken stays that way in every later "
    "shot unless a shot shows it change back.",
    "EACH PERSON APPEARS ONCE. A shot shows every person at most one time: never two copies of the "
    "same person, never a twin, never a reflection that looks like a second person. Only the people "
    "named in a shot are in it; nobody from the cast wanders in. Call people by their NAME in the "
    "action text (\"Ali crouches...\"), never by a description alone.",
    "Every character and place a shot uses must be listed in the bible (characters with body, outfit "
    "and emotion_palette; locations with descriptor and lighting). Use each character's id exactly "
    "and only emotions from their own palette.",
    "Common sense: people act in a believable order (you open a box before looking inside, you "
    "stand up before you walk away), use their hands for one thing at a time, and react to what "
    "just happened in the previous shot.",
]


# How people move and act. The Anorexia reel (4 Dec 2026) had shots like "Ayesha
# gives a confident slight nod" over 5 s, a listener nobody saw, a clipboard in
# Ayesha's hand in every shot (it was in her look) and a pen in Mehwish's: stiff,
# talking-portrait shots with no interaction. LTX's prompting guide: a verb that
# moves something in every sentence, emotion as physical cues, beats paced.
PERFORMANCE_RULES = [
    "ACT IT, DON'T LABEL IT. Each primary_action is what the body does from start to end, with "
    "verbs: a speaking shot says what the speaker does WHILE saying the line (leans in, puts the "
    "pen down and opens a hand on the key word, turns from the other person to the camera), never "
    "only \"speaks\", \"nods\" or \"looks worried\". Feelings are physical cues (brows draw "
    "together, a slow breath out, a half smile).",
    # Measured on Behind the Silence (5 Dec 2026): Mehwish's face held 0.37 in solo shots and
    # 0.22 in two-shots (Ayesha 0.39 / 0.36); the old "every third shot shows both" rule made
    # 13 of 26 shots two-shots. Every extra face in a shot is a face the video model can lose.
    "ONE FACE WHERE YOU CAN. A line said to the camera, or a line whose listener does not matter, "
    "is a solo shot of the speaker (medium close-up or close-up). Show two people together only "
    "where the moment needs both: a greeting, a reaction that matters, a touch, a goodbye; at most "
    "about one shot in four. When two people talk TO each other, prefer an over the shoulder "
    "(the listener's shoulder and the back of the head in the foreground, the speaker's face "
    "large) to a side-by-side two-shot. In a solo shot the action says where the person looks "
    "(\"into the camera\", or \"toward Mehwish, off-screen left\"); whoever sits on the left stays "
    "on the left for the whole scene.",
    "HANDS: a gesturing hand is empty and in frame (medium close-up or wider); a prop is held only "
    "in the shots whose action uses it and is put down first; no writing, typing or fine finger work.",
    "RHYTHM: no two shots in a row with the same shot size and camera; vary close-up, medium "
    "close-up and over the shoulder. The first shot already moves (someone turns, "
    "leans, walks in); the last holds a calm moment.",
]
# Only when the writer writes the lines itself (no finished script).
DIALOGUE_RULES = [
    "DIALOGUE THAT SOUNDS SPOKEN: short lines people really say, each one answering the line "
    "before it, with specific everyday details instead of explanations; a small laugh, a tease or "
    "a surprise every few lines when the mood allows; no lecture lines, no line that only repeats "
    "what the picture shows.",
]


def story_rules(language: str, scripted: bool, photo_cast: dict | None = None) -> str:
    """Hard rules added to the story request. The engine's own scene writer only
    sees a one-line beat, never the script, which is how the Ghar News film
    (2 Dec 2026) came out with new English lines instead of the Roman Urdu ones."""
    rules = []
    if scripted:
        rules.append("The IDEA is a finished script. Use its dialogue lines WORD FOR WORD, in the same "
                     "order, one line per shot, spoken by the same character. Do not rewrite, shorten, "
                     "merge, translate or add lines. Shots without a line are silent reactions or actions "
                     "from the script. Keep the script's framing: a line the script says is spoken to the "
                     "camera is a solo shot of the speaker; who is in a shot follows the script. Keep the "
                     "script's scenes as your scenes, one scene per script scene in the same order, even "
                     "if the shot plan above suggests fewer scenes.")
    if language:
        rules.append(f"Every line of dialogue is in {language}. Never write a line in any other language "
                     "(no English unless the script itself uses an English word).")
    else:
        rules.append("Write every line of dialogue in the same language and spelling as the IDEA. "
                     "Never translate it.")
    rules.append("At most one spoken line per shot, 10 words or fewer.")
    if photo_cast:
        who = ", ".join(f"{name} = id \"{cid}\"" for cid, name in photo_cast.items())
        rules.append(f"REAL PEOPLE FROM PHOTOS, already in the cast: {who}. Use exactly these ids for them in "
                     "the bible and in every shot; never add a second character for any of them, never give "
                     "them a new face, age, hair or gender (their look comes from their photos; describe only "
                     "clothes and expression).")
        # a MATCH_ACTION shot starts from the last frame of the shot before, so a face that
        # drifted once drifts on; a CUT starts from the person's clean picture (Anorexia reel, 4 Dec)
        rules.append("Set continuity to CUT whenever the camera angle or framing changes; use MATCH_ACTION "
                     "only when the same movement carries on from the same angle. Never put names, words or "
                     "logos on clothes, badges or props.")
    if not scripted:
        rules += DIALOGUE_RULES
    rules += PERFORMANCE_RULES
    rules += LOGIC_RULES
    return "\n\nSTORY RULES (these override anything above):\n- " + "\n- ".join(rules)


def reply_json(reply: str) -> dict:
    """The writer's JSON package, or {} when it cannot be read (the engine then reports why)."""
    i, j = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[i:j + 1]) if 0 <= i < j else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def photo_ids(reply: str, photo_cast: dict | None) -> str:
    """Point the story's own id for a person from a photo back to that person.

    A writer may call Ayesha "ayesha_khan" although the cast has "ayesha"; the new
    id would become a second, invented Ayesha without her photos. Any story character
    whose name (or first name) matches a photo person's name gets that person's id."""
    if not photo_cast:
        return reply
    chars = (reply_json(reply).get("bible") or {}).get("characters") or []
    by_name = {}
    for cid, name in photo_cast.items():
        by_name[name.lower()] = cid
        by_name.setdefault(name.lower().split()[0], cid)
    for c in chars if isinstance(chars, list) else []:
        if not isinstance(c, dict):
            continue
        old = str(c.get("id") or "")
        name = str(c.get("name") or old.replace("_", " ")).lower().strip()
        new = by_name.get(name) or by_name.get(name.split()[0] if name else "")
        if old and new and old != new and re.fullmatch(r"[A-Za-z0-9_\-]{1,48}", old):
            reply = re.sub(rf'"{re.escape(old)}"', f'"{new}"', reply)
            log.info("story id '%s' is the person from the photos: using '%s'", old, new)
    return reply


def register_new_cast(eng: Engine, pid: str, reply: str) -> list[str]:
    """Add the people and places the story invents to the engine's cast first.

    Once a project has a cast (your photo, a product), the engine keeps only that
    cast from the story and drops anyone new; every shot with the new person then
    fails ("character 'zara' not registered in Bible"), as the 3 Dec hug film did.
    Returns the ids added."""
    bible = reply_json(reply).get("bible") or {}
    if not isinstance(bible, dict):
        return []
    have = eng.bible(pid)
    known = have.get("characters") or {}
    chars = {k.lower() for k in known}
    for cid, rec in known.items():
        # a person added from a photo may still carry a one-word palette (made before 3 Dec)
        pal = list(rec.get("emotion_palette") or []) if isinstance(rec, dict) else []
        if cid != "product" and len(pal) < 3:
            eng.update_character(pid, cid, emotion_palette=sorted(set(pal) | set(eng.EMOTIONS)))
    places = {k.lower() for k in (have.get("locations") or {})}
    if not chars and not places:
        return []                        # an empty cast: the engine takes the story's own
    added = []
    for c in bible.get("characters") or []:
        cid = str(c.get("id") or "") if isinstance(c, dict) else ""
        if not cid or cid.lower() in chars or not re.fullmatch(r"[A-Za-z0-9_\-]{1,48}", cid):
            continue
        eng.create_character(pid, cid, str(c.get("name") or cid.replace("_", " ").title()),
                             str(c.get("body") or cid.replace("_", " ")),
                             tier=str(c.get("tier") or "supporting"),
                             emotions=sorted(set(eng.EMOTIONS) | {str(x) for x in c.get("emotion_palette") or []}),
                             outfit=str(c.get("outfit") or "everyday clothes"))
        added.append(cid)
    locs = bible.get("locations") or {}
    items = locs.items() if isinstance(locs, dict) else [(str(x.get("id") or ""), x) for x in locs if isinstance(x, dict)]
    for lid, loc in items:
        if not lid or lid.lower() in places or not isinstance(loc, dict) or not re.fullmatch(r"[A-Za-z0-9_\-]{1,48}", lid):
            continue
        eng.create_location(pid, lid, str(loc.get("descriptor") or lid.replace("_", " ")), str(loc.get("lighting") or ""))
        added.append(lid)
    if added:
        log.info("added to the cast from the story: %s", ", ".join(added))
    return added


def make_reviewer(s: config.Settings, author: str):
    """The writer that reviews `author`'s work. "auto" = Claude, the strongest
    writer on the user's plan, in a fresh request with a reviewer's brief, also
    for its own story. Measured 5 Dec 2026: a weak reviewer (Gemini Flash-Lite)
    invented "they stand in every clinic scene" against the script; a wrong
    review makes the film worse, so the reviewer must be the best model."""
    name = s.reviewer
    if name == "auto":
        name = "claude"
    if name in ("manual", "builtin"):
        return None
    try:
        return writers.make(name, s.claude_model, s.codex_model, s.writer_timeout_s, **s.ollama_kwargs())
    except Exception as e:  # noqa: BLE001 - no review then
        log.warning("no reviewer (%s): %s", name, e)
        return None


def step_story(eng: Engine, s: config.Settings, state: dict, workdir: Path) -> None:
    """Write the story. Films up to the engine's one-reply limit (60 shots) are
    written in ONE request that holds the script, the cast and the shot format,
    so the writer can copy the script's lines. Longer films use the engine's
    scene-by-scene writer."""
    pid = state["pid"]
    name = state["writer"]
    prompt = eng.architect_prompt(pid)
    if name == "builtin" or (prompt.get("kind", "full") != "full" and name != "manual"):
        log.info("story: long film (%s shots), engine writes it scene by scene", prompt.get("shot_count"))
        builtin_story(eng, pid)
        return
    if prompt.get("idea_warnings"):
        log.warning("idea names not in the cast: %s", ", ".join(prompt["idea_warnings"]))
    scripted = has_script(state.get("idea", ""))
    photo_cast = state.get("photo_cast") or {}
    base = prompt["prompt"]
    if s.prompt_checks:
        has_powers = not re.search(r"POWERS \+ LEVELS[^\n]*\n- none", base)
        base = promptcraft.trim_architect(base, has_powers)
    text = base + story_rules(state.get("language", ""), scripted, photo_cast)
    if s.prompt_checks:
        cast = eng.bible(pid).get("characters") or {}
        rule = promptcraft.lookalike_rule(promptcraft.lookalikes(
            {cid: (str((r or {}).get("name") or cid), str((r or {}).get("body") or "")) for cid, r in cast.items()}))
        if rule:
            log.warning("cast look-alikes: %s", rule)
            text += "\n- " + rule
        text += promptcraft.craft_block()
    (layout.story(workdir) / "story_prompt.txt").write_text(text, encoding="utf-8")
    log.info("story: %s shots in %s scenes, writer=%s, script=%s, language=%s",
             prompt.get("shot_count"), prompt.get("scene_count"), name, scripted,
             state.get("language") or "as written")

    writer = writers.make(name, s.claude_model, s.codex_model, s.writer_timeout_s, **s.ollama_kwargs())
    chars = eng.bible(pid).get("characters") or {}
    kinds = promptcraft.subject_kinds(chars, photo_cast)
    reviewer = make_reviewer(s, name) if s.review else None
    last_error = ""
    for attempt in (1, 2):
        reply = writer.write(text if attempt == 1 else text + writers.FIX_NOTE.format(error=last_error),
                             layout.story(workdir))
        (layout.story(workdir) / f"story_reply_{attempt}.txt").write_text(reply, encoding="utf-8")
        reply = photo_ids(reply, photo_cast)
        if s.prompt_checks:
            reply = promptcraft.polish_story(reply, writer, layout.story(workdir), scripted, s.prompt_rounds, kinds)
        if reviewer is not None and attempt == 1:
            jobs.reporter().stage("Reviewing the story (2 passes)", 0.04)
            reply = review.review_story(reply, reviewer, writer, layout.story(workdir), state, eng.project(pid),
                                        chars, kinds, scripted, s.review_rounds)
        try:
            register_new_cast(eng, pid, reply)
            res = eng.import_story(pid, reply)
            log.info("story imported: %s", {k: v.get("ok") for k, v in res.get("stages", {}).items()})
            return
        except EngineError as e:
            last_error = str(e)[:1500]
            log.warning("import attempt %d failed: %s", attempt, last_error)
    raise EngineError(f"story import failed twice; see {layout.story(workdir)}\\story_reply_2.txt")


def step_render(eng: Engine, s: config.Settings, state: dict, workdir: Path | None = None) -> dict:
    """Start (or resume) the director and wait until it finishes, pauses or stops.
    Returns the project record. Sends one 'looks stuck' notification when nothing
    changes for [auto] stall_min minutes (a hung engine job, as on 28 Nov)."""
    pid = state["pid"]
    status = eng.project(pid).get("status", "")
    if status in NEEDS_YOU:
        # running -Resume means "go on": it approves the step that is waiting
        log.info("approving the waiting step (%s) and continuing", eng.project(pid).get("stage"))
        eng.resume(pid)
    else:
        # always (re)start: after a crash or a closed window the stored status can
        # still say running/rendering with no thread behind it; the director's
        # start is idempotent and only reports "running" when a thread is alive
        eng.run(pid)
    last, changed_at, warned = "", time.monotonic(), False
    rep, most = jobs.reporter(), 0
    lost_since: float | None = None
    keeper = memory.Keeper(s.api_url)
    while True:
        try:
            keeper.tick()
        except Exception as e:  # noqa: BLE001 - freeing RAM must never stop a render
            log.debug("memory keeper: %s", e)
        try:
            p = eng.project(pid)
            eta = eng.eta(pid)
            try:
                take = eng.take_progress(pid)
            except EngineError:
                take = None
            take = take if isinstance(take, dict) else None
            lost_since = None
        except EngineError as e:
            # a busy engine (a long ffmpeg join, a model load) can miss a poll; give it
            # ENGINE_GRACE_MIN before calling the run lost
            lost_since = lost_since or time.monotonic()
            if time.monotonic() - lost_since > ENGINE_GRACE_MIN * 60:
                raise
            log.warning("engine did not answer (%s); asking again", str(e)[:160])
            time.sleep(min(s.poll_s, 30))
            continue
        status, stage = p.get("status", ""), p.get("stage", "")
        if status in FINISHED | NEEDS_YOU | STOPPED:
            return p
        line = f"{status}/{stage}: {eta.get('remaining')} shots left, ~{eta.get('eta_min')} min"
        inside = take_line(take)
        if inside:
            # the engine's count moves once per finished take; the take's own steps
            # move every few minutes, so they count as progress too
            line += f"; {inside}"
        left = eta.get("remaining")
        if isinstance(left, int):
            most = max(most, left)          # the first count seen is the whole film
            part = 0.0
            if take and take["total"] and most:
                part = min(len(take["shots"]), left) * take["done"] / take["total"]
            rep.stage(f"Rendering ({stage or status})",
                      0.10 + 0.80 * (1 - (left - part) / most) if most else None,
                      f"{left} shots left" + (f", {inside}" if inside else ""), force=False)
        if line != last:
            log.info(line)
            last, changed_at, warned = line, time.monotonic(), False
        elif not warned and s.stall_min and time.monotonic() - changed_at > s.stall_min * 60:
            warned = True
            log.warning("no progress for %d min (%s)", s.stall_min, line)
            tell(s, workdir, "Film looks stuck",
                 f"{state['title']}: no progress for {s.stall_min} min ({line}). "
                 "Restart the engine (close start.bat, start it again), then run -Resume.")
        time.sleep(s.poll_s)


ENGINE_GRACE_MIN = 10

STEP_NAMES = {"draft": "rough pass", "finish": "full-quality pass", "audio": "sound",
              "take": "joining", "assemble": "putting together"}


def take_line(take: dict | None) -> str:
    """'take s01_003-s01_004: step 6 of 9 (full-quality pass, link 2)' or ''."""
    if not take or not take.get("total"):
        return ""
    shots = take.get("shots") or []
    who = f"{shots[0]}-{shots[-1]}" if len(shots) > 1 else (shots[0] if shots else "")
    step = str(take.get("step") or "")
    words = STEP_NAMES.get(step.split("_")[0], step.replace("_", " "))
    link = re.search(r"_l(\d+)$", step)
    if link:
        words += f", link {link.group(1)}"
    n = min(int(take["done"]) + 1, int(take["total"]))
    return f"take {who}: step {n} of {take['total']} ({words})"


def tell(s: config.Settings, workdir: Path | None, title: str, body: str) -> None:
    notify.toast(title, body, workdir / "notifications.log" if workdir else None, s.notify)


def writer_chain(s: config.Settings) -> list[str]:
    """Main writer first, then the backups in order, each once."""
    out: list[str] = []
    for w in (s.writer, *s.fallback_writers):
        if w in BRIDGE_OFFSET and w not in out:
            out.append(w)
    return out


def alternate_writer(s: config.Settings, current: str) -> str | None:
    """The next writer in the chain that is installed (wrapping round to the main
    one, so a reset Claude limit is used again), or None when there is no other."""
    chain = writer_chain(s)
    if current not in chain or len(chain) < 2:
        return None
    i = chain.index(current)
    for w in chain[i + 1:] + chain[:i]:
        if writer_available(s, w):
            return w
    return None


def writer_available(s: config.Settings, w: str) -> bool:
    """Installed (CLI writers) or configured (Gemini needs its API key)."""
    if w == "gemini":
        return bool(writers.gemini_key(config.CONFIG_DIR))
    return bool(shutil.which(w))


def recover(eng: Engine, s: config.Settings, state: dict, workdir: Path, p: dict) -> bool:
    """A paused or failed run on autopilot: make the AI writer reachable again and
    continue. Returns False once the auto-retry budget is used up."""
    tries = int(state.get("auto_retries", 0))
    if tries >= s.max_retries:
        return False
    stage, why = p.get("stage", ""), str(p.get("error") or "")[:300]
    state["auto_retries"] = tries + 1
    save_state(workdir, state)
    writer_trouble = stage in ("prompts", "shots", "story") or p.get("status") == "error"
    if writer_trouble and tries >= 1:
        other = alternate_writer(s, state["writer"])
        if other:
            # alternate on every retry: whichever plan has quota left gets the work,
            # and a reset Claude limit is picked up again after a Codex stint
            log.warning("switching writer %s -> %s after repeated trouble", state["writer"], other)
            state["writer"] = other
            save_state(workdir, state)
    wait = 0 if tries == 0 else s.retry_wait_min
    log.warning("run paused at %s (%s). Auto-retry %d/%d in %d min", stage or p.get("status"),
                why or "no reason given", tries + 1, s.max_retries, wait)
    if tries == 0:
        tell(s, workdir, "Film paused, retrying by itself",
             f"{state['title']}: paused at {stage} ({why[:120]}). Nothing to do yet.")
    time.sleep(wait * 60)
    connect_writer(eng, s, state)          # restarts a closed bridge window
    if p.get("status") in NEEDS_YOU:
        eng.resume(pid := state["pid"])     # approve & continue (autopilot)
        log.info("approved %s and continued %s", stage, pid)
    return True


def person_people(eng: Engine, state: dict) -> dict:
    """{cid: {name, look, photos}} for the film's photo people, the look as the
    engine has it after the story (body plus outfit unless that only points at the photos)."""
    out = {}
    photos = state.get("person_photos") or {k: [v] for k, v in (state.get("cast_photos") or {}).items()}
    for cid, name in (state.get("photo_cast") or {}).items():
        try:
            ch = eng.character(state["pid"], cid)
        except EngineError:
            ch = {}
        outfit = str(ch.get("outfit") or "")
        look = str(ch.get("body") or "")
        if outfit and "reference photo" not in outfit.lower():
            look = f"{look}, {outfit}" if look else outfit
        out[cid] = {"name": name, "look": look, "photos": photos.get(cid) or []}
    return out


def make_plates(eng: Engine, s: config.Settings, state: dict, workdir: Path) -> None:
    """Close/medium/full plates of every photo person (kino.avatar); a failure
    only costs the plates, the film goes on with the photos."""
    people = person_people(eng, state)
    if not people:
        return
    try:
        writer = writers.make(state["writer"], s.claude_model, s.codex_model, s.writer_timeout_s,
                              **s.ollama_kwargs())
    except Exception as e:  # noqa: BLE001 - neutral poses then
        log.warning("no writer for the plate poses: %s", e)
        writer = None
    try:
        state["plates"] = avatar.ensure_plates(eng, state["pid"], workdir, people, writer,
                                               state.get("idea", ""), s.plate_min, s.plate_model,
                                               state.get("plates"))
    except Exception as e:  # noqa: BLE001 - plates are an improvement, never a blocker
        log.warning("plates not made: %s", e)
    save_state(workdir, state)


def retry_faces(eng: Engine, s: config.Settings, state: dict, workdir: Path) -> bool:
    """After the render: every shot's faces are checked person by person against
    their own pictures (kino.fixer), each failed shot gets its cause, its prompt is
    rewritten by the writer with the engine's full brief and a note of what went
    wrong, and it renders again. Up to [film] face_retries rounds. True when shots
    were queued and the render must run again."""
    done = int(state.get("face_rounds") or 0)
    if s.face_retries <= done:
        if done:
            report_faces(s, state, workdir)
        return False
    jobs.reporter().stage("Checking every face against the cast's own pictures", 0.88)
    try:
        writer = writers.make(state["writer"], s.claude_model, s.codex_model, s.writer_timeout_s,
                              **s.ollama_kwargs())
    except Exception as e:  # noqa: BLE001 - shots then render again with a new seed only
        log.warning("no writer for the shot fixes: %s", e)
        writer = None
    try:
        queued = fixer.fix_round(eng, state, writer, layout.work(workdir) / "fixes", s.face_pass, done + 1)
    except Exception as e:  # noqa: BLE001 - a broken check must not stop the film
        log.warning("face check failed, film goes on as it is: %s", e)
        return False
    if not queued:
        if state.get("face_systemic"):
            save_state(workdir, state)
            tell(s, workdir, "Faces drift in most shots",
                 f"{state['title']}: {state['face_systemic']}. Scores in work\\fixes.")
        return False
    state["face_rounds"] = done + 1
    state.setdefault("face_retried", []).append(queued)
    save_state(workdir, state)
    jobs.reporter().stage(f"Rendering {len(queued)} shot(s) again with fixed prompts", 0.89)
    return True


def keep_flagged(eng: Engine, s: config.Settings, state: dict, workdir: Path) -> None:
    """Shots the engine's QA left in "review" are approved before the film is
    joined: the engine joins passed shots only, so on autopilot a flagged shot
    (and its line of dialogue) silently fell out of the film. The fix rounds have
    had their go by now; what is still weak is named in a notification."""
    try:
        flagged = [str(r.get("shot_id")) for r in eng.shots(state["pid"]) if r.get("status") == "review"]
    except Exception as e:  # noqa: BLE001 - joining the film must not depend on this
        log.warning("flagged shots not checked: %s", e)
        return
    for sid in flagged:
        try:
            eng.approve_shot(state["pid"], sid)
        except EngineError as e:
            log.warning("%s not approved: %s", sid, e)
    if flagged:
        log.info("kept the engine-flagged shots in the film: %s", ", ".join(flagged))
        state["kept_flagged"] = flagged
        save_state(workdir, state)


def check_frames(eng: Engine, s: config.Settings, state: dict, workdir: Path) -> None:
    """The engine paused with every opening frame made: a vision model looks at
    each one and the failing ones are fixed and made again (kino.framecheck)."""
    rep = jobs.reporter()
    vision = framecheck.vision_client(writers.gemini_key(config.CONFIG_DIR)) if s.frame_check else None
    if vision is None:
        log.info("no vision model (Gemini key or Ollama qwen3-vl:8b): opening frames go on unchecked")
        return
    rep.stage(f"Looking at every opening frame ({vision.name})", 0.09)
    try:
        w = writers.make(state["writer"], s.claude_model, s.codex_model, s.writer_timeout_s, **s.ollama_kwargs())
    except Exception as e:  # noqa: BLE001 - frames can still be made again with new seeds
        log.warning("no writer for the frame fixes: %s", e)
        w = None
    try:
        pics = fixer.identity_pictures(eng, state, avatar.ENGINE_ROOT)
        res = framecheck.review(eng, vision, w, state, pics, layout.work(workdir) / "prompts",
                                layout.work(workdir) / "frames", s.frame_rounds)
        state.setdefault("frame_checks", []).append(res)
        save_state(workdir, state)
    except Exception as e:  # noqa: BLE001 - a broken check must not stop the film
        log.warning("frame check failed, the render goes on: %s", e)


def report_faces(s: config.Settings, state: dict, workdir: Path) -> None:
    """After the last round: tell the user which shots still lost a face."""
    last = layout.work(workdir) / "fixes" / f"face_check_r{state.get('face_rounds')}.json"
    try:
        data = json.loads(last.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    still = [sid for sid in state.get("face_retried", [[]])[-1] if data.get(sid, {}).get("cause", "ok") != "ok"]
    if still:
        tell(s, workdir, "Some faces still drift",
             f"{state['title']}: {', '.join(still)} still lost a face after {state.get('face_rounds')} fix "
             f"round(s). Scores in work\\fixes. Replace the shot by hand or cut it.")


def drive(eng: Engine, s: config.Settings, state: dict, workdir: Path, story_only: bool) -> int:
    state["driver_pid"] = os.getpid()      # the Studio shows "running" while this process lives
    layout.organize(workdir, state)        # an older film folder moves into story/raw/clips/final/work once
    save_state(workdir, state)
    rep = jobs.reporter()
    rep.set(folder=str(workdir), title=state.get("title") or workdir.name, film=workdir.name)
    if not reached(state, "story"):
        # [writer] story: an optional stronger writer just for the story and dialogue
        chosen = state.get("story_writer") or s.story_writer
        story_by = chosen if chosen in BRIDGE_OFFSET else state["writer"]
        rep.stage(f"Writing the story ({story_by})", 0.02)
        connect_writer(eng, s, {**state, "writer": story_by})
        step_story(eng, s, {**state, "writer": story_by}, workdir)
        state["stage"] = "story"
        save_state(workdir, state)
    if not reached(state, "assembled"):
        connect_writer(eng, s, state)      # shot prompts: the main writer
    if story_only:
        log.info("story is in. Check it at %s, then: .\\run.ps1 -Resume %s", s.api_url, workdir.name)
        return 0
    if not reached(state, "cast") and s.auto_cast:
        # portraits before the first shot: same faces in every shot
        rep.stage("Casting: a picture of each person and place", 0.06)
        cast = casting.ensure_cast_refs(eng, state["pid"], workdir, s.cast_model, s.cast_people)
        log.info("cast: made %s, kept %s, failed %s", cast["made"], cast["kept"], cast["failed"])
        if cast["failed"]:
            tell(s, workdir, "Casting incomplete",
                 f"{state['title']}: no picture for {', '.join(cast['failed'])}. They may look different shot to shot.")
        if s.plates and not state.get("no_plates"):
            rep.stage("Clean pictures of the real people (same face, film outfit)", 0.07)
            make_plates(eng, s, state, workdir)
        state.update(stage="cast", cast=cast)
        save_state(workdir, state)
        keep_series_cast(eng, state, workdir)
    if not reached(state, "assembled") and s.own_prompts and not state.get("prompts_written"):
        # every take's video prompts and opening image, written and checked here (kino.promptcraft)
        rep.stage("Writing and checking every shot prompt", 0.08)
        try:
            w = writers.make(state["writer"], s.claude_model, s.codex_model, s.writer_timeout_s, **s.ollama_kwargs())
            res = promptcraft.write_all(eng, w, state["pid"], layout.work(workdir) / "prompts", s.prompt_rounds,
                                        state.get("photo_cast"))
            state["prompts_written"] = {"saved": len(res["saved"]), "total": res["total"]}
            reviewer = make_reviewer(s, state["writer"]) if s.review and res["saved"] else None
            if reviewer is not None:
                rep.stage("Reviewing every shot prompt (2 passes)", 0.09)
                state["prompts_reviewed"] = review.review_prompts(
                    eng, reviewer, w, state, layout.work(workdir) / "prompts", state.get("photo_cast"),
                    s.review_rounds)
        except Exception as e:  # noqa: BLE001 - the engine writes the prompts itself then
            log.warning("shot prompts not written here (%s); the engine writes them", e)
            state["prompts_written"] = {"error": str(e)[:300]}
        save_state(workdir, state)
    if not reached(state, "assembled") and s.frame_check:
        try:
            eng.set_gate(state["pid"], "keyframes", "manual")   # opening frames are looked at before the render
        except EngineError as e:
            log.warning("keyframes gate not set (%s); frames are not checked", e)
    if not reached(state, "assembled"):
        state["stage"] = "rendering"
        save_state(workdir, state)
        rep.stage("Rendering", 0.10)
        while True:
            p = step_render(eng, s, state, workdir)
            status = p.get("status", "")
            if status == "gate_pending" and p.get("stage") == "keyframes":
                check_frames(eng, s, state, workdir)
                continue                        # step_render approves the gate and renders
            if status in FINISHED:
                if retry_faces(eng, s, state, workdir):
                    continue
                break
            # "stopped" is someone pressing Stop: respect it, don't restart
            if status != "stopped" and recover(eng, s, state, workdir, p):
                continue
            msg = (f"{state['title']}: {status} at {p.get('stage')} "
                   f"({str(p.get('error') or '')[:150]}). Open {s.api_url}, then: .\\run.ps1 -Resume {workdir.name}")
            log.error(msg)
            tell(s, workdir, "Film needs you", msg)
            return 3 if status in NEEDS_YOU else 2
        keep_flagged(eng, s, state, workdir)
        rep.stage("Joining the shots into the film", 0.91)
        master = eng.assemble(state["pid"], safe_title(state["title"]))
        state.update(stage="assembled", master=master, auto_retries=0)
        save_state(workdir, state)
    log.info("film: %s", state.get("master"))
    keep_outputs(eng, state, workdir)
    if s.tight_cuts and state.get("master") and not state.get("tight"):
        rep.stage("Fast cut and subtitles", 0.94)
        make_tight(eng, s, state, workdir)
    best = state.get("tight") or state.get("master")
    mode = state.get("shorts_mode") or s.shorts_mode       # per film (preset or -ShortsMode), else settings
    mode = "" if mode == "off" else mode
    if mode and best and not state.get("shorts"):
        rep.stage("Vertical copy", 0.98)
        try:
            state["shorts"] = str(shorts.make(Path(best), mode,
                                              layout.final(workdir) / f"{Path(best).stem}_shorts.mp4"))
            save_state(workdir, state)
            log.info("shorts: %s", state["shorts"])
        except shorts.ShortsError as e:
            log.warning("shorts copy failed (the film itself is fine): %s", e)
    if state.get("extras"):
        rep.stage("Extras: banners, subtitles, caption", 0.99)
        finish_extras(eng, s, state, workdir)
    if state.get("series"):
        try:
            series.update(state["series"], lambda d: series.mark(d, int(state.get("episode") or 0), status="done",
                                                                 film=workdir.name, video=str(best or "")))
        except (series.SeriesError, OSError) as e:
            log.warning("series record not updated: %s", e)
    best_out = str(state.get("shorts") or state.get("tight") or state.get("master") or "")
    best_out = ((state.get("posts") or {}).get(best_out) or {}).get("out") or best_out
    rep.set(output=best_out)
    tell(s, workdir, "Film ready", f"{state['title']}: {best_out}")
    return 0


def keep_series_cast(eng: Engine, state: dict, workdir: Path) -> None:
    """An episode's new people and places (and their pictures) join the series cast."""
    if not state.get("series"):
        return
    try:
        bible = (eng.project(state["pid"]).get("story") or {}).get("bible") or {}
        got: list[str] = []
        series.update(state["series"], lambda d: got.extend(
            series.harvest_cast(d, bible, workdir, photos=state.get("cast_photos"))))
        if got:
            log.info("series cast now has pictures for: %s", ", ".join(got))
    except (EngineError, series.SeriesError, OSError) as e:
        log.warning("series cast not updated (the episode is fine): %s", e)


def shot_rows(eng: Engine, pid: str) -> list[dict]:
    """The project's finished shots that have a clip, in story order."""
    rows = [r for r in eng.shots(pid) if r.get("status") in ("passed", "review")
            and (r.get("final_path") or r.get("video_path"))]
    rows.sort(key=lambda r: str(r.get("shot_id")))
    return rows


def shot_clips(eng: Engine, pid: str) -> list[Path]:
    """The project's finished shot clips in story order."""
    return [Path(str(r.get("final_path") or r.get("video_path"))) for r in shot_rows(eng, pid)]


def shot_line(row: dict) -> str:
    """What the script says in this shot, as written (quotes trimmed)."""
    said = [d for d in ((row.get("json") or {}).get("dialogue") or []) if isinstance(d, dict) and d.get("line")]
    return " ".join(str(d["line"]).strip().strip('"“”') for d in said).strip()


def keep_outputs(eng: Engine, state: dict, workdir: Path) -> None:
    """The finished film into final\\ and every shot clip into clips\\ (hard links,
    so nothing is stored twice). Never fatal."""
    try:
        # refreshed every time (hard links cost nothing): a shot rendered again and a
        # film joined again must not leave the old ones in final\ and clips\
        master = Path(str(state.get("master") or ""))
        if master.is_file():
            state["film"] = str(layout.link_or_copy(master, layout.final(workdir) / master.name))
        state["clips_kept"] = layout.keep_clips(workdir, eng.shots(state["pid"]))
        save_state(workdir, state)
    except (EngineError, OSError, TypeError, ValueError) as e:
        log.warning("film copy or clips not kept in the film folder (the film is fine): %s", e)


def make_tight(eng: Engine, s: config.Settings, state: dict, workdir: Path) -> None:
    """Fast-cut edit: every clip trimmed to its spoken moment, plus captions.
    Never fatal: the normal film is already saved."""
    try:
        from . import tighten
        rows = shot_rows(eng, state["pid"])
        clips = [Path(str(r.get("final_path") or r.get("video_path"))) for r in rows]
        texts = [shot_line(r) for r in rows]
        out = layout.final(workdir) / f"{safe_title(state['title']).replace(' ', '_')}_tight.mp4"
        res = tighten.tighten(clips, out, tighten.Transcriber(language=s.speech_lang),
                              silent_max=s.tight_silent_max, texts=texts if any(texts) else None,
                              windows_file=layout.work(workdir) / TIGHT_WINDOWS)
        write_labels(rows, Path(res["video"]), layout.work(workdir) / TIGHT_WINDOWS, state)
        state.update(tight=res["video"], captions=res["srt"],
                     captions_from="script" if any(texts) else "speech")
        save_state(workdir, state)
        log.info("tight cut: %s (%.0f s, captions %s)", res["video"], res["seconds"], res["srt"])
    except Exception as e:  # noqa: BLE001 - optional post step
        log.warning("tight cut skipped (the film itself is fine): %s", e)


TIGHT_WINDOWS = "tight_windows.json"


def write_labels(rows: list[dict], tight: Path, windows_file: Path, state: dict) -> Path | None:
    """<fast cut>.labels.srt: each scene's \"Screen text\" from the script, shown while
    that scene's shots play in the fast cut. Shots are matched to the script's scenes
    by number (s03_002 is scene 3). Never fatal."""
    labels = (state.get("extras") or {}).get("labels") or {}
    if not labels or not windows_file.is_file():
        return None
    from . import tighten
    try:
        kept = [r for r in rows if Path(str(r.get("final_path") or r.get("video_path"))).is_file()]
        windows = tighten.load_windows(windows_file)
        if len(windows) != len(kept):
            log.warning("scene labels left out: %d clips in the cut, %d shots", len(windows), len(kept))
            return None
        scenes = script_scenes(kept, state.get("idea", ""))
        if scenes is None:
            # no line matched the script: fall back to the engine's scene numbers
            scenes = [scene_no(str(r.get("shot_id") or "")) for r in kept]
            log.warning("scene labels placed by the engine's scene numbers (no script line matched)")
        out = tight.with_name(tight.stem + ".labels.srt")
        out.write_text(tighten.labels_srt(windows, [labels.get(str(n), "") for n in scenes]), encoding="utf-8")
        return out
    except (OSError, ValueError, KeyError) as e:
        log.warning("scene labels not written: %s", e)
        return None


def _norm_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(text or "").lower())


def script_scenes(rows: list[dict], script: str) -> list[int] | None:
    """The script's scene number for each shot, found by its spoken line. The engine
    may merge scenes (Behind the Silence: the script's 9 scenes became 2), so its
    shot ids say nothing about the script's scenes; the lines do. A shot without a
    line belongs to the scene of the shot before it. None when no line matched."""
    owner: dict[tuple, int] = {}
    scene = 1
    for line in (script or "").splitlines():
        m = re.match(r"^\s*#*\s*scene\s+(\d+)\b", line, re.I)
        if m:
            scene = int(m.group(1))
            continue
        for q in re.findall(r'"([^"]+)"', line):
            w = _norm_words(q)
            if w:
                owner.setdefault(tuple(w[:4]), scene)
    out: list[int | None] = []
    cur, hits = None, 0
    for r in rows:
        w = _norm_words(shot_line(r))
        found = owner.get(tuple(w[:4])) if w else None
        if found is not None:
            cur, hits = found, hits + 1
        out.append(cur)
    if not hits:
        return None
    first = next(x for x in out if x is not None)
    return [x if x is not None else first for x in out]


def scene_no(shot_id: str) -> int:
    m = re.match(r"s(\d+)_", shot_id)
    return int(m.group(1)) if m else 0


def script_captions(eng: Engine, s: config.Settings, state: dict, workdir: Path) -> bool:
    """Rewrite the fast cut's .srt with the script's own lines. Fast cuts made before
    3 Dec 2026 have Whisper's words, which spell Urdu in Hindi letters. Uses the saved
    trims when there are any, else listens to the clips again (CPU, a few minutes).
    Returns True when the captions now come from the script."""
    if state.get("captions_from") == "script":
        return True
    tight, srt = state.get("tight"), state.get("captions")
    if not tight or not Path(tight).is_file():
        return False
    try:
        from . import tighten
        rows = shot_rows(eng, state["pid"])
        texts = [shot_line(r) for r in rows]
        if not any(texts):
            return False                      # no script lines: Whisper's words are all there is
        saved = layout.work(workdir) / TIGHT_WINDOWS
        if saved.is_file():
            windows = tighten.load_windows(saved)
        else:
            log.info("listening to %d clips again to time the script's lines (CPU, a few minutes)", len(rows))
            tr = tighten.Transcriber(language=s.speech_lang)
            windows = []
            for r in rows:
                clip = Path(str(r.get("final_path") or r.get("video_path")))
                if clip.is_file():
                    windows.append(tighten.choose_window(tr.words(clip), tighten._probe_duration(clip),
                                                         silent_max=s.tight_silent_max))
            texts = [t for r, t in zip(rows, texts)
                     if Path(str(r.get("final_path") or r.get("video_path"))).is_file()]
            tighten.save_windows(windows, saved)
        if len(windows) != len(texts):
            log.warning("captions kept as they are: %d clips in the fast cut, %d in the engine now",
                        len(windows), len(texts))
            return False
        out = Path(srt) if srt else Path(tight).with_suffix(".srt")
        out.write_text(tighten.srt_for(windows, texts=texts), encoding="utf-8")
        state.update(captions=str(out), captions_from="script")
        save_state(workdir, state)
        log.info("captions now use the script's lines: %s", out)
        return True
    except Exception as e:  # noqa: BLE001 - optional post step
        log.warning("captions not rewritten from the script (%s); subtitles keep Whisper's words", e)
        return False


def extras_args(p: argparse.ArgumentParser) -> None:
    """Flags for what goes around and on the finished videos (kino.extras)."""
    from .extras import CORNERS, ENDCARDS, MUSIC_LEVELS, SIDE_SIZES, SUBTITLE_STYLES
    g = p.add_argument_group("extras (added to copies named <video>_post.mp4; the film itself is untouched)")
    g.add_argument("--intro", type=Path, help="picture or short clip shown before the film")
    g.add_argument("--intro-s", type=float, help="seconds to show it (1-15, default 3)")
    g.add_argument("--outro", type=Path, help="picture or short clip shown after the film, e.g. an end banner")
    g.add_argument("--outro-s", type=float, help="seconds to show it (1-15, default 4)")
    g.add_argument("--side", type=Path, help="picture shown small with a white frame in a corner the whole "
                   "time (the thumbnail look: an expert, a product, your face)")
    g.add_argument("--side-pos", choices=list(CORNERS), help="its corner (default bottom-right)")
    g.add_argument("--side-size", choices=list(SIDE_SIZES), help="small, medium (default) or large")
    g.add_argument("--logo", type=Path, help="watermark: a small picture in a corner the whole time, no frame")
    g.add_argument("--logo-pos", choices=list(CORNERS), help="the watermark's corner (default top-right)")
    g.add_argument("--watermark", dest="brand", help='small brand text in the watermark corner, e.g. "@MyChannel"')
    g.add_argument("--logo-opacity", type=int, help="how visible the watermark is, 20-100 %% (default 100)")
    g.add_argument("--channel-icon", type=Path, help="your channel icon: pops in at the end, round, "
                   "with a Subscribe button (the end card)")
    g.add_argument("--channel-name", help="channel name shown under the icon")
    g.add_argument("--endcard", choices=list(ENDCARDS), help="center (default, over a dimmed picture) or corner")
    g.add_argument("--endcard-s", type=float, help="seconds of the end card (2-10, default 4)")
    g.add_argument("--subscribe-text", help='button text (default "Subscribe"; "" for no button)')
    g.add_argument("--subtitle-style", choices=list(SUBTITLE_STYLES),
                   help="classic, or pop: each word lights up as it is said")
    g.add_argument("--polish", action=argparse.BooleanOptionalAction, default=None,
                   help="a touch more contrast, colour and sharpness")
    g.add_argument("--clean-voice", action=argparse.BooleanOptionalAction, default=None,
                   help="take out rumble and hiss, even out the speech")
    g.add_argument("--subtitles", action=argparse.BooleanOptionalAction, default=None,
                   help="burn the spoken lines into the picture (the script's words)")
    g.add_argument("--caption", help="one line of text on screen the whole time (a credit, a handle)")
    g.add_argument("--caption-pos", choices=["top", "bottom"])
    g.add_argument("--hook", help='big words in the first seconds, e.g. "Wait for the end!"')
    g.add_argument("--hook-s", type=float, help="seconds to show the hook (1-10, default 3)")
    g.add_argument("--cta", help='words over the last seconds of the film, e.g. "Follow for part 2"')
    g.add_argument("--cta-s", type=float, help="seconds to show them (1-10, default 3)")
    g.add_argument("--progress", action=argparse.BooleanOptionalAction, default=None,
                   help="a thin bar along the bottom that fills as the video plays")
    g.add_argument("--music", type=Path, help="a music track under the film (mp3, wav, m4a...), quieter when people speak")
    g.add_argument("--music-level", choices=list(MUSIC_LEVELS), help="low (default), medium or high")
    g.add_argument("--loudness", action=argparse.BooleanOptionalAction, default=None,
                   help="bring the copy to YouTube's loudness, -14 LUFS (on by default)")
    g.add_argument("--cover", choices=["frame", "picture", "none"],
                   help="make cover pictures to upload as the thumbnail: from the best frame or from --cover-pic")
    g.add_argument("--cover-pic", type=Path, help="picture for the cover")
    g.add_argument("--cover-text", help="big words on the cover (3-5 words work best)")
    g.add_argument("--posting", action=argparse.BooleanOptionalAction, default=None,
                   help="have the writer make a title, description and hashtags (<title>_posting.txt)")
    g.add_argument("--drop", nargs="+", default=[],
                   choices=["intro", "outro", "side", "logo", "caption", "hook", "cta", "music", "cover_pic",
                            "cover_text", "brand", "channel_icon", "channel_name"],
                   help="remove one extra set before, keep the others (brand = the watermark text)")


EXTRA_KEYS = ("intro", "intro_s", "outro", "outro_s", "subtitles", "caption", "caption_pos", "logo", "logo_pos",
              "side", "side_pos", "side_size", "hook", "hook_s", "cta", "cta_s", "progress", "music", "music_level",
              "loudness", "cover", "cover_pic", "cover_text", "posting", "brand", "logo_opacity", "channel_icon",
              "channel_name", "endcard", "endcard_s", "subscribe_text", "subtitle_style", "polish", "clean_voice",
              "labels")


def extras_from_args(a: argparse.Namespace, keep_dir: Path, current: dict | None) -> dict | None:
    """The film's extras after these flags: None when no extras flag was given (keep
    what the film has). Pictures and music are copied into raw\\extras\\ so the film
    keeps them. Exits with a clear message when a file is missing or a value is out of range."""
    from . import extras
    given = {k: getattr(a, k, None) for k in EXTRA_KEYS}
    given = {k: v for k, v in given.items() if v is not None}
    if given.get("cover") == "none":
        given["cover"] = ""
    drop = list(getattr(a, "drop", None) or [])
    if getattr(a, "clear", False):
        current = {}
    if not given and not drop:
        return current if getattr(a, "clear", False) else None
    merged = {**(current or {}), **{k: (str(v) if isinstance(v, Path) else v) for k, v in given.items()}}
    for k in drop:
        merged[k] = ""
    if merged.get("cover_pic") and not merged.get("cover") and "cover" not in given:
        merged["cover"] = "picture"           # a cover picture given means: use it
    return keep_extras(merged, keep_dir)


def keep_extras(d: dict, keep_dir: Path) -> dict:
    """Check extras and copy their files into keep_dir; exits with a clear message."""
    from . import extras
    try:
        return extras.keep_files(extras.Extras.from_dict(d), keep_dir).to_dict()
    except (extras.ExtrasError, OSError, TypeError, ValueError) as e:
        raise SystemExit(f"extras: {e}") from e


def extras_dir(workdir: Path) -> Path:
    """raw/extras of a film, not created until a file goes in."""
    return workdir / layout.RAW / "extras"


def series_film_extras(a: argparse.Namespace, workdir: Path, show: dict | None,
                       kit: dict | None = None) -> dict:
    """A film's extras: the brand kit (watermark, end card...), the series' own on top
    (every episode gets the same banner, side picture, music...), then this film's flags."""
    from . import extras
    base = brand.overlay(kit, (show or {}).get("extras"))
    mine = extras_from_args(a, extras_dir(workdir), base or None)
    if mine is not None:
        return mine
    if not base:
        return {}
    try:
        return extras.keep_files(extras.Extras.from_dict(base), layout.extras(workdir)).to_dict()
    except (extras.ExtrasError, OSError, TypeError, ValueError) as e:
        log.warning("the brand kit / series extras are not used for this film: %s", e)
        return {}


def cmd_brand(a: argparse.Namespace, s: config.Settings) -> int:
    """Brand kits: list, show, set (create or change), default, remove."""
    try:
        if a.brand_cmd == "list":
            ks = brand.kits()
            for k in ks:
                print(f"{'*' if k['default'] else ' '} {k['name']}  ({k['slug']})")
            print("* = the default: new videos get it unless they pick another kit or none." if ks else
                  "No brand kits yet: kino brand set \"My channel\" --logo logo.png --watermark @me")
            return 0
        if a.brand_cmd == "show":
            print(json.dumps(brand.get(a.name), indent=2, ensure_ascii=False))
            return 0
        if a.brand_cmd == "remove":
            print(f"moved to {brand.remove(a.name)} (nothing deleted)")
            return 0
        if a.brand_cmd == "default":
            brand.set_default(a.name)
            print("no default kit: videos get a kit only when you pick one" if a.name == brand.NONE
                  else f"default kit: {a.name}")
            return 0
        slug = brand.slug_of(a.name)                     # set
        try:
            current = brand.get(slug)["extras"]
        except brand.BrandError:
            current = {}
        new = extras_from_args(a, brand.folder(slug), current)
        kit = brand.save(slug, new if new is not None else current, title=a.rename or a.name)
        if a.default is not None:
            brand.set_default(slug if a.default else brand.NONE)
            kit["default"] = a.default
        print(json.dumps(kit, indent=2, ensure_ascii=False))
        return 0
    except brand.BrandError as e:
        log.error("%s", e)
        return 1


def extras_framing(d: dict | None) -> str:
    """The note for the writers about what goes on top of this film (see extras.framing_note)."""
    from . import extras
    try:
        return extras.framing_note(extras.Extras.from_dict(d)) if d else ""
    except (extras.ExtrasError, TypeError, ValueError):
        return ""


def film_kit(a: argparse.Namespace, show: dict | None) -> tuple[str, dict]:
    """The brand kit a new film uses: its flag, else the series' kit, else the default."""
    choice = getattr(a, "brand_kit", None)
    if getattr(a, "no_brand_kit", False):
        choice = brand.NONE
    if choice is None and show:
        choice = show.get("brand_kit") or None
    try:
        return brand.resolve(choice)
    except brand.BrandError as e:
        raise SystemExit(f"brand kit: {e}") from e


def finish_extras(eng: Engine | None, s: config.Settings, state: dict, workdir: Path) -> list[str]:
    """Posting copies, covers and posting text with the film's extras. Never fatal;
    returns notes for the user."""
    from . import extras
    if not state.get("extras"):
        return []
    notes: list[str] = []
    ex = state["extras"] or {}
    no_subs = False
    if ex.get("subtitles"):
        ok = eng is not None and script_captions(eng, s, state, workdir)
        if not ok and state.get("captions_from") != "speech":
            # an older fast cut with Whisper's words (Urdu in Hindi letters): better none than wrong ones
            no_subs = bool(state.get("tight"))
            if no_subs:
                notes.append("subtitles left out: the script's lines could not be read (is the engine on?); "
                             "run Extras again with the engine on")
    rep = jobs.reporter()
    extras.package_film(state, notes, no_subtitles=no_subs,
                        progress=lambda i, n, name: rep.step(f"Extras on {name}", i, n, 0.15, 0.85))
    if ex.get("posting"):
        rep.stage("Posting text (title, description, hashtags)", 0.9)
        make_posting(s, state, workdir, notes)
    save_state(workdir, state)
    for n in notes:
        log.warning("%s", n)
    return notes


def make_posting(s: config.Settings, state: dict, workdir: Path, notes: list[str]) -> None:
    """<title>_posting.txt in final\\: a title, description and hashtags from the writer.
    Made once; delete the file (or run with --posting again after deleting) to get a new one."""
    from . import extras
    out = layout.final(workdir) / f"{safe_title(state.get('title') or workdir.name).replace(' ', '_')}_posting.txt"
    if out.is_file():
        state["posting"] = str(out)
        return
    name = state.get("story_writer") or s.story_writer or state.get("writer") or s.writer
    try:
        writer = writers.make(name, s.claude_model, s.codex_model, s.writer_timeout_s, **s.ollama_kwargs())
        reply = writer.write(extras.posting_prompt(state, (state.get("extras") or {}).get("caption", "")),
                             layout.work(workdir))
        out.write_text(extras.posting_text(extras.parse_posting(reply)), encoding="utf-8")
        state["posting"] = str(out)
        log.info("posting text: %s", out)
    except (writers.WriterError, extras.ExtrasError, OSError, ValueError) as e:
        notes.append(f"posting text not made ({name}): {e}")


# ---- commands --------------------------------------------------------------
def apply_preset(a: argparse.Namespace, s: config.Settings) -> str:
    """Fill genre/tone/duration from the preset where the command line left them
    empty, and return the style notes to use (preset style wins over [film] style)."""
    if not a.preset:
        return s.style
    p = s.presets.get(a.preset)
    if p is None:
        raise SystemExit(f"unknown preset '{a.preset}'. Have: {', '.join(sorted(s.presets)) or 'none'}")
    a.genre = a.genre or str(p.get("genre", ""))
    a.tone = a.tone or str(p.get("tone", ""))
    a.duration = a.duration or int(p.get("duration_s", 0) or 0)
    if p.get("look"):
        a.look = str(p["look"])          # e.g. a 3D cartoon preset replaces the live-action look
    if p.get("shorts") and not getattr(a, "shorts_mode", ""):
        a.shorts_mode = str(p["shorts"])
    return str(p.get("style", s.style))


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def check_images(paths: list[Path]) -> list[Path]:
    """Real image files only, in a format the engine takes, under its 25 MB limit."""
    out = []
    files: list[Path] = []
    for p in map(Path, paths):            # a folder means every picture in it
        files += sorted(x for x in p.iterdir() if x.suffix.lower() in IMAGE_EXTS) if p.is_dir() else [p]
    for p in files:
        if not p.is_file():
            raise SystemExit(f"image not found: {p}")
        if p.suffix.lower() not in IMAGE_EXTS:
            raise SystemExit(f"{p.name}: use png, jpg, jpeg or webp")
        if p.stat().st_size > 25 * 1024 * 1024:
            raise SystemExit(f"{p.name} is over 25 MB")
        out.append(p)
    return out


def add_product(eng: Engine, pid: str, name: str, images: list[Path]) -> None:
    """The product joins the cast as id 'product' with its photos as references,
    before the story is written, so the writer puts it in the shots and the
    renderer shows the real product."""
    eng.create_character(pid, "product", name,
                         f"{name}, exactly as in the reference photos: same shape, colours, label and logo",
                         tier="main")
    refs = eng.upload_character_refs(pid, "product", images)
    log.info("product '%s' added to the cast with %d photo(s)", name, len(refs))


def cast_id(name: str, fallback: str) -> str:
    """An engine-safe id from a display name ("Abuzar Khan" -> "abuzar_khan")."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or fallback


def add_person(eng: Engine, pid: str, name: str, desc: str, images: list[Path], fallback: str = "presenter") -> str:
    """A real person (your avatar, a presenter) joins the cast with their photos as
    references, before the story is written. Casting keeps these photos and does
    not draw a new face. Returns the cast id."""
    cid = cast_id(name, fallback)
    # the clothes come from the look, not from the photos: a second photo in another
    # outfit (Mehwish's purple shawl) otherwise dresses the person in it (kino.looks)
    body, outfit = looks.split_look(avatar.fixed_look(desc))
    body = body or f"{name}, exactly as in the reference photos: same face, hair, skin and build"
    try:
        eng.create_character(pid, cid, name, body, tier="main", outfit=outfit or "as in the reference photos")
    except EngineError as e:
        if "already exists" not in str(e):
            raise
        # a series episode already brought this person in (series.seed_cast): keep the
        # record, give it this look and these photos. The engine uses a person's first
        # picture, so the series' earlier picture still leads.
        eng.update_character(pid, cid, body=body, tier="main", **({"outfit": outfit} if outfit else {}))
        log.info("person '%s' (%s) is already in the series cast: photos added to it", name, cid)
    refs = eng.upload_character_refs(pid, cid, images)
    log.info("person '%s' (%s) added to the cast with %d photo(s)", name, cid, len(refs))
    return cid


def add_place(eng: Engine, pid: str, name: str, desc: str, images: list[Path]) -> str:
    """Your scenery photo becomes a location; every shot set there uses it as the
    background reference. Returns the location id."""
    lid = cast_id(name, "my_place")
    eng.create_location(pid, lid, desc or f"{name}, exactly as in the reference photos")
    refs = eng.upload_location_refs(pid, lid, images)
    log.info("place '%s' (%s) added with %d photo(s)", name, lid, len(refs))
    return lid


def script_look(text: str, name: str) -> str:
    """The script's own line for a person in its Characters list ("- Ayesha (28),
    psychologist, white coat"), or "". With two or three photo people the engine tells
    them apart by these words (Kinoloom's opening frames put "The people: ..." in the
    picture prompt), so a person with no look note would be just a name."""
    m = re.search(r"characters?\s*:\s*\n(.*?)(?:\n\s*\n|\Z)", text or "", re.I | re.S)
    for line in (m.group(1) if m else "").splitlines():
        hit = re.match(rf"\s*[-*•]?\s*{re.escape(name)}\b\s*(.*)$", line, re.I)
        if hit:
            rest = hit.group(1).strip().lstrip(":-–,").strip()
            return f"{name} {rest}".strip()[:200] if rest else ""
    return ""


MAX_PEOPLE = 3            # people with photos in one film (the video model handles 3 in a shot)


def collect_people(a: argparse.Namespace) -> list[tuple[str, str, list[Path]]]:
    """(name, look note, photos) of every real person given with photos: --person-image
    (one person, the old way) and --cast-person NAME FILE... (repeatable). Exits on a
    missing name or photo, on two people with the same name, or on more than 3."""
    looks = {}
    for item in getattr(a, "cast_look", None) or []:
        name, sep, look = str(item).partition("=")
        if not sep:
            raise SystemExit(f'--cast-look: write NAME=look, e.g. "Ayesha=woman of 25, white lab coat" (got {item})')
        looks[name.strip().lower()] = look.strip()
    people = []
    if getattr(a, "person_image", None):
        name = (getattr(a, "person_name", "") or "the main person").strip()
        people.append((name, getattr(a, "person_desc", "") or looks.get(name.lower(), ""), list(a.person_image)))
    for item in getattr(a, "cast_person", None) or []:
        name, files = str(item[0]).strip(), item[1:]
        if not name or not files:
            raise SystemExit("--cast-person: give the name, then the photos: --cast-person Ayesha ayesha1.jpg ayesha2.jpg")
        people.append((name, looks.get(name.lower(), ""), check_images([Path(f) for f in files])))
    if len(people) > MAX_PEOPLE:
        raise SystemExit(f"at most {MAX_PEOPLE} people with photos in one film (the video model keeps up to 3 "
                         "people in a shot)")
    ids = [cast_id(n, f"person_{i + 1}") for i, (n, _, _) in enumerate(people)]
    if len(set(ids)) != len(ids):
        raise SystemExit("two people with photos have the same name; give each a different name")
    return people


def photo_notes(person: str | list[str], place: str, item: str = "") -> str:
    """Lines added to the idea so the writer builds the film around the uploads.
    They only say who and what is in the film; what happens (talking, silence,
    action) is left to the idea."""
    notes = []
    names = [person] if isinstance(person, str) else list(person)
    names = [n for n in names if n]
    if len(names) == 1:
        notes.append(f"{names[0]} (from the uploaded photos) is the main person on screen.")
    elif names:
        notes.append(f"{', '.join(names[:-1])} and {names[-1]} are real people from the uploaded photos (one set "
                     "of photos each). They are the people on screen and keep exactly the faces in their photos; "
                     "call them by these names.")
    if place:
        notes.append(f"Set the film at {place} (from the uploaded photos).")
    if item:
        notes.append(f"{item} (from the uploaded photos) appears in the film exactly as photographed.")
    return " ".join(notes)


def read_idea(a: argparse.Namespace) -> str:
    """The idea from the command line, or a whole script from a text file."""
    if a.idea_file:
        p = Path(a.idea_file)
        if not p.is_file():
            raise SystemExit(f"idea file not found: {p}")
        text = p.read_text(encoding="utf-8-sig").strip()
        if not text:
            raise SystemExit(f"idea file is empty: {p}")
        return text
    if not a.idea:
        raise SystemExit("give an idea, or -IdeaFile with a script")
    return a.idea


def spoken_note(language: str) -> str:
    """Tone words that tell the shot-prompt writer which language people speak.
    Roman Urdu is a spelling, not a language: it is spoken as Urdu."""
    if not language:
        return ""
    spoken = re.sub(r"(?i)^roman\s+", "", language).strip() or language
    return (f"all dialogue spoken aloud in {spoken}, quoted exactly as written, never translated; "
            "only the person speaking moves their lips, everyone else listens with their mouth closed")


def tier_models(base: dict, closeup: str) -> dict:
    """Per-tier models with this film's close-up choice: a model id, or "same"
    (close-ups use the normal-shot model)."""
    models = dict(base or {})
    if closeup == "same":
        models.pop("hero", None)
    elif closeup:
        models["hero"] = closeup
    return models


def series_episode(a: argparse.Namespace, s: config.Settings) -> tuple[dict, int] | None:
    """For --series: fill in the episode's idea, title, length, language and style
    from the series, and return (series, episode number)."""
    if not getattr(a, "series", ""):
        return None
    try:
        data = series.load(a.series)
    except series.SeriesError as e:
        raise SystemExit(str(e)) from e
    n = int(getattr(a, "episode", 0) or 0) or series.next_number(data, s.projects_dir)
    notes = read_idea(a) if (a.idea or a.idea_file) else ""
    a.idea, a.idea_file = series.episode_idea(data, n, notes), None
    a.title = a.title or series.episode_title(data, n)
    a.duration = a.duration or int(data.get("episode_s") or series.EPISODE_S)
    a.language = getattr(a, "language", "") or data.get("language") or ""
    a.preset = a.preset or data.get("preset") or ""
    log.info("series %s, episode %d", data["title"], n)
    return data, n


def cmd_new(a: argparse.Namespace, s: config.Settings) -> int:
    show = series_episode(a, s)
    a.idea = read_idea(a)
    from . import extras
    a.idea, in_script = extras.script_extras(a.idea)    # "Subtitles: on", "Caption: ..." lines
    for k, v in in_script.items():
        if getattr(a, k, None) is None:                  # a flag or the Studio box wins
            setattr(a, k, v)
    if in_script:
        log.info("extras from the script: %s", in_script)
    if not a.idea.strip():
        raise SystemExit("the script has only settings lines; add what should happen")
    a.product_image = check_images(a.product_image or [])
    a.person_image = check_images(getattr(a, "person_image", None) or [])
    # a look note adds to the script's description; it used to replace it (Mehwish's
    # "thin metal-rimmed glasses" left her with no age, hair or clothes)
    people = [(n, looks.merge_look(script_look(a.idea, n), d), imgs) for n, d, imgs in collect_people(a)]
    a.place_image = check_images(getattr(a, "place_image", None) or [])
    item_mode = getattr(a, "item_mode", "") or "ad"
    if a.product_image and item_mode == "ad" and not a.preset and "ad" in s.presets:
        a.preset = "ad"   # product photos without a preset: make it an ad
    style = apply_preset(a, s)
    # a script's first line is usually "Title: ..."; keep only the name
    title = a.title or re.sub(r"^\s*title\s*:\s*", "", a.idea.strip().splitlines()[0], flags=re.I)[:60]
    workdir = s.projects_dir / f"{datetime.now():%Y%m%d-%H%M}-{slugify(title)}"
    workdir.mkdir(parents=True, exist_ok=False)
    setup_logging(workdir, a.verbose)
    kit_slug, kit = film_kit(a, show[0] if show else None)
    if kit_slug:
        log.info("brand kit: %s", kit_slug)
    film_extras = series_film_extras(a, workdir, show[0] if show else None, kit)   # checked before any engine work
    eng = Engine(s.api_url, s.request_timeout_s)
    eng.health()
    enginecheck.warn()
    duration = a.duration or s.duration_s
    mode = "checkpoints" if a.checkpoints else s.mode
    person_names = [n for n, _, _ in people]
    place_name = (getattr(a, "place_name", "") or "this place").strip() if a.place_image else ""
    item_name = (a.product_name or "the object").strip() if a.product_image and item_mode == "object" else ""
    idea_text = " ".join(x for x in (a.idea, photo_notes(person_names, place_name, item_name)) if x)
    past = earlier_films(eng, s, getattr(a, "after", "") or "")
    if past:
        # in the idea itself, so every writer the engine uses (story, scenes, shot prompts) sees it
        idea_text += "\n\n" + history.block(past)
        log.info("continues %d earlier film(s): %s", len(past), ", ".join(h.get("title") or "?" for h in past))
    framing = extras_framing(film_extras)
    if framing:
        idea_text += "\n\n" + framing          # every writer leaves room for the watermark, end card...
    idea = with_style(idea_text, style, a.no_style, s.always)
    # the engine's shot-prompt writer sees only genre + tone for style, so the
    # visual look rides on the tone; that is what reaches every shot prompt
    language = (getattr(a, "language", "") or s.language).strip()
    a.tone = ", ".join(x for x in (a.tone, getattr(a, "look", "") or s.look, spoken_note(language),
                                   "faces centred, no on-screen text or logos" if framing else "") if x)
    pid = eng.create_project(title, idea, duration, mode, a.genre, a.tone)
    family = getattr(a, "video_model", "") or s.video_family
    if family:
        eng.update_project(pid, video_family=family)
    if a.product_image:
        add_product(eng, pid, a.product_name or ("the object" if item_mode == "object" else "the product"),
                    a.product_image)
    if show:
        series.seed_cast(eng, pid, show[0])   # same people and pictures as the earlier episodes
    cast_photos = {}
    person_photos = {}
    photo_cast = {}
    for i, (name, desc, images) in enumerate(people):
        cid = add_person(eng, pid, name, desc, images, fallback=f"person_{i + 1}")
        cast_photos[cid] = str(images[0])
        person_photos[cid] = [str(x) for x in images]
        photo_cast[cid] = name
    if a.place_image:
        add_place(eng, pid, place_name, getattr(a, "place_desc", ""), a.place_image)
    if s.seamless_takes is not None:
        eng.update_project(pid, seamless_takes=s.seamless_takes)
    models = tier_models(s.video_models, getattr(a, "closeup_model", "") or "")
    if models or s.video_models:          # {} clears a close-up model set in settings
        eng.update_project(pid, video_models=models)
        log.info("shot models per tier: %s (normal shots: %s)", models or "all the same", family)
    state = {"pid": pid, "title": title, "idea": a.idea, "writer": a.writer or s.writer,
             "duration_s": duration, "mode": mode, "stage": "created",
             "shorts_mode": getattr(a, "shorts_mode", "") or "",
             "language": language, "story_writer": getattr(a, "story_writer", "") or "",
             "after": getattr(a, "after", "") or "", "history": past, "cast_photos": cast_photos,
             "photo_cast": photo_cast, "person_photos": person_photos,
             "no_plates": bool(getattr(a, "no_plates", False)),
             "extras": film_extras, "brand_kit": kit_slug, "driver_pid": os.getpid()}
    if show:
        state.update(series=show[0]["slug"], episode=show[1])
    save_state(workdir, state)   # before the series points at it, so the episode reads as "making" at once
    if show:
        series.update(show[0]["slug"], lambda d: series.mark(d, show[1], film=workdir.name, title=title,
                                                              idea=state["idea"][:2000], status="making"))
    history.add("film", a.idea, film=workdir.name, title=title, language=language, series=state.get("series"),
                episode=state.get("episode"),
                after=state["after"], photos=[k for k, v in (("person", people), ("place", a.place_image),
                                                             ("object", a.product_image)) if v])
    log.info("project %s created, folder %s", pid, workdir)
    return drive(eng, s, state, workdir, a.story_only)


def earlier_films(eng: Engine, s: config.Settings, after: str) -> list[dict]:
    """The prompt history a film made with --after <folder> carries: that film's own
    history plus that film, with its cast as the engine has it (names and looks)."""
    if not after:
        return []
    prev_dir = _workdir(s, after)
    if not (prev_dir / "state.json").is_file():
        raise SystemExit(f"--after: no film folder '{after}'")
    prev = load_state(prev_dir)
    try:
        cast = history.cast_of(eng.bible(prev["pid"])) if prev.get("pid") else []
    except EngineError as e:
        log.warning("cast of '%s' not read (%s); carrying its prompts only", after, e)
        cast = []
    return history.chain(prev, cast)


def _workdir(s: config.Settings, name: str) -> Path:
    p = Path(name)
    return p if p.is_absolute() else s.projects_dir / name


def cmd_resume(a: argparse.Namespace, s: config.Settings) -> int:
    workdir = _workdir(s, a.name)
    setup_logging(workdir, a.verbose)
    state = load_state(workdir)
    if studio_pid_alive(state.get("driver_pid")) and state.get("driver_pid") != os.getpid():
        # two windows on one film fight over state.json (and the folder tidy-up moves files)
        log.error("this film is busy in another window (a render or a language change); try when it ends")
        return 1
    if a.writer:
        state["writer"] = a.writer
    new_extras = extras_from_args(a, extras_dir(workdir), state.get("extras"))
    if new_extras is not None:
        state["extras"] = new_extras
    eng = Engine(s.api_url, s.request_timeout_s)
    eng.health()
    enginecheck.warn()
    return drive(eng, s, state, workdir, a.story_only)


def cmd_extras(a: argparse.Namespace, s: config.Settings) -> int:
    """Set a film's extras (banners, subtitles, caption, logo) and make its posting
    copies now. On a film still rendering they are added when it finishes."""
    workdir = _workdir(s, a.name)
    setup_logging(workdir, a.verbose)
    state = load_state(workdir)
    if studio_pid_alive(state.get("driver_pid")) and state.get("driver_pid") != os.getpid():
        log.error("this film is busy in another window (a render or a language change); try when it ends")
        return 1
    current = state.get("extras")
    with_kit = getattr(a, "brand_kit", None) is not None
    if with_kit:
        try:
            slug, kit = brand.resolve(a.brand_kit or None)
        except brand.BrandError as e:
            log.error("%s", e)
            return 1
        if not slug:
            log.error("no default brand kit; name one: --brand-kit \"My channel\" (kino brand list)")
            return 1
        state["brand_kit"] = slug
        if a.clear:
            current, a.clear = {}, False
        current = brand.overlay(kit, current)    # the film's own choices stay on top
    new_extras = extras_from_args(a, extras_dir(workdir), current)
    if new_extras is None and with_kit:
        new_extras = keep_extras(current, extras_dir(workdir))
    if new_extras is not None:
        state["extras"] = new_extras
    from . import extras
    try:
        chosen = extras.Extras.from_dict(state.get("extras")).any()
    except (extras.ExtrasError, TypeError, ValueError) as e:
        log.error("extras: %s", e)
        return 1
    if not chosen:
        save_state(workdir, state)
        log.info("no extras on this film now; give --outro, --subtitles, --caption, --intro or --logo. "
                 "Copies made before (*_post.mp4 in final\\) stay until you delete them")
        return 0
    if state.get("stage") != "assembled":
        save_state(workdir, state)
        log.info("extras saved; they are added when the film finishes")
        return 0
    state["driver_pid"] = os.getpid()
    save_state(workdir, state)
    eng = Engine(s.api_url, s.request_timeout_s)
    try:
        eng.health()
    except EngineError:
        log.warning("engine is not running: subtitles use the captions already there")
        eng = None
    jobs.reporter().set(folder=str(workdir), title=state.get("title") or workdir.name, film=workdir.name)
    jobs.reporter().stage("Adding banners, subtitles and caption", 0.1)
    notes = finish_extras(eng, s, state, workdir)
    posts = [v.get("out") for v in (state.get("posts") or {}).values() if v.get("out")]
    for p in posts:
        log.info("ready: %s", p)
    best = str(state.get("shorts") or state.get("tight") or state.get("film") or "")
    jobs.reporter().set(output=((state.get("posts") or {}).get(best) or {}).get("out") or (posts[0] if posts else ""))
    if not posts:
        log.error("no copy made: %s", "; ".join(notes) or "no finished video found")
        return 1
    tell(s, workdir, "Extras ready", f"{state.get('title')}: {len(posts)} video(s) with extras")
    return 1 if notes else 0


def cmd_status(a: argparse.Namespace, s: config.Settings) -> int:
    setup_logging(None, a.verbose)
    dirs = [_workdir(s, a.name)] if a.name else sorted(p for p in s.projects_dir.glob("*") if (p / "state.json").exists())
    eng = Engine(s.api_url, s.request_timeout_s)
    for d in dirs:
        st = load_state(d)
        try:
            p = eng.project(st["pid"])
            live = f"{p.get('status')}/{p.get('stage')}"
        except EngineError:
            live = "engine offline"
        print(f"{d.name:<60} {st['stage']:<10} {live:<24} {st.get('master', '')}")
    for line in enginecheck.missing():
        print(f"! engine change undone: {line}")
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="kino", description=__doc__)
    ap.add_argument("--config", type=Path)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    writer_choices = ["claude", "codex", "gemini", "ollama", "manual", "builtin"]

    n = sub.add_parser("new", help="make a film from an idea")
    n.add_argument("idea", nargs="?", default="")
    n.add_argument("--idea-file", type=Path, help="a text file with the idea or a full script with dialogue")
    n.add_argument("--title", default="")
    n.add_argument("--duration", type=int, default=0, help="seconds (5 per shot)")
    n.add_argument("--writer", choices=writer_choices)
    n.add_argument("--genre", default="")
    n.add_argument("--tone", default="")
    n.add_argument("--checkpoints", action="store_true", help="stop for your OK after story, keyframes, review")
    n.add_argument("--story-only", action="store_true", help="write the story, do not render")
    n.add_argument("--no-style", action="store_true", help="skip the [film] style notes for this film")
    n.add_argument("--shorts-mode", choices=["smart", "blur", "crop", "off"], default="",
                   help="vertical copy for this film: crop = full screen, blur = whole picture")
    n.add_argument("--person-image", type=Path, nargs="+", help="photos of a real person (your avatar) to star in the film")
    n.add_argument("--person-name", default="", help="what to call that person")
    n.add_argument("--person-desc", default="", help='short look note, e.g. "man in his 30s, navy blazer"')
    n.add_argument("--cast-person", nargs="+", action="append", metavar="NAME FILE",
                   help="a real person by name and their photos (or a folder); repeat for up to 3 people who "
                        "talk to each other, e.g. --cast-person Ayesha ayesha.jpg --cast-person Mehwish mehwish.jpg")
    n.add_argument("--cast-look", action="append", metavar="NAME=LOOK",
                   help='optional look note for a --cast-person, e.g. "Mehwish=woman of 25, thin metal glasses"')
    n.add_argument("--place-image", type=Path, nargs="+", help="photos of a place / scenery to set the film in")
    n.add_argument("--place-name", default="", help="what to call that place")
    n.add_argument("--place-desc", default="", help="short note about the place")
    n.add_argument("--language", default="", help='dialogue language, e.g. "Roman Urdu", "Urdu", "Hindi", "English"')
    n.add_argument("--story-writer", choices=writer_choices, help="who writes the story and dialogue")
    n.add_argument("--video-model", default="", help="model for normal shots, e.g. ltx25_s6_cq_720 (fast) or ltx25_s6_cq (1080p)")
    n.add_argument("--closeup-model", default="", help="model for hero close-ups, e.g. minimax_h3_singularity32, or same")
    n.add_argument("--preset", default="", help="a [presets.<name>] block from settings: kids, desi, ad, mystery...")
    n.add_argument("--product-image", type=Path, nargs="+",
                   help="photos (png/jpg/webp) of a product or any object to show as it really looks")
    n.add_argument("--product-name", default="", help="what to call it in the story")
    n.add_argument("--item-mode", choices=["ad", "object"], default="",
                   help="ad (default): product photos make an ad; object: it just appears in the story")
    n.add_argument("--series", default="", help="series name (slug): makes the next episode with its cast and memory")
    n.add_argument("--episode", type=int, default=0, help="with --series: which episode (default: the next one)")
    n.add_argument("--after", default="", help="folder of an earlier film this one continues: the writer gets "
                   "its prompts and cast (same people, what already happened)")
    n.add_argument("--brand-kit", default=None, metavar="NAME",
                   help="brand kit for this film (default: the series' kit, else your default kit); none = no kit")
    n.add_argument("--no-brand-kit", action="store_true", help="no brand kit for this film")
    n.add_argument("--no-plates", action="store_true",
                   help="use the photos of real people as they are (no clean pictures made from them)")
    extras_args(n)
    n.set_defaults(fn=cmd_new)

    r = sub.add_parser("resume", help="continue a run from its folder name")
    r.add_argument("name")
    r.add_argument("--writer", choices=writer_choices)
    r.add_argument("--story-only", action="store_true")
    extras_args(r)
    r.set_defaults(fn=cmd_resume)

    ex = sub.add_parser("extras", help="banners, subtitles, a caption or a logo on a film's finished videos")
    ex.add_argument("name", help="run folder name, as in status")
    ex.add_argument("--clear", action="store_true", help="drop the extras set before (then add the ones given)")
    ex.add_argument("--brand-kit", nargs="?", const="", default=None, metavar="NAME",
                    help="add a brand kit (no name: your default kit); the film's own choices stay")
    extras_args(ex)
    ex.set_defaults(fn=cmd_extras)

    bk = sub.add_parser("brand", help="brand kits (yours, your clients'): watermark, @handle, channel icon end card...")
    bks = bk.add_subparsers(dest="brand_cmd", required=True)
    bks.add_parser("list", help="your kits; * marks the default")
    bset = bks.add_parser("set", help="create or change a kit (any extras flags)")
    bset.add_argument("name")
    bset.add_argument("--clear", action="store_true", help="empty the kit first (then add the ones given)")
    bset.add_argument("--rename", default="", help="new name to show (the folder stays)")
    bset.add_argument("--default", action=argparse.BooleanOptionalAction, default=None,
                      help="make it the default for new videos (--no-default: no default kit)")
    extras_args(bset)
    for cmd, what in (("show", "a kit's settings"), ("remove", "move a kit to brand\\.removed (nothing deleted)"),
                      ("default", "make a kit the default; 'none' = no default kit")):
        x = bks.add_parser(cmd, help=what)
        x.add_argument("name")
    bk.set_defaults(fn=cmd_brand)

    se = sub.add_parser("series", help="a show with episodes: new, plan, list")
    ses = se.add_subparsers(dest="series_cmd", required=True)
    sn = ses.add_parser("new", help="start a series")
    sn.add_argument("--title", required=True)
    sn.add_argument("--premise", default="", help="what the show is about, who is in it")
    sn.add_argument("--premise-file", type=Path)
    sn.add_argument("--language", default="")
    sn.add_argument("--preset", default="")
    sn.add_argument("--episode-s", type=int, default=series.EPISODE_S)
    sp = ses.add_parser("plan", help="the AI writer plans the season (or splits your long script)")
    sp.add_argument("slug")
    sp.add_argument("--episodes", type=int, default=20)
    sp.add_argument("--script-file", type=Path, help="your own long script, split into the episodes word for word")
    sp.add_argument("--writer", choices=writer_choices)
    ses.add_parser("list", help="your series and their episodes")
    sx = ses.add_parser("extras", help="extras every new episode gets (banner, side picture, music, subtitles...)")
    sx.add_argument("slug")
    sx.add_argument("--clear", action="store_true", help="drop the extras set before (then add the ones given)")
    sx.add_argument("--brand-kit", default=None, metavar="NAME",
                    help="brand kit for every episode (a client's show); none = no kit; '' = your default kit")
    extras_args(sx)
    se.set_defaults(fn=cmd_series)

    hs = sub.add_parser("history", help="the prompts you gave, newest first")
    hs.add_argument("-n", type=int, default=20)
    hs.set_defaults(fn=cmd_history)

    st = sub.add_parser("status", help="list runs and their live state")
    st.add_argument("name", nargs="?")
    st.set_defaults(fn=cmd_status)

    cf = sub.add_parser("config", help="show the settings in force and which writers are ready")
    cf.set_defaults(fn=cmd_config)

    hp = sub.add_parser("help", help="quick card of commands, flags and your presets")
    hp.set_defaults(fn=cmd_help)

    fm = sub.add_parser("free-memory", help="make idle engine parts give their RAM back (the Studio does this every minute)")
    fm.set_defaults(fn=cmd_free_memory)

    ui = sub.add_parser("ui", help="open Cinematic Studio, the point-and-click interface")
    ui.add_argument("--port", type=int, default=8770)
    ui.add_argument("--no-browser", action="store_true")
    ui.set_defaults(fn=cmd_ui)

    sh = sub.add_parser("shorts", help="make a vertical 9:16 copy of any finished video")
    sh.add_argument("file", type=Path)
    sh.add_argument("--mode", choices=list(shorts.MODES), default="blur")
    sh.add_argument("--out", type=Path, help="folder for the result (default: next to the video)")
    sh.set_defaults(fn=cmd_shorts)

    dv = sub.add_parser("dub", help="a finished film in another language (no re-render)")
    dv.add_argument("name", help="run folder name, as in status")
    dv.add_argument("--to", required=True, help='language: "Roman Urdu", Urdu, Hindi, Punjabi, English')
    dv.add_argument("--voice", nargs="*", help="character=voice from the Voices tab, e.g. zoya=me; "
                    "default: everyone keeps their own voice from the film")
    dv.add_argument("--writer", choices=writer_choices, help="who translates (default: the story writer)")
    dv.add_argument("--fresh", action="store_true", help="translate and speak again (default: reuse what a "
                    "earlier run of this language finished)")
    dv.set_defaults(fn=cmd_dub)

    dx = sub.add_parser("dub-video", help="your own video in another language, in your voice")
    dx.add_argument("file", type=Path)
    dx.add_argument("--to", required=True)
    dx.add_argument("--voice", default="original", help="a voice from the Voices tab, or original")
    dx.add_argument("--out", default="", help="folder for the results (default: next to the video)")
    dx.add_argument("--writer", choices=writer_choices)
    dx.add_argument("--fresh", action="store_true", help="translate and speak again")
    dx.set_defaults(fn=cmd_dub_video)

    va = sub.add_parser("voice-add", help="save a recording as a voice sample (10-60 s, any audio or video)")
    va.add_argument("name")
    va.add_argument("file", type=Path)
    va.set_defaults(fn=cmd_voice_add)

    b = sub.add_parser("bridge", help="serve Claude/ChatGPT as a local OpenAI-style endpoint")
    b.add_argument("--writer", choices=list(BRIDGE_OFFSET), default="claude")
    b.add_argument("--port", type=int, default=0)
    b.set_defaults(fn=cmd_bridge)
    return ap


def cmd_shorts(a: argparse.Namespace, s: config.Settings) -> int:
    setup_logging(None, a.verbose)
    try:
        dst = None
        if getattr(a, "out", None):
            a.out.mkdir(parents=True, exist_ok=True)
            dst = a.out / f"{a.file.stem}_shorts.mp4"
        rep = jobs.reporter()
        rep.stage("Making the vertical copy", 0.1)
        out = shorts.make(a.file, a.mode, dst)
        rep.set(output=str(out), folder=str(Path(out).parent))
        print(out)
    except shorts.ShortsError as e:
        log.error("%s", e)
        return 1
    return 0


def parse_voices(items: list[str] | None) -> dict[str, str]:
    """["zoya=me", "*=original"] -> {"zoya": "me", "*": "original"}."""
    out = {}
    for it in items or []:
        if "=" not in it:
            raise SystemExit(f"--voice takes character=voice, e.g. zoya=me (got '{it}')")
        k, v = it.split("=", 1)
        out[k.strip().lower()] = v.strip()
    return out


def _dub_errors() -> tuple[type[BaseException], ...]:
    from . import dub, tighten
    # ValueError: a translator reply that is not the JSON asked for; OSError: ffmpeg missing
    return (dub.DubError, voice.VoiceError, writers.WriterError, tighten.TightenError, ValueError, OSError)


def studio_pid_alive(pid: int | None) -> bool:
    """Another window is working on this film (alive, and really one of ours)."""
    from .studio import driver_alive
    return driver_alive(pid)


def cmd_series(a: argparse.Namespace, s: config.Settings) -> int:
    setup_logging(None, a.verbose)
    rep = jobs.reporter()
    try:
        if a.series_cmd == "new":
            premise = a.premise_file.read_text(encoding="utf-8-sig") if a.premise_file else a.premise
            data = series.create(a.title, premise, a.language, a.preset, a.episode_s)
            history.add("series", premise, series=data["slug"], title=data["title"])
            print(f"series '{data['title']}' created as {data['slug']}. Next: plan it, or make episode 1.")
        elif a.series_cmd == "plan":
            data = series.load(a.slug)
            script = a.script_file.read_text(encoding="utf-8-sig") if a.script_file else ""
            prompt = series.plan_prompt(data, a.episodes, script)
            name = a.writer or s.story_writer or s.writer
            rep.set(title=f"Season plan: {data['title']}", folder=str(series.folder(data["slug"])))
            rep.stage(f"Planning {a.episodes} episodes ({name})", 0.1)
            history.add("series", f"plan {a.episodes} episodes" + (" from my script" if script else ""),
                        series=data["slug"])
            work = series.folder(data["slug"])
            writer = writers.make(name, s.claude_model, s.codex_model, s.writer_timeout_s, **s.ollama_kwargs())
            import tempfile
            with tempfile.TemporaryDirectory(prefix="kino-plan-") as tmp:   # outside the repo: no CLAUDE.md
                reply = writer.write(prompt, Path(tmp))
            (work / "plan_reply.txt").write_text(reply, encoding="utf-8")
            plan = series.parse_plan(reply)
            data = series.update(data["slug"], lambda d: series.apply_plan(d, plan))
            log.info("season planned: %d episodes, %d people, %d places", len(plan["episodes"]),
                     len(data["cast"]), len(data["places"]))
            for e in data["plan"]["episodes"][-len(plan["episodes"]):]:
                print(f"  Ep {e['n']:02d}  {e['title']}")
        elif a.series_cmd == "extras":
            data = series.load(a.slug)
            if a.brand_kit is not None:
                kit = a.brand_kit if a.brand_kit in ("", brand.NONE) else brand.get(a.brand_kit)["slug"]
                series.update(data["slug"], lambda d: d.__setitem__("brand_kit", kit))
                print(f"brand kit for every episode: {kit or 'your default kit'}")
            new = extras_from_args(a, series.folder(data["slug"]) / "extras", data.get("extras"))
            if new is not None:
                series.update(data["slug"], lambda d: d.__setitem__("extras", new))
            print(json.dumps(new if new is not None else data.get("extras") or {}, indent=2, ensure_ascii=False))
            print("Every new episode starts with these; an episode's own extras go on top.")
        else:
            for d in series.all_series():
                eps = d.get("episodes") or {}
                done = sum(1 for v in eps.values() if series.episode_status(v, s.projects_dir) == "done")
                print(f"{d['slug']:<32} {d['title'][:30]:<30} planned {len(d['plan']['episodes']):>3}  made {done:>3}"
                      f"  next: Ep {series.next_number(d, s.projects_dir)}")
    except (series.SeriesError, brand.BrandError, writers.WriterError, OSError) as e:
        log.error("%s", e)
        rep.set(error=str(e)[:300])
        return 1
    return 0


def cmd_history(a: argparse.Namespace, s: config.Settings) -> int:
    for h in history.recent(a.n):
        where = h.get("film") or h.get("video") or ""
        text = " ".join(str(h.get("text") or "").split())
        print(f"{h.get('when', ''):<16}  {h.get('kind', ''):<9}  {where[:40]:<40}  {text[:90]}")
    return 0


def cmd_dub(a: argparse.Namespace, s: config.Settings) -> int:
    """A finished film in another language: new voices over the same picture."""
    from . import dub
    workdir = _workdir(s, a.name)
    setup_logging(workdir, a.verbose)
    state = load_state(workdir)
    if state.get("stage") != "assembled":
        log.error("this film is not finished yet (stage %s); dub it when it is", state.get("stage"))
        return 1
    if studio_pid_alive(state.get("driver_pid")) and state.get("driver_pid") != os.getpid():
        log.error("this film is busy in another window (a render or another language); try when it ends")
        return 1
    state["driver_pid"] = os.getpid()
    save_state(workdir, state)
    history.add("dub", a.to, film=workdir.name, title=state.get("title"), voices=a.voice or [])
    eng = Engine(s.api_url, s.request_timeout_s)
    eng.health()
    try:
        res = dub.dub_film(eng, s, workdir, state, a.to, parse_voices(a.voice), a.writer or "",
                           fresh=getattr(a, "fresh", False))
    except _dub_errors() as e:
        log.error("dub failed: %s", e)
        tell(s, workdir, "Dub failed", f"{state.get('title')}: {e}"[:200])
        return 1
    fresh = load_state(workdir)              # keep anything another step wrote meanwhile
    fresh.update(dubs=state.get("dubs") or {}, multi_audio=state.get("multi_audio") or "")
    save_state(workdir, fresh)
    if fresh.get("extras"):                  # the new language gets the film's banners and subtitles too
        jobs.reporter().stage("Extras: banners, subtitles, caption", 0.97)
        finish_extras(eng, s, fresh, workdir)
    jobs.reporter().set(output=res.video)
    log.info("dub ready: %s (all languages in one file: %s)", res.video, res.multi)
    tell(s, workdir, "Dub ready", f"{state.get('title')} in {a.to}: {res.shorts or res.video}")
    return 0


def cmd_dub_video(a: argparse.Namespace, s: config.Settings) -> int:
    """Your own recording in another language, in your own (cloned) voice."""
    from . import dub
    src = Path(a.file).resolve()
    if not src.is_file():
        raise SystemExit(f"video not found: {src}")
    out_dir = Path(a.out).resolve() if a.out else src.parent
    setup_logging(None, a.verbose)
    history.add("dub-video", a.to, video=src.name, voice=a.voice or "original")
    try:
        res = dub.dub_video(s, src, a.to, a.voice or "original", out_dir, a.writer or "",
                            fresh=getattr(a, "fresh", False))
    except _dub_errors() as e:
        log.error("dub failed: %s", e)
        return 1
    jobs.reporter().set(output=res.video)
    log.info("dubbed video: %s (with both languages: %s)", res.video, res.multi)
    tell(s, None, "Dub ready", f"{src.name} in {a.to}: {res.video}")
    return 0


def cmd_voice_add(a: argparse.Namespace, s: config.Settings) -> int:
    setup_logging(None, a.verbose)
    try:
        print(voice.add_voice(a.name, Path(a.file)))
    except voice.VoiceError as e:
        log.error("%s", e)
        return 1
    return 0


HELP_CARD = r"""
QUICK CARD  (full guide: docs\COMMANDS.md, settings: docs\CONFIG-GUIDE.md)
Start the engine first: E:\Kinoloom\start.bat

  NEW FILM     .\run.ps1 -Idea "..."              or  -IdeaFile .\stories\script.txt
               -Preset <name>   -Duration <sec>   -Writer claude|codex|gemini|ollama
               -ProductImage <folder> -ProductName "..."   (ad from your photos)
               -Checkpoints (stop for your OK)  -StoryOnly  -NoStyle  -Title  -Genre  -Tone
  CONTINUE     .\run.ps1 -Resume <folder>         [-Writer codex]
  CHECK        .\run.ps1 -Status                   .\run.ps1 -ShowConfig
  SHORTS       .\run.ps1 -Shorts <video.mp4>       [-ShortsMode blur|crop]
"""


def cmd_help(a: argparse.Namespace, s: config.Settings) -> int:
    """The quick card plus the presets in your settings, so new ones show up here."""
    print(HELP_CARD)
    print("  PRESETS (config\\settings.toml [presets.*]):")
    for name, p in sorted(s.presets.items()):
        style = " ".join(str(p.get("style", "")).split())
        print(f"    {name:<9} {int(p.get('duration_s', 0) or s.duration_s):>3} s  {p.get('genre', '')}: {style[:70]}...")
    print(f"\n  writer now: {s.writer}, backups: {' -> '.join(writer_chain(s)[1:]) or 'none'}")
    return 0


def cmd_free_memory(a: argparse.Namespace, s: config.Settings) -> int:
    before = memory.free_ram_mb()
    lines = memory.tidy(s.api_url)
    for line in lines:
        print("  " + line)
    if lines:
        time.sleep(5)
    after = memory.free_ram_mb()
    if not lines:
        print("  nothing to free: no idle engine part is holding much RAM")
    if before is not None and after is not None:
        print(f"  free RAM: {before / 1024:.1f} GB -> {after / 1024:.1f} GB")
    return 0


def cmd_ui(a: argparse.Namespace, s: config.Settings) -> int:
    from . import ui
    setup_logging(None, a.verbose)
    ui.serve(a.port, not a.no_browser)
    return 0


def cmd_config(a: argparse.Namespace, s: config.Settings) -> int:
    """Print the settings in force and which writers can run. Never prints keys."""
    src = a.config or (config.CONFIG_DIR / "settings.toml")
    print(f"settings file: {src}\n")
    rows = [
        ("Main writer", s.writer + (f" ({s.claude_model})" if s.writer == "claude" and s.claude_model else "")),
        ("Backup writers", " -> ".join(writer_chain(s)[1:]) or "none"),
        ("Film length", f"{s.duration_s} s ({s.duration_s // 5} shots)"),
        ("Approvals", "none (autopilot)" if s.mode == "autopilot" else "stops for your OK (checkpoints)"),
        ("Hero shot model", s.video_models.get("hero") or "LTX-2.5 (engine default)"),
        ("Standard shot model", s.video_models.get("standard") or "LTX-2.5 (engine default)"),
        ("Film-style cuts", "yes" if s.seamless_takes is False else "no (seamless takes)"),
        ("Shorts copy", s.shorts_mode or "off"),
        ("Presets", ", ".join(sorted(s.presets)) or "none"),
        ("Notifications", "on" if s.notify else "off"),
        ("Auto-retry", f"{s.max_retries} x every {s.retry_wait_min} min"),
        ("Stuck warning after", f"{s.stall_min} min"),
        ("Ollama", f"{s.ollama_model}, {'CPU only' if s.ollama_gpu_layers == 0 else f'{s.ollama_gpu_layers} GPU layers'}"),
        ("Gemini models", s.gemini_model),
    ]
    w = max(len(k) for k, _ in rows)
    for k, v in rows:
        print(f"  {k:<{w}}  {v}")
    print("\nwriters ready:")
    for wr in ("claude", "codex", "gemini", "ollama"):
        print(f"  {wr:<7} {'yes' if writer_available(s, wr) else 'no'}")
    return 0


def cmd_bridge(a: argparse.Namespace, s: config.Settings) -> int:
    from . import bridge
    setup_logging(None, a.verbose)
    bridge.serve(a.writer, a.port or bridge_port(s, a.writer), s.claude_model, s.codex_model,
                 s.writer_timeout_s, **s.ollama_kwargs())
    return 0


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    s = config.load(a.config)
    code = 1
    try:
        code = a.fn(a, s)
        return code
    except (EngineError, writers.WriterError) as e:
        log.error("%s", e)
        return 1
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
        if e.code and not isinstance(e.code, int):
            jobs.reporter().set(error=str(e.code)[:300])
        raise
    except KeyboardInterrupt:
        code = 130
        log.warning("interrupted; the engine keeps rendering. Resume any time with: .\\run.ps1 -Resume <folder>")
        return 130
    finally:
        jobs.reporter().finish(code or 0)     # no-op unless the Studio started this run
