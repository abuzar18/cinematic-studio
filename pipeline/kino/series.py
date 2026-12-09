"""Series: one show, many episodes, with the same people every time.

A series is a folder <repo>\\series\\<slug>\\ holding series.json and the cast
pictures. It remembers:
- the premise, language, style and episode length,
- the season plan (one line-up of episodes, written once by the AI writer, or
  your own long script split into episodes),
- the cast: every person and place with their look and the picture the first
  episode cast for them,
- every episode made, by film folder.

Making the next episode:
1. the episode's idea is built from the plan, what happened in the earlier
   episodes and what the next one needs set up (see episode_idea),
2. the series cast is added to the new film BEFORE the story is written, with
   the same pictures, so faces and names carry over (seed_cast),
3. after casting, anyone new is added to the series cast (harvest_cast).

Why not train a character LoRA instead: LTX-2.5's trainer needs a 32-80 GB GPU
on Linux (ltx.io, Sep 2026). Reference pictures are the tool this PC can use.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from . import config, layout
from .engine import Engine, EngineError

log = logging.getLogger("kino.series")

SERIES = config.REPO / "series"
EPISODE_S = 90                 # a 1.5 minute YouTube episode
MAX_EPISODES = 80              # 80 x 90 s = 2 hours: a whole season in one plan
BACK = 5                       # earlier episodes spelled out in a new one's idea


class SeriesError(ValueError):
    """A series request that cannot be done; the message says why."""


def slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:40].strip("-")
    if not s:
        raise SeriesError("give the series a name")
    return s


def folder(slug: str, root: Path | None = None) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", slug or ""):
        raise SeriesError("unknown series")
    return (root or SERIES) / slug


def load(slug: str, root: Path | None = None) -> dict:
    f = folder(slug, root) / "series.json"
    if not f.is_file():
        raise SeriesError(f"no series '{slug}'")
    return json.loads(f.read_text(encoding="utf-8"))


def save(data: dict, root: Path | None = None) -> None:
    """Atomic, with a temp name per writer (the Studio and an episode may save together)."""
    d = folder(data["slug"], root)
    d.mkdir(parents=True, exist_ok=True)
    data["updated"] = time.time()
    tmp = d / f"series.{os.getpid()}.{os.urandom(3).hex()}.tmp"
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    for _ in range(10):
        try:
            os.replace(tmp, d / "series.json")
            return
        except PermissionError:
            time.sleep(0.05)
    tmp.unlink(missing_ok=True)
    raise SeriesError("series.json is busy; try again")


def update(slug: str, fn, root: Path | None = None) -> dict:
    """Read, change and save in one step, so two writers lose nothing of each other's."""
    data = load(slug, root)
    fn(data)
    save(data, root)
    return data


def create(title: str, premise: str, language: str = "", preset: str = "", episode_s: int = EPISODE_S,
           root: Path | None = None) -> dict:
    title, premise = " ".join((title or "").split())[:80], (premise or "").strip()[:8000]
    slug = slugify(title)
    if (folder(slug, root) / "series.json").exists():
        raise SeriesError(f"a series called '{title}' already exists")
    if not premise:
        raise SeriesError("say what the series is about")
    if not 20 <= int(episode_s) <= 300:
        raise SeriesError("an episode is 20-300 seconds")
    data = {"slug": slug, "title": title, "premise": premise, "language": language, "preset": preset,
            "episode_s": int(episode_s), "created": f"{datetime.now():%Y-%m-%d %H:%M}",
            "plan": {"logline": "", "episodes": []}, "cast": {}, "places": {}, "episodes": {}}
    save(data, root)
    return data


def all_series(root: Path | None = None) -> list[dict]:
    d = root or SERIES
    out = []
    for f in sorted(d.glob("*/series.json")) if d.is_dir() else []:
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda s: -float(s.get("updated") or 0))


