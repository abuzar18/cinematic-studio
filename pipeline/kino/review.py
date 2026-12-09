"""A second pair of eyes on the story and on every shot prompt, before anything
renders.

The code checks in kino.promptcraft catch what a rule can see (no movement, a
named feeling, a hand out of frame, "no glasses"). They cannot see logic: a line
that talks about a box nobody shows, Ayesha on the left in one shot and on the
right in the next, a product that changes colour, a scene that breaks the
script's order, an ad whose product never gets a clear shot. That needs a
reader. So every film gets two passes:

  pass 1  REVIEW   a reviewer (by default another model than the one that wrote,
                   so it does not just agree with itself) reads the whole film
                   and fills a fixed checklist per shot. Only structured
                   findings marked "must" count; free-text opinions are dropped.
  pass 2  REFINE   only the shots with a "must" finding go back to the writer,
                   each with its findings and the fix asked for, in the short
                   request format small models follow.

A refined shot is kept only if the code checks do not get worse and every quoted
line is still word for word. Then the changed shots are reviewed once more (the
second review pass); anything still open is logged and the film goes on.
Reports: story\\review_*.json and work\\prompts\\review_*.json.

The checklist works for any film: people talking, a product ad with no face in
most shots, an animal, a place. Each cast member is a person, an animal or the
product (promptcraft.subject_kinds), and the reviewer is told which.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from pathlib import Path

from . import promptcraft
from .engine import Engine, EngineError

log = logging.getLogger("kino.review")

CHECKS = {
    "logic": "the shot makes sense where it is: cause and effect with the shot before, people act in a believable "
             "order, nothing appears or vanishes without a reason",
    "continuity": "who stands where (left/right), clothes, props and their state, light and time of day match the "
                  "shot before unless the story changes them",
    "script": "the dialogue line is the script's line word for word, by the right speaker, in the right scene and order",
    "said_is_seen": "what a line or the story says about something visible is what the picture shows",
    "subject": "every person, animal and product looks exactly as on the cast sheet (age, hair, clothes; the "
               "product's shape, colour and label); nothing is invented for them (glasses, jewellery, a new outfit)",
    "framing": "the framing fits the moment: one face for a line to the camera, both people only when the moment "
               "needs both; a product shot shows the product clearly and large enough",
    "model_limits": "fits a 5-second clip: one main action, at most 3 people, no fine hand work (writing, typing, "
                    "phones), no readable text other than the product's own label",
    "purpose": "the shot serves the film's purpose (an ad shows the product and why it matters; an explainer "
               "keeps the speaker's face clear; a story moves the story on)",
}

_RULES = "\n".join(f'- "{k}": {v}' for k, v in CHECKS.items())

STORY_ASK = """You are the script supervisor of a short film. Before anything is filmed you read the
shot list against the script and the cast sheet, and you write down what MUST be fixed.

THE FILM'S PURPOSE: {purpose}

THE SCRIPT OR IDEA:
{script}

THE CAST SHEET (kind: person, animal or product):
{cast}

THE SHOT LIST (id [size, camera] who: action | line said in the shot):
{shots}

CHECK EVERY SHOT FOR:
{rules}

Report only real problems you can point at in the text above. Do not report taste, do not ask for
more detail for its own sake, and do not report the same problem twice. "must" is true only when
the film would be wrong without the fix (a broken script line, a contradiction, a person who changes,
a product that is wrong or hidden, a logic gap); false for nice-to-have.
Every finding needs "evidence": words copied EXACTLY from the script, the cast sheet or the
shots above that prove the problem. A problem you cannot prove with copied words is not a finding.
{only}
Reply with JSON only:
{{"findings": [{{"shot": "<shot id>", "check": "<one of: {keys}>", "must": true,
  "problem": "<what is wrong>", "evidence": "<copied words that prove it>",
  "fix": "<exactly what to write instead, for this shot only; if it needs an extra shot, start with NEW SHOT:>"}}]}}
An empty list is a good answer when the shots are right: {{"findings": []}}"""

PROMPT_ASK = """You review the video prompts of a short film before it is rendered. Each shot has its PLAN
(what the story asked for) and the PROMPT the video model will read (and the OPENING IMAGE prompt:
the still picture the clip starts from). The video model reads every word literally, knows nothing
else, and draws every noun it reads.

THE FILM'S PURPOSE: {purpose}

THE CAST SHEET (kind: person, animal or product):
{cast}

THE SHOTS, in film order:
{shots}

CHECK EVERY SHOT FOR:
{rules}
- "prompt": the prompt shows the plan's action, people, place and line; the opening image is the
  first instant of that same action, with the same people in the same places

