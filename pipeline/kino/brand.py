"""Brand kits: named sets of extras a video can start from.

One kit per brand: yours, and one for each client you make videos for. A kit holds a
watermark picture and @handle, a channel icon end card, subtitles style, music and
so on (any kino.extras setting). Nothing is added unless you ask:

  * a kit marked as the default is used for new videos that do not say otherwise;
  * a film (--brand-kit <name>, or the Studio's Brand kit menu) or a series can pick
    another kit, or "none";
  * with no default kit, videos get no kit unless one is picked.

Order for a new film: its kit < the series' extras < the film's own flags.

Kept in brand\\<kit>\\kit.json with the kit's pictures next to it, and the default's
name in brand\\default.txt (git-ignored: these are yours and your clients').
A removed kit is moved to brand\\.removed\\, not deleted.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path

from . import config

log = logging.getLogger("kino.brand")

BRAND = config.REPO / "brand"
NONE = "none"


class BrandError(ValueError):
    """A kit that does not exist, or a name that cannot be used."""


def _root(root: Path | None) -> Path:
    return root or BRAND


def slug_of(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")[:40]
    if not s or s == NONE or s.startswith("."):
        raise BrandError("give the kit a name (letters or numbers), e.g. \"My channel\" or \"Dr Rabia clinic\"")
    return s


def folder(slug: str, root: Path | None = None) -> Path:
    """The kit's own folder (its pictures live here)."""
    return _root(root) / slug_of(slug)


def _migrate(root: Path) -> None:
    """The first version kept one kit in brand\\brand.json; it becomes the kit "My brand"."""
    old = root / "brand.json"
    if not old.is_file():
        return
    try:
        extras = json.loads(old.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        extras = {}
    if isinstance(extras, dict) and extras:
        kit = root / "my-brand"
        kit.mkdir(parents=True, exist_ok=True)
        # its pictures already sit in brand\ (logo.png ...): keep pointing at them
        _write(kit / "kit.json", {"name": "My brand", "extras": extras})
        if not (root / "default.txt").is_file():
            (root / "default.txt").write_text("my-brand", encoding="utf-8")
        log.info("brand kit moved to brand\\my-brand and set as the default")
    old.replace(root / "brand.json.old")


def _write(f: Path, data: dict) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.stem}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)


def _read(slug: str, root: Path) -> dict | None:
    f = root / slug / "kit.json"
    if not f.is_file():
        return None
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("brand kit %s not read: %s", slug, e)
        return None
    if not isinstance(d, dict):
        return None
    return {"slug": slug, "name": str(d.get("name") or slug), "extras": d.get("extras") or {}}


def kits(root: Path | None = None) -> list[dict]:
    """Every kit: slug, name, extras, default (True for the default one)."""
    r = _root(root)
    if not r.is_dir():
        return []
    _migrate(r)
    dflt = default(r)
    out = []
    for d in sorted(r.iterdir()):
        if d.is_dir() and not d.name.startswith("."):
            k = _read(d.name, r)
            if k:
                k["default"] = k["slug"] == dflt
                out.append(k)
    return out


def get(name: str, root: Path | None = None) -> dict:
    r = _root(root)
    _migrate(r) if r.is_dir() else None
    k = _read(slug_of(name), r)
    if not k:
        names = ", ".join(x["name"] for x in kits(r)) or "none yet"
        raise BrandError(f"no brand kit '{name}' (kits: {names})")
    return k


def default(root: Path | None = None) -> str:
    """The default kit's slug, or "" when none is set (or it was removed)."""
    f = _root(root) / "default.txt"
    try:
        slug = f.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return slug if slug and (_root(root) / slug / "kit.json").is_file() else ""


def set_default(name: str, root: Path | None = None) -> None:
    """Make a kit the default ("" or "none": no default kit)."""
    r = _root(root)
    r.mkdir(parents=True, exist_ok=True)
    slug = "" if name in ("", NONE) else get(name, r)["slug"]
    (r / "default.txt").write_text(slug, encoding="utf-8")


def save(name: str, extras: dict, root: Path | None = None, title: str = "") -> dict:
    """Create or update a kit. title renames it (its folder and slug stay)."""
    r = _root(root)
    slug = slug_of(name)
    old = _read(slug, r) if r.is_dir() else None
    shown = (title or (old or {}).get("name") or name).strip()[:60]
    _write(r / slug / "kit.json", {"name": shown, "extras": extras})
    return {"slug": slug, "name": shown, "extras": extras, "default": default(r) == slug}


def remove(name: str, root: Path | None = None) -> Path:
    """Move a kit to brand\\.removed\\ (nothing is deleted). Films made with it keep
    their own copies of its pictures."""
    r = _root(root)
    slug = get(name, r)["slug"]
    dest = r / ".removed" / f"{slug}-{time.strftime('%Y%m%d-%H%M%S')}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    (r / slug).replace(dest)
    if default(r) == "" and (r / "default.txt").is_file():
        (r / "default.txt").write_text("", encoding="utf-8")
    return dest


def resolve(choice: str | None, root: Path | None = None) -> tuple[str, dict]:
    """(slug, extras) of the kit a video uses. choice: None or "" = the default kit
    (none when there is no default), "none" = no kit, else a kit's name."""
    r = _root(root)
    if choice == NONE:
        return "", {}
    if not choice:
        if not r.is_dir():
            return "", {}
        _migrate(r)
        slug = default(r)
        return (slug, (_read(slug, r) or {}).get("extras") or {}) if slug else ("", {})
    k = get(choice, r)
    return k["slug"], k["extras"]


def overlay(base: dict | None, top: dict | None) -> dict:
    """base with every setting of top that is not left at its default laid over it
    (a series' extras saved with defaults must not wipe the kit's watermark)."""
    from .extras import Extras
    defaults = Extras().to_dict()
    out = dict(base or {})
    for k, v in (top or {}).items():
        if k in defaults and v != defaults[k]:
            out[k] = v
    return out