# ---- the season plan ---------------------------------------------------------------
PLAN_PROMPT = """You are the head writer of a YouTube series. Plan the season.

SERIES: {title}
PREMISE: {premise}{made}
SPOKEN LANGUAGE: {language}
EPISODES: {count} ({first} to {last}), each {seconds} seconds (about {shots} shots of 5 seconds, one short line per shot).

Rules:
- Every episode is a complete mini-story a new viewer can follow: a hook in the first shot, one clear
  problem, a turn, and an ending that pays off (a punchline, a reveal or a cliffhanger into the next one).
- Episodes follow each other: what happens in one is remembered in the next, running jokes come back,
  and the season builds to a finale.
- A small fixed cast (2-6 main people). Give each person a fixed id, name, age, gender, look and one
  everyday outfit; these never change across the season. Few places, reused.
- Real-time action only, nothing a 5-second shot can't show; no famous characters or brands.
{script_rule}
Reply with ONLY one JSON object, no prose:
{{"logline": "...",
  "characters": [{{"id": "zoya", "name": "Zoya", "body": "8-year-old girl, round face, two braids", "outfit": "yellow school uniform", "voice": "bright, quick"}}],
  "places": [{{"id": "kitchen", "descriptor": "small tiled family kitchen, steel pots on the wall", "lighting": "warm morning light"}}],
  "episodes": [{{"n": 1, "title": "...", "synopsis": "3-5 sentences: who does what, in order", "ends_with": "the last moment"{script_field}}}]}}
{script}"""

SPLIT_RULE = ("- The writer gave you their own FULL SCRIPT below. Split it into the episodes in order, "
              "keeping every line of dialogue word for word, in its language; do not rewrite, translate or "
              "drop lines. Put each episode's part of the script in \"script\". Cut where a scene ends; add "
              "nothing but the episode titles, synopses and endings.")


def made_upto(data: dict) -> int:
    """The last episode that was started (made or being made). A new plan starts after it."""
    return max((int(k) for k, v in (data.get("episodes") or {}).items() if (v or {}).get("film")), default=0)


def plan_prompt(data: dict, count: int, script: str = "") -> str:
    if not 1 <= int(count) <= MAX_EPISODES:
        raise SeriesError(f"plan 1-{MAX_EPISODES} episodes")
    secs = int(data.get("episode_s") or EPISODE_S)
    k = made_upto(data)
    made = ""
    if k:
        rows = []
        for n in range(1, k + 1):
            ep, rec = planned(data, n), (data.get("episodes") or {}).get(str(n)) or {}
            what = " ".join(str(ep.get("synopsis") or rec.get("title") or "").split())[:300]
            rows.append(f"  Ep {n} \"{ep.get('title') or rec.get('title') or ''}\": {what}")
        made = (f"\nALREADY MADE (episodes 1-{k}; continue from here, keep their people, do not redo them):\n"
                + "\n".join(rows))
    return PLAN_PROMPT.format(made=made, first=k + 1, last=k + int(count),
        title=data["title"], premise=data["premise"], language=data.get("language") or "as the premise is written",
        count=int(count), seconds=secs, shots=max(1, secs // 5),
        script_rule=SPLIT_RULE if script else "",
        script_field=', "script": "this episode\'s lines, word for word"' if script else "",
        script=f"\nFULL SCRIPT:\n{script.strip()}\n" if script else "")


def parse_plan(reply: str) -> dict:
    i, j = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[i:j + 1]) if 0 <= i < j else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("episodes"), list) or not data["episodes"]:
        raise SeriesError(f"the writer did not return a season plan: {reply[:200]}")
    eps = []
    for k, e in enumerate(data["episodes"], 1):
        if not isinstance(e, dict):
            continue
        eps.append({"n": len(eps) + 1, "title": str(e.get("title") or f"Episode {k}")[:80],
                    "synopsis": str(e.get("synopsis") or "").strip(), "ends_with": str(e.get("ends_with") or ""),
                    "script": str(e.get("script") or "").strip()})
    return {"logline": str(data.get("logline") or ""), "episodes": eps,
            "characters": [c for c in data.get("characters") or [] if isinstance(c, dict) and c.get("id")],
            "places": [p for p in data.get("places") or [] if isinstance(p, dict) and p.get("id")]}


