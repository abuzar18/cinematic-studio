"""How a person's fixed look is worded for the picture and video models.

Measured on Behind the Silence (5 Dec 2026), from the prompts the video model
actually received (ComfyUI history):

* 32 of 50 prompts said "no glasses" for Ayesha, and Ayesha came out wearing
  glasses (s01_015). LTX runs at cfg 1.0 with an empty negative prompt, so a word
  in the prompt is a word the model draws: "no glasses" puts glasses in the
  picture, "a coat with no name on it" puts a name on the coat. Looks therefore
  carry only what IS there.
* Mehwish's look note ("thin metal-rimmed glasses") replaced her whole script
  description, so 26 of 37 prompts gave her no age, hair or clothes and she came
  out older; a note is now added to the script's look, never instead of it.
* Her outfit was "as in the reference photos", and one photo showed a purple
  shawl: her avatar plates and every shot put her in it. The outfit now comes
  from the look's clothing words; the photos are only for the face.
"""
from __future__ import annotations

import re

# a clause that only says what is NOT there: "no glasses", "without makeup"
_NEG_CLAUSE = re.compile(r"^\s*(?:no|without|not|never|zero)\b", re.I)
# "plain coat with no name or text on it" -> "plain coat"
_NEG_TAIL = re.compile(r"\s+(?:with\s+no|without|and\s+no|but\s+no|no)\s+[^,;]*", re.I)

CLOTHES = re.compile(
    r"\b(coat|lab coat|scrubs|kurta|kurti|shalwar|salwar|kameez|dupatta|shawl|hijab|abaya|saree|sari|"
    r"lehenga|sherwani|waistcoat|shirt|t-shirt|tee|blouse|top|sweater|jumper|hoodie|cardigan|jacket|blazer|"
    r"suit|tie|uniform|dress|gown|skirt|jeans|trousers|pants|shorts|apron|cap|hat|scarf|sneakers|shoes|"
    r"sandals|boots|frock|pyjamas?|nightdress|overalls)\b", re.I)


def _clauses(look: str) -> list[str]:
    return [c.strip() for c in re.split(r"[,;]", look or "") if c.strip()]


def positive_look(look: str) -> str:
    """The look with every 'no X' / 'without X' left out."""
    out = []
    for c in _clauses(look):
        if _NEG_CLAUSE.match(c):
            continue
        c = _NEG_TAIL.sub("", c).strip()
        if c:
            out.append(c)
    return ", ".join(out).strip(" .")


def split_look(look: str) -> tuple[str, str]:
    """(face and body, clothes) of a look; clothes "" when it names none."""
    body, clothes = [], []
    for c in _clauses(positive_look(look)):
        # "clinical psychologist: long dark hair" keeps the part after the colon as body
        (clothes if CLOTHES.search(c) else body).append(c)
    return ", ".join(body), ", ".join(clothes)


def merge_look(script_look: str, note: str) -> str:
    """A look note adds to the script's own description of the person."""
    script_look, note = (script_look or "").strip(" ,.;"), (note or "").strip(" ,.;")
    if not note:
        return script_look
    if not script_look or note.lower() in script_look.lower():
        return script_look or note
    return f"{script_look}, {note}"