Report only real problems you can point at. "must" is true only when the clip would come out wrong
(a person or product described differently from the cast sheet or from the shot before, a missing
or changed line, the opening image contradicting the prompt, a person swapped left/right, the plan's
action missing). Do not rewrite for style.
Every finding needs "evidence": words copied EXACTLY from the script, the cast sheet or the
shots above that prove the problem. A problem you cannot prove with copied words is not a finding.
{only}
Reply with JSON only:
{{"findings": [{{"shot": "<shot id>", "block": "<prompt | opening>", "check": "<one of: {keys}>",
  "must": true, "problem": "<what is wrong>", "evidence": "<copied words that prove it>",
  "fix": "<exactly what to write instead, for this shot only; if it needs an extra shot, start with NEW SHOT:>"}}]}}
An empty list is a good answer: {{"findings": []}}"""


# ------------------------------------------------------------ reading answers

def _norm(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").lower().replace("\u2019", "'"))


def grounded(evidence: str, corpus: str, run: int = 8) -> bool:
    """True when the evidence was copied from the material: some run of `run`
    words in a row (all of it when shorter) appears in the corpus. A reviewer
    that invents facts (Behind the Silence, 5 Dec 2026: "she is standing in all
    other clinic scenes", while the script seats her) cannot quote them."""
    ev = _norm(evidence)
    if len(ev) < 3:
        return False
    hay = " " + " ".join(_norm(corpus)) + " "
    n = min(run, len(ev))
    return any(" " + " ".join(ev[i:i + n]) + " " in hay for i in range(len(ev) - n + 1))


# checks whose proof must come from OUTSIDE the shot being judged: quoting the
# shot itself proves the words exist, not that they are wrong
NEEDS_OTHER_SOURCE = {"logic", "continuity", "script", "said_is_seen", "subject"}


def findings(reply: str, known: set[str], corpus: str | None = None,
             own: dict[str, str] | None = None) -> list[dict]:
    """Every finding object in a reply that is usable: a known shot, a known
    check, must true, a problem, and (with a corpus) evidence copied from it.
    Free text, "should" findings and unprovable findings are dropped
    (reviewers over-report and invent; the checklist and the quote are what count)."""
    out, dec, k = [], json.JSONDecoder(), 0
    text = reply or ""
    keys = set(CHECKS) | {"prompt"}
    while True:
        k = text.find("{", k)
        if k < 0:
            break
        try:
            obj, end = dec.raw_decode(text, k)
        except ValueError:
            k += 1
            continue
        k = end
        items = obj.get("findings") if isinstance(obj, dict) and isinstance(obj.get("findings"), list) else [obj]
        for f in items:
            if not isinstance(f, dict):
                continue
            raw = str(f.get("shot") or "")
            sid = next((x for x in sorted(known, key=len, reverse=True) if x in raw), raw.strip())
            if sid not in known or str(f.get("check") or "") not in keys or f.get("must") is not True:
                continue
            problem = str(f.get("problem") or "").strip()
            if not problem:
                continue
            evidence = str(f.get("evidence") or "").strip()
            source = corpus
            if corpus is not None and own and str(f.get("check")) in NEEDS_OTHER_SOURCE and own.get(sid):
                source = corpus.replace(own[sid], " ")
            if source is not None and not grounded(evidence, source):
                log.info("review finding on %s dropped (evidence not found in the material): %s", sid, problem[:120])
                continue
            item = {"shot": sid, "check": str(f["check"]), "problem": problem[:400],
                    "fix": str(f.get("fix") or "").strip()[:400], "evidence": evidence[:300]}
            if f.get("block") in ("prompt", "opening"):
                item["block"] = f["block"]
            if item not in out:
                out.append(item)
    return out


def needs_new_shot(f: dict) -> bool:
    return f.get("fix", "").strip().upper().startswith("NEW SHOT")


def as_problems(found: list[dict]) -> dict[str, list[str]]:
    """{shot: ["problem -> fix", ...]} for the refine requests."""
    out: dict[str, list[str]] = {}
    for f in found:
        out.setdefault(f["shot"], []).append(f"{f['problem']}" + (f" -> {f['fix']}" if f["fix"] else ""))
    return out


def quoted(text: str) -> list[str]:
    return [q.strip() for q in re.findall(r"[\"“]([^\"”]{3,})[\"”]", text or "")]


# ------------------------------------------------------------ sheets

def cast_sheet(characters: dict, kinds: dict[str, str]) -> str:
    lines = []
    for cid, rec in (characters or {}).items():
        rec = rec if isinstance(rec, dict) else {}
        look = ", ".join(x for x in (str(rec.get("body") or ""), str(rec.get("outfit") or "")) if x)
        lines.append(f"- {cid} = {rec.get('name') or cid} ({kinds.get(cid, 'person')}): {look or 'as in its pictures'}")
    return "\n".join(lines) or "(no cast)"


def story_digest(data: dict) -> tuple[str, set[str]]:
    rows, ids = [], set()
    for s in promptcraft.story_shots(data):
        e = s["entry"]
        if len(e) < 5:
            continue
        who = [str(e[2])] + [str(w[0] if isinstance(w, list) and w else w) for w in promptcraft._with(e)]
        line = f' | "{s["line"]}" ({s["speaker"]})' if s["line"] else ""
        rows.append(f"{s['id']} [{e[0]}, {e[1]}] {' + '.join(who)}: {e[4]}{line}")
        ids.add(s["id"])
    return "\n".join(rows), ids


def purpose_of(project: dict, kinds: dict[str, str]) -> str:
    """The film's purpose from the engine project's genre and tone."""
    bits = [str(project.get("genre") or ""), str(project.get("tone") or "")[:300]]
    text = "; ".join(b for b in bits if b) or "a short film"
    if "product" in kinds.values():
        text += "; it features a product: the product must be seen clearly and exactly as in its photos"
    return text


def _only(ids, done: list[dict] | None = None) -> str:
    """Round 2: only the rewritten shots, and what they were rewritten to fix, so
    the reviewer checks the rewrite instead of re-judging (and reversing) it."""
    if not ids:
        return ""
    text = f"\nReview ONLY these shots this time (the others are for context): {', '.join(sorted(ids))}\n"
    if done:
        text += ("They were just rewritten to fix the problems below. Do not undo or reverse these fixes; report "
                 "only a problem that is still there or that the rewrite caused:\n"
                 + "\n".join(f"- {f['shot']}: {f['problem']} -> {f['fix']}" for f in done if f["shot"] in ids) + "\n")
    return text


# ------------------------------------------------------------ pass 1 + 2: story

def review_story(reply: str, reviewer, writer, folder: Path, state: dict, project: dict, characters: dict,
                 kinds: dict[str, str], scripted: bool, rounds: int = 2) -> str:
    """The story reply after review and refine passes. Unchanged when it cannot
    be read or nothing is found."""
    i, j = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[i:j + 1]) if 0 <= i < j else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or reviewer is None:
        return reply
    report, only, done = [], None, []
    for n in range(1, rounds + 1):
        digest, ids = story_digest(data)
        script, cast = str(state.get("idea") or "")[:6000], cast_sheet(characters, kinds)
        ask = STORY_ASK.format(purpose=purpose_of(project, kinds), script=script, cast=cast, shots=digest,
                               rules=_RULES, keys=" | ".join(CHECKS), only=_only(only, done))
        try:
            answer = reviewer.write(ask, folder)
        except Exception as e:  # noqa: BLE001 - the story goes on as written
            log.warning("story review failed: %s", str(e)[:200])
            break
        (folder / f"story_review_{n}.txt").write_text(ask + "\n\n=== REPLY ===\n" + answer, encoding="utf-8")
        own = {ln.split(" ", 1)[0]: ln for ln in digest.splitlines() if ln.strip()}
        found = [f for f in findings(answer, ids, "\n".join((script, cast, digest)), own)
                 if only is None or f["shot"] in only]
        # a missing moment needs a new shot: the shot list is rewritten shot by
        # shot here, so that is reported for the user instead of forced into a shot
        new_shots = [f for f in found if needs_new_shot(f)]
        found = [f for f in found if not needs_new_shot(f)]
        report.append({"round": n, "findings": found, "needs_new_shot": new_shots})
        for f in new_shots:
            log.warning("story review: %s needs a shot the story does not have: %s", f["shot"], f["problem"][:200])
        log.info("story review %d: %d must-fix finding(s)%s", n, len(found),
                 f" in {', '.join(sorted({f['shot'] for f in found}))}" if found else "")
        if not found:
            break
        changed = refine_story(data, as_problems(found), writer, folder, n, scripted, kinds, script)
        report[-1]["changed"] = changed
        if not changed:
            break
        only, done = changed, done + [f for f in found if f["shot"] in changed]
    (folder / "review_story.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return reply[:i] + json.dumps(data, ensure_ascii=False) + reply[j + 1:]


ADJUDICATE = ("\n\nThe PROBLEMS come from a reviewer who can be wrong. Before you change a shot, check its "
              "problem against the script above and the shots around it. If the problem is wrong, leave that "
              "shot out of your reply; it stays as it is.")


def refine_story(data: dict, problems: dict[str, list[str]], writer, folder: Path, n: int,
                 scripted: bool, kinds: dict[str, str], script: str = "") -> list[str]:
    """Rewrite the shots with findings; keep a new entry only if the code checks
    for that shot do not get worse. Returns the shot ids changed."""
    before = promptcraft.check_story(data, scripted, kinds)
    trial = copy.deepcopy(data)
    ask = promptcraft.repair_request(trial, problems)
    if script:
        # the writer is the second judge: it sees the script and may reject a finding
        k = ask.rfind("\n\nReply with JSON only")
        ask = (f"THE SCRIPT (the final word on who is where and what happens):\n{script}\n\n"
               + ask[:k] + ADJUDICATE + ask[k:])
    try:
        answer = writer.write(ask, folder)
    except Exception as e:  # noqa: BLE001
        log.warning("story refine failed: %s", str(e)[:200])
        return []
    (folder / f"story_refine_{n}.txt").write_text(ask + "\n\n=== REPLY ===\n" + answer, encoding="utf-8")
    changed = promptcraft.apply_repairs(trial, answer)
    after = promptcraft.check_story(trial, scripted, kinds)
    kept = [sid for sid in changed if len(after.get(sid, [])) <= len(before.get(sid, []))]
    new_by_id = {s["id"]: s for s in promptcraft.story_shots(trial)}
    for s in promptcraft.story_shots(data):
        if s["id"] in kept:
            s["take"]["shots"][s["at"]] = new_by_id[s["id"]]["entry"]
    dropped = sorted(set(changed) - set(kept))
    if dropped:
        log.info("story refine: kept %d, dropped %d (code checks got worse): %s", len(kept), len(dropped),
                 ", ".join(dropped))
    return kept


# ------------------------------------------------------------ pass 1 + 2: shot prompts

def _plan(shot: dict, names: dict[str, str]) -> str:
    who = ", ".join(names.get(i, i) for i in promptcraft.shot_ids(shot)) or "nobody"
    said = "; ".join(f'{names.get(str(d.get("character") or d.get("speaker") or ""), "")} says "{d.get("line")}"'
                     for d in shot.get("dialogue") or [] if isinstance(d, dict) and d.get("line"))
    return (f"{str(shot.get('shot_size') or '').replace('_', ' ')}, {shot.get('camera') or ''}; who: {who}; "
            f"action: {shot.get('primary_action') or ''}" + (f"; {said}" if said else "")
            + f"; joins the shot before by: {shot.get('continuity') or 'cut'}")


def load_blocks(folder: Path) -> dict[str, dict[str, str]]:
    """{file name: blocks} as promptcraft.write_take stored them."""
    out = {}
    for p in sorted(folder.glob("blocks_*.json")):
        try:
            out[p.name] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return out


def review_prompts(eng: Engine, reviewer, writer, state: dict, folder: Path, photo_cast: dict | None = None,
                   rounds: int = 2, chunk: int = 12) -> dict:
    """Review every stored take's prompts in film order (chunks of `chunk` shots,
    so a small reviewer is not drowned), refine the blocks with must-fix findings,
    re-import the takes that changed, and review those shots once more."""
    pid = state["pid"]
    rows = eng.shots(pid)
    shots = {str(r.get("shot_id")): (r.get("json") if isinstance(r.get("json"), dict) else {}) for r in rows}
    order = [str(r.get("shot_id")) for r in rows]
    bible = eng.bible(pid)
    chars = bible.get("characters") or {}
    kinds = promptcraft.subject_kinds(chars, photo_cast)
    names = {cid: str((rec or {}).get("name") or cid) for cid, rec in chars.items()}
    project = eng.project(pid)
    files = load_blocks(folder)
    where = {}                                       # label -> file
    for fname, blocks in files.items():
        for label in blocks:
            where[label] = fname
    family = "ltx"
    report, only, done = [], None, []
    cast = cast_sheet(chars, kinds)
    for n in range(1, rounds + 1):
        found_all = []
        targets = [s for s in order if f"Shot {s}" in where and (only is None or s in only)]
        for k in range(0, len(targets), chunk):
            part = targets[k:k + chunk]
            ctx = order[max(0, order.index(part[0]) - 1):order.index(part[-1]) + 1]
            text = "\n\n".join(_shot_text(s, shots, names, files, where) for s in ctx if f"Shot {s}" in where)
            ask = PROMPT_ASK.format(purpose=purpose_of(project, kinds), cast=cast, shots=text,
                                    rules=_RULES, keys=" | ".join(list(CHECKS) + ["prompt"]),
                                    only=_only(part, done if only is not None else None))
            try:
                answer = reviewer.write(ask, folder)
            except Exception as e:  # noqa: BLE001 - prompts go on as written
                log.warning("prompt review failed: %s", str(e)[:200])
                continue
            (folder / f"review_{n}_{part[0]}.txt").write_text(ask + "\n\n=== REPLY ===\n" + answer, encoding="utf-8")
            own = {s: _shot_text(s, shots, names, files, where) for s in part}
            found_all += [f for f in findings(answer, set(part), cast + "\n" + text, own) if not needs_new_shot(f)]
        report.append({"round": n, "findings": found_all})
        log.info("prompt review %d: %d must-fix finding(s)", n, len(found_all))
        if not found_all:
            break
        changed = refine_prompts(found_all, writer, shots, names, kinds, files, where, family, folder, n)
        report[-1]["changed"] = changed
        for fname in {where[f"Shot {s}"] for s in changed if f"Shot {s}" in where}:
            (folder / fname).write_text(json.dumps(files[fname], indent=1, ensure_ascii=False), encoding="utf-8")
            try:
                res = eng.import_prompts(pid, promptcraft.join_reply(files[fname]))
                if res.get("refused"):
                    log.info("engine refused reviewed prompts: %s", str(res["refused"])[:300])
            except EngineError as e:
                log.warning("reviewed prompts of %s not imported: %s", fname, e)
        if not changed:
            break
        only, done = set(changed), done + [f for f in found_all if f["shot"] in changed]
    (folder / "review_prompts.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    left = report[-1]["findings"] if report and not report[-1].get("changed") else []
    return {"rounds": len(report), "left": sorted({f["shot"] for f in left})}


def _shot_text(sid: str, shots: dict, names: dict, files: dict, where: dict) -> str:
    blocks = files[where[f"Shot {sid}"]]
    img = blocks.get(f"Opening image (for Shot {sid})", "")
    return (f"{sid}\nPLAN: {_plan(shots.get(sid, {}), names)}\nPROMPT: {blocks.get(f'Shot {sid}', '')}"
            + (f"\nOPENING IMAGE: {img}" if img else ""))


def refine_prompts(found: list[dict], writer, shots: dict, names: dict, kinds: dict, files: dict, where: dict,
                   family: str, folder: Path, n: int) -> list[str]:
    """One short request per block with findings. A new block is kept when the
    code checks do not get worse and every quoted line survives word for word."""
    by_block: dict[str, list[str]] = {}
    for f in found:
        label = (f"Opening image (for Shot {f['shot']})" if f.get("block") == "opening" else f"Shot {f['shot']}")
        if label in where:
            by_block.setdefault(label, []).append(f"{f['problem']}" + (f" -> {f['fix']}" if f["fix"] else ""))
    changed = set()
    for label, probs in by_block.items():
        sid = re.search(r"Shot\s+([\w-]+)", label).group(1)
        shot, blocks = shots.get(sid, {}), files[where[label]]
        old = blocks[label]
        opening = label.lower().startswith("opening")

        def code(text):
            return promptcraft.check_image(text, shot, kinds) if opening \
                else promptcraft.check_prompt(text, shot, family, kinds)
        try:
            ask = promptcraft.fix_block_request(label, old, probs, shot, names)
            ask = ask.replace("\n\nTHE PROMPT:", "\nThese problems come from a reviewer who can be wrong: if one "
                              "contradicts the plan or the cast sheet, ignore it.\n\nTHE PROMPT:", 1)
            new = writer.write(ask, folder)
        except Exception as e:  # noqa: BLE001
            log.info("%s: refine failed (%s)", label, str(e)[:120])
            continue
        new = re.sub(r"^\s*(Shot\s+[\w-]+|Opening image \(for Shot\s+[\w-]+\))\s*:\s*", "", new.strip(), flags=re.I)
        lost = [q for q in quoted(old) if q not in new]
        (folder / f"refine_{n}_{sid}_{'img' if opening else 'vid'}.txt").write_text(
            "\n".join(probs) + "\n\n=== OLD ===\n" + old + "\n\n=== NEW ===\n" + new
            + (f"\n\n=== DROPPED: lost lines {lost} ===" if lost else ""), encoding="utf-8")
        if not new or lost or len(code(new)) > len(code(old)):
            continue
        if opening and "appears once" not in new and "Exactly " not in new:
            new = new.rstrip() + promptcraft.head_count(shot, names, kinds)
        blocks[label] = new
        changed.add(sid)
    return sorted(changed)