def apply_plan(data: dict, plan: dict) -> None:
    """Keep the plan; its people and places join the series cast (pictures come later)."""
    k = made_upto(data)
    keep = [e for e in (data.get("plan") or {}).get("episodes") or [] if int(e.get("n") or 0) <= k]
    new = [dict(e, n=k + i) for i, e in enumerate(plan["episodes"], 1)]
    data["plan"] = {"logline": plan["logline"] or (data.get("plan") or {}).get("logline") or "",
                    "episodes": keep + new}
    for c in plan["characters"]:
        cid = _id(c.get("id"))
        if cid and cid not in data["cast"]:
            data["cast"][cid] = {"name": str(c.get("name") or cid), "body": str(c.get("body") or ""),
                                 "outfit": str(c.get("outfit") or ""), "voice": str(c.get("voice") or ""),
                                 "tier": "main", "photo": ""}
    for p in plan["places"]:
        lid = _id(p.get("id"))
        if lid and lid not in data["places"]:
            data["places"][lid] = {"descriptor": str(p.get("descriptor") or lid),
                                   "lighting": str(p.get("lighting") or ""), "photo": ""}


def _id(v: object) -> str:
    s = str(v or "")
    return s if re.fullmatch(r"[A-Za-z0-9_\-]{1,48}", s) else ""


# ---- episodes ----------------------------------------------------------------------
def planned(data: dict, n: int) -> dict:
    for e in (data.get("plan") or {}).get("episodes") or []:
        if int(e.get("n") or 0) == n:
            return e
    return {}


def next_number(data: dict, projects: Path | None = None) -> int:
    """The first episode not made yet (a failed or stopped one counts as not made)."""
    made = {int(k) for k, v in (data.get("episodes") or {}).items()
            if episode_status(v, projects) in ("done", "making")}
    n = 1
    while n in made:
        n += 1
    return n


