"""Are our changes to the Kinoloom engine still in place?

Three setup scripts edit files inside E:\\Kinoloom. The engine can undo them without
a word: its settings page saves the whole in-memory config back to settings.yaml,
so a setting changed there while the engine still runs the old config puts the old
value back (seen 3 Dec 2026: evict_keep_conditioning was true again three hours
after setup\\11 set it to false). An engine update would replace the .py files too.

missing() lists what is gone and the script that puts it back. Reading a few files
takes milliseconds; nothing here changes the engine.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("kino.enginecheck")

ROOT = Path(os.environ.get("KINO_ENGINE_ROOT", r"E:\Kinoloom"))

# (file under the engine root, text that must be in it, what it does, script that sets it)
CHECKS = (
    ("tool/settings.yaml", "evict_keep_conditioning: false",
     "idle engine parts give their RAM back", r"setup\11-engine-tune.ps1 -Apply"),
    ("tool/chain_studio.py", "setup\\11-engine-tune.ps1",
     "continuous takes render at 720p", r"setup\11-engine-tune.ps1 -Apply"),
    ("tool/chain_studio.py", "LTX_CAST_LINE = False",
     "no cast sentence in every shot (stops people appearing twice)", r"setup\10-engine-castline.ps1 -Apply"),
    ("tool/settings.yaml", "key_image_candidates: 3",
     "three opening-frame candidates per take", r"setup\11-engine-tune.ps1 -Apply"),
    ("tool/settings.yaml", "key_image_min_likeness: 0.4",
     "opening frames must look like the cast (likeness 0.40)", r"setup\11-engine-tune.ps1 -Apply"),
    ("tool/chain_graphs.py", "setup\\12-ltx-start-frame.ps1",
     "LTX shots start on their opening frame (faces kept)", r"setup\12-ltx-start-frame.ps1 -Apply"),
    ("tool/prompt_check.py", "setup\\13-prompt-craft.ps1",
     "shot prompts ask for acting, timing and natural hands", r"setup\13-prompt-craft.ps1 -Apply"),
    ("tool/movie_prompts.py", "setup\\13-prompt-craft.ps1",
     "opening images show the start of the action, not a portrait", r"setup\13-prompt-craft.ps1 -Apply"),
    ("tool/video_models_user.json", "ltx25_s6_cq_720",
     "the 720p LTX model", r"setup\06-ltx-720p.ps1"),
)


def missing(root: Path | None = None) -> list[str]:
    """One line per engine change that is gone (empty when all are in place or the
    engine folder is not there at all)."""
    root = root or ROOT
    if not (root / "tool").is_dir():
        return []
    out = []
    for rel, text, what, fix in CHECKS:
        try:
            ok = text in (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            ok = False
        if not ok:
            out.append(f"{what}: missing in {rel}; run {fix}, then restart the engine")
    return out


def warn(root: Path | None = None) -> list[str]:
    """missing(), each line also logged as a warning."""
    gone = missing(root)
    for line in gone:
        log.warning("engine change undone: %s", line)
    return gone
