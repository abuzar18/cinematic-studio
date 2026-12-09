"""Prompt history: every idea, script, picture prompt and language change you give,
kept in order, so the next film can carry on from the earlier ones.

Two places:
- <repo>\\history\\prompts.jsonl: one line per prompt, newest last (git-ignored).
  The Studio's Recent prompts list reads it.
- state.json "history" of a film made with --after <earlier film>: the earlier
  films' prompts, titles and cast, oldest first. It goes into the idea the engine
  gets, so every writer (story, scenes, shot prompts) sees what happened before.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path

from . import config

log = logging.getLogger("kino.history")

HISTORY = config.REPO / "history"
KINDS = ("film", "quick", "picture", "dub", "dub-video")
MAX_TEXT = 20000            # a whole script fits
KEEP_BACK = 5               # earlier films carried into a new one
PROMPT_CHARS = 900          # of each earlier prompt, inside the new film's idea


def _file(root: Path | None = None) -> Path:
    return (root or HISTORY) / "prompts.jsonl"


def add(kind: str, text: str, root: Path | None = None, **meta: object) -> dict:
    """Record one prompt. Never raises: a history write must not stop a film."""
    rec = {"ts": time.time(), "when": f"{datetime.now():%Y-%m-%d %H:%M}", "kind": kind,
           "text": str(text or "")[:MAX_TEXT], **{k: v for k, v in meta.items() if v not in (None, "", [])}}
    try:
        f = _file(root)
        f.parent.mkdir(parents=True, exist_ok=True)
        # one write call per line in append mode: lines from two processes never interleave
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        log.warning("prompt history not saved: %s", e)
    return rec


def recent(n: int = 30, kind: str = "", root: Path | None = None) -> list[dict]:
    """The newest n prompts, newest first. Broken lines are skipped."""
    f = _file(root)
    if not f.is_file():
        return []
    out = []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and (not kind or rec.get("kind") == kind):
            out.append(rec)
    return out[::-1][:max(0, n)]


def chain(prev_state: dict, prev_cast: list[dict] | None = None) -> list[dict]:
    """The history a film made after `prev_state` inherits: everything the earlier
    film carried, plus the earlier film itself. Oldest first, at most KEEP_BACK."""
    items = [h for h in (prev_state.get("history") or []) if isinstance(h, dict)]
    items.append({"title": str(prev_state.get("title") or ""), "prompt": str(prev_state.get("idea") or ""),
                  "language": str(prev_state.get("language") or ""),
                  "cast": [c for c in (prev_cast or []) if isinstance(c, dict)][:8]})
    return items[-KEEP_BACK:]


def cast_of(bible: dict) -> list[dict]:
    """Name and look of each cast member from an engine bible, for continuity."""
    chars = bible.get("characters") or {}
    rows = chars.values() if isinstance(chars, dict) else chars
    out = []
    for c in rows:
        if isinstance(c, dict) and c.get("id") and c.get("id") != "product":
            out.append({"id": str(c["id"]), "name": str(c.get("name") or c["id"]),
                        "look": " ".join(str(c.get(k) or "") for k in ("body", "outfit")).strip()[:240]})
    return out


def block(items: list[dict]) -> str:
    """The text added to a new film's idea. Earlier lines are context, not a script
    to repeat: a writer that copied old dialogue would undo the point."""
    if not items:
        return ""
    parts = ["EARLIER IN THIS SERIES (oldest first). This film continues it: keep the same people with "
             "the same names, ages, looks and voices, remember what already happened, and do not retell "
             "or repeat earlier lines."]
    for i, h in enumerate(items, 1):
        text = " ".join(str(h.get("prompt") or "").split())
        if len(text) > PROMPT_CHARS:
            text = text[:PROMPT_CHARS].rsplit(" ", 1)[0] + " ..."
        head = f"{i}. \"{h.get('title') or 'untitled'}\""
        if h.get("language"):
            head += f" ({h['language']})"
        parts.append(f"{head}: {text}")
        cast = "; ".join(f"{c.get('name')}: {c.get('look')}" if c.get("look") else str(c.get("name"))
                         for c in h.get("cast") or [])
        if cast:
            parts.append(f"   People: {cast}")
    return "\n".join(parts)