def episode_status(rec: dict, projects: Path | None = None) -> str:
    """done / making / failed, read from the episode film's own state.json."""
    film = str((rec or {}).get("film") or "")
    if not film or projects is None:
        return str((rec or {}).get("status") or "")
    try:
        st = json.loads((projects / film / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "failed"
    if st.get("stage") == "assembled":
        return "done"
    from .studio import driver_alive
    return "making" if driver_alive(st.get("driver_pid")) else "stopped"


def episode_title(data: dict, n: int) -> str:
    t = planned(data, n).get("title") or ""
    return f"{data['title']} Ep {n:02d}" + (f" - {t}" if t else "")


def episode_idea(data: dict, n: int, notes: str = "") -> str:
    """What the writer gets for episode n: the episode itself, then the series so far.
    A split script goes in as the script (its lines are then kept word for word)."""
    ep = planned(data, n)
    parts = []
    if ep.get("script"):
        parts.append(ep["script"])
    else:
        head = f"Episode {n} of \"{data['title']}\"" + (f": {ep['title']}" if ep.get("title") else "") + "."
        body = ep.get("synopsis") or ""
        if not body and not notes:
            body = f"The next episode. {data['premise']}"
        parts.append(" ".join(x for x in (head, body, f"It ends with: {ep['ends_with']}" if ep.get("ends_with") else "")
                              if x))
    if notes.strip():
        parts.append(f"Notes for this episode: {notes.strip()}")
    parts.append(context(data, n))
    return "\n\n".join(p for p in parts if p)


def context(data: dict, n: int) -> str:
    """The series memory: premise, who is who, what happened, what comes next."""
    lines = [f"SERIES MEMORY (this is episode {n}; keep everything consistent with it):",
             f"- The show: {data.get('plan', {}).get('logline') or data['premise']}"]
    cast = data.get("cast") or {}
    if cast:
        lines.append("- The people, always the same names, ages, looks and outfits: " + "; ".join(
            f"{c.get('name') or cid} ({cid}): {c.get('body')}, wearing {c.get('outfit') or 'everyday clothes'}"
            for cid, c in list(cast.items())[:10]))
    earlier = []
    for k in range(max(1, n - BACK), n):
        ep, rec = planned(data, k), (data.get("episodes") or {}).get(str(k)) or {}
        what = ep.get("synopsis") or rec.get("idea") or ""
        if what or ep.get("title"):
            earlier.append(f"  Ep {k} \"{ep.get('title') or rec.get('title') or ''}\": {' '.join(what.split())[:500]}"
                           + (f" Ended: {ep['ends_with']}" if ep.get("ends_with") else ""))
    if earlier:
        lines.append("- Already happened (do not retell or repeat these lines; build on them):")
        lines += earlier
    nxt = planned(data, n + 1)
    if nxt.get("synopsis"):
        lines.append(f"- Next episode will be \"{nxt.get('title')}\": {' '.join(nxt['synopsis'].split())[:300]} "
                     "Leave room for it; do not play it out now.")
    return "\n".join(lines)


def mark(data: dict, n: int, **fields: object) -> None:
    rec = dict((data.get("episodes") or {}).get(str(n)) or {})
    rec.update({k: v for k, v in fields.items() if v is not None})
    data.setdefault("episodes", {})[str(n)] = rec


# ---- the same faces every episode ----------------------------------------------------
def seed_cast(eng: Engine, pid: str, data: dict, root: Path | None = None) -> list[str]:
    """Put the series' people and places into a new episode before its story is
    written: same ids, looks and pictures. Returns the ids added."""
    d = folder(data["slug"], root)
    added = []
    for cid, c in (data.get("cast") or {}).items():
        try:
            eng.create_character(pid, cid, str(c.get("name") or cid), str(c.get("body") or cid),
                                 tier=str(c.get("tier") or "main"), outfit=str(c.get("outfit") or "everyday clothes"))
            photo = d / str(c.get("photo") or "") if c.get("photo") else None
            if photo and photo.is_file():
                eng.upload_character_refs(pid, cid, [photo])
            added.append(cid)
        except EngineError as e:
            log.warning("series cast %s not added: %s", cid, e)
    for lid, p in (data.get("places") or {}).items():
        try:
            eng.create_location(pid, lid, str(p.get("descriptor") or lid), str(p.get("lighting") or ""))
            photo = d / str(p.get("photo") or "") if p.get("photo") else None
            if photo and photo.is_file():
                eng.upload_location_refs(pid, lid, [photo])
            added.append(lid)
        except EngineError as e:
            log.warning("series place %s not added: %s", lid, e)
    if added:
        log.info("series cast carried in: %s", ", ".join(added))
    return added


def harvest_cast(data: dict, bible: dict, workdir: Path, root: Path | None = None,
                 photos: dict[str, str] | None = None) -> list[str]:
    """After an episode's casting: keep every person and place it has, with the
    picture casting made (or the photo you gave), for the episodes after it."""
    d = folder(data["slug"], root)
    (d / "cast").mkdir(parents=True, exist_ok=True)
    got = []

    def rows(key: str) -> list[dict]:
        v = bible.get(key) or []
        return [r for r in (v.values() if isinstance(v, dict) else v) if isinstance(r, dict)]

    def keep_photo(src: Path | None, name: str) -> str:
        if not src or not src.is_file():
            return ""
        dst = d / "cast" / f"{name}{src.suffix.lower() or '.png'}"
        shutil.copyfile(src, dst)
        return f"cast/{dst.name}"

    for c in rows("characters"):
        cid = _id(c.get("id"))
        if not cid or cid == "product":
            continue
        rec = data["cast"].setdefault(cid, {"name": str(c.get("name") or cid), "body": str(c.get("body") or ""),
                                            "outfit": str(c.get("outfit") or ""), "tier": "main", "photo": ""})
        if not rec.get("photo"):
            src = Path(photos[cid]) if photos and photos.get(cid) else layout.cast(workdir) / f"{cid}.png"
            rec["photo"] = keep_photo(src, cid)
            if rec["photo"]:
                got.append(cid)
    for p in rows("locations"):
        lid = _id(p.get("id"))
        if not lid:
            continue
        rec = data["places"].setdefault(lid, {"descriptor": str(p.get("descriptor") or lid),
                                              "lighting": str(p.get("lighting") or ""), "photo": ""})
        if not rec.get("photo"):
            rec["photo"] = keep_photo(layout.cast(workdir) / f"loc_{lid}.png", f"loc_{lid}")
            if rec["photo"]:
                got.append(lid)
    return got
