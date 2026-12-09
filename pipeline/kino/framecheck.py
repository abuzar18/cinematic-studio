"""Look at every opening frame with a vision model BEFORE its shot is animated.

Why (4 Dec 2026, user request): face and pose problems were found only after
the render, and each costs a re-render of minutes. The opening frame is a
still (about 30 s to make) and, since setup\\12, the exact first frame of the
clip: a wrong frame means a wrong shot. A vision model can see what the
ArcFace score cannot: two copies of one person, the wrong person on the
left, hands hidden, a name printed on a coat, a stiff portrait instead of the
start of the action.

How: the driver sets the engine's keyframes gate to manual. The engine then
makes every opening frame it can (all but match cuts, which need the shot
before) and pauses. Each frame goes to the vision model with each person's own
picture and the shot's plan, and a fixed checklist comes back as JSON. Only
structured findings count (vision models over-report in free text):
  - wrong head count, a person twice, a face that is not the person,
    text or logos, a posed portrait. Hands hidden in a medium or wider shot
    are recorded as a note only (no remake).
A face-only miss is made again with new seeds (the engine keeps the best
likeness); anything else gets its image prompt rewritten from the findings
(promptcraft.fix_block_request) and imported, then made again. Up to
`[film] frame_rounds` rounds; then the driver continues to the render.

Vision: Gemini (the free AI Studio key, already used as a writer) first, the
local Ollama qwen3-vl:8b second (on the CPU: nothing renders at the gate, but
the engine's picture model may still hold the GPU). Neither available = the
check is skipped and the film goes on as before.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import promptcraft
from .engine import Engine, EngineError

log = logging.getLogger("kino.framecheck")

ASK = """You check the FIRST FRAME of one shot of a photorealistic live-action film before it is animated.
Picture 1 is the frame. {refs_line}
The shot: {plan}
The frame was made from this description: {image_prompt}

Look carefully and answer with JSON only, no other text:
{{"people_count": <number of people you can see>,
 "same_person_twice": <true if two people in the frame look like copies of the same person>,
 "faces": {{{faces}}},{product_field}
 "left_to_right": [<names of the people from left to right, as far as you can tell>],
 "hands": "<visible | hidden | not in frame>",
 "text_or_logo": <true if any readable text, letters, name tag or logo is visible>,
 "posed_portrait": <true if the people pose for a photo instead of being in the middle of the action>,
 "problems": [<short notes of anything else clearly wrong: extra fingers, a merged body, wrong clothes>]}}
For "faces" answer "yes" if the face is clearly the same person as in their picture, "no" if it is clearly
someone else, "unsure" otherwise.{product_note}"""

PRODUCT_FIELD = '\n "product": "<yes | no | unsure>",'
PRODUCT_NOTE = ('\nFor "product" answer "yes" if {product} has the same shape, colour and label as in its picture, '
                '"no" if it is clearly different or missing, "unsure" otherwise. The product\'s own label is '
                'not "text_or_logo"; count only other text.')


# ------------------------------------------------------------ vision clients

class GeminiVision:
    name = "gemini"

    def __init__(self, key: str, models=None, timeout_s: int = 120) -> None:
        from .writers import GEMINI_BASE, GEMINI_FREE_MODELS
        self.key, self.base = key, GEMINI_BASE
        self.models, self.timeout_s = list(models or GEMINI_FREE_MODELS), timeout_s

    def see(self, prompt: str, images: list[bytes]) -> str:
        content = [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(b).decode()}}
            for b in images]
        errors = []
        for model in self.models:
            body = {"model": model, "messages": [{"role": "user", "content": content}]}
            req = urllib.request.Request(self.base + "/chat/completions", method="POST",
                                         data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json",
                                                  "Authorization": f"Bearer {self.key}"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                    out = json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                errors.append(f"{model}: HTTP {e.code}")
                continue
            except (OSError, ValueError) as e:
                errors.append(f"{model}: {e}")
                continue
            text = str(((out.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            if text.strip():
                return text
        raise RuntimeError("gemini vision: " + "; ".join(errors))


class OllamaVision:
    name = "ollama"

    def __init__(self, model: str = "qwen3-vl:8b", url: str = "http://127.0.0.1:11434", timeout_s: int = 900) -> None:
        self.model, self.url, self.timeout_s = model, url, timeout_s

    def see(self, prompt: str, images: list[bytes]) -> str:
        body = {"model": self.model, "stream": False, "think": False,
                "options": {"num_gpu": 0, "num_ctx": 8192},
                "messages": [{"role": "user", "content": prompt,
                              "images": [base64.b64encode(b).decode() for b in images]}]}
        req = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
            out = json.loads(r.read().decode("utf-8"))
        return str((out.get("message") or {}).get("content") or "")


def vision_client(gemini_key: str, ollama_model: str = "qwen3-vl:8b"):
    """Gemini when there is a key, else Ollama's vision model when it is served, else None."""
    if gemini_key:
        return GeminiVision(gemini_key)
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=3) as r:
            names = [m.get("name") for m in json.loads(r.read().decode("utf-8")).get("models") or []]
        if ollama_model in names:
            return OllamaVision(ollama_model)
    except (OSError, ValueError):
        pass
    return None


# ------------------------------------------------------------ judging

def verdict(found: dict, expected: list[str], shot: dict) -> list[str]:
    """The problems that count, from the model's structured answer."""
    out = []
    n = found.get("people_count")
    if isinstance(n, int) and expected and n != len(expected):
        out.append(f"there are {n} people in the frame, the shot needs exactly {len(expected)}: {', '.join(expected)}")
    if found.get("same_person_twice") is True:
        out.append("two people look like copies of the same person: give each their own face, hair and the "
                   "visible difference from their picture")
    faces = found.get("faces") if isinstance(found.get("faces"), dict) else {}
    wrong = [name for name, v in faces.items() if str(v).lower() == "no"]
    if wrong:
        out.append(f"the face of {', '.join(wrong)} is not the person in their picture")
    if str(found.get("product") or "").lower() == "no":
        out.append("the product is missing or does not match its photos: show it clearly, with its exact shape, "
                   "colour and label")
    if found.get("text_or_logo") is True:
        out.append("text, a name tag or a logo is visible: no text, letters or logos anywhere")
    # hidden hands are only a note (notes()): remaking a frame for them cost minutes a
    # frame on Behind the Silence and changed nothing about the faces
    action = str(shot.get("primary_action") or "").lower()
    if found.get("posed_portrait") is True and "camera" not in action:
        out.append("it looks like a posed portrait: show the first instant of the action instead: "
                   + (shot.get("primary_action") or ""))
    return out


def notes(found: dict, shot: dict) -> list[str]:
    """What is worth knowing but not worth making the frame again for."""
    big = str(shot.get("shot_size")) not in promptcraft.CLOSE
    if big and str(found.get("hands") or "").lower() == "hidden":
        return ["the hands are hidden"]
    return []


def parse(reply: str) -> dict:
    objs = promptcraft.json_objects(reply or "")
    return objs if isinstance(objs, dict) else {}


def plan_text(shot: dict, names: dict[str, str]) -> str:
    who = []
    for c in shot.get("characters") or []:
        if isinstance(c, dict) and c.get("id"):
            who.append(names.get(str(c["id"]), str(c["id"])))
    return (f"{str(shot.get('shot_size') or '').replace('_', ' ')}, people: {', '.join(who) or 'none'}; "
            f"action: {shot.get('primary_action') or ''}")


# ------------------------------------------------------------ the gate

def frame_bytes(eng: Engine, pid: str, sid: str) -> bytes | None:
    try:
        return eng.opening_frame(pid, sid)
    except EngineError:
        return None


def wait_new_frame(eng: Engine, pid: str, sid: str, old: bytes, timeout_s: int = 900) -> bytes | None:
    """The frame once it differs from `old` (made again in the background)."""
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        time.sleep(10)
        now = frame_bytes(eng, pid, sid)
        if now and now != old:
            return now
    return None


def stored_blocks(folder: Path) -> dict[str, str]:
    """The prompts promptcraft wrote and imported, by label."""
    out = {}
    for p in sorted(folder.glob("blocks_*.json")):
        try:
            out.update(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return out


def review(eng: Engine, vision, writer, state: dict, pictures: dict[str, str], prompts_folder: Path,
           folder: Path, rounds: int = 2) -> dict:
    """Check every opening frame the engine made at the keyframes gate; fix what fails.
    pictures = {cast id: path of their truest picture}. Returns a report."""
    pid = state["pid"]
    folder.mkdir(parents=True, exist_ok=True)
    rows = eng.shots(pid)
    shots = {str(r.get("shot_id")): (r.get("json") if isinstance(r.get("json"), dict) else {}) for r in rows}
    bible = eng.bible(pid)
    names = {cid: str((rec or {}).get("name") or cid) for cid, rec in (bible.get("characters") or {}).items()}
    kinds = promptcraft.subject_kinds(bible.get("characters") or {}, state.get("photo_cast"))
    blocks = stored_blocks(prompts_folder)
    report = {}
    for sid in [str(x) for x in eng.frames_to_look_at(pid)]:
        shot = shots.get(sid, {})
        ids = [str(c.get("id")) for c in shot.get("characters") or [] if isinstance(c, dict) and c.get("id")]
        people = [names.get(i, i) for i in promptcraft.people_in(ids, kinds)]
        product = next((names.get(i, i) for i in ids if kinds.get(i) == "product"), "")
        refs = [(names.get(i, i), Path(pictures[i]).read_bytes()) for i in ids if i in pictures and Path(pictures[i]).is_file()]
        label = f"Opening image (for Shot {sid})"
        history = []
        frame = frame_bytes(eng, pid, sid)
        for n in range(rounds + 1):
            if not frame:
                break
            refs_line = " ".join(f"Picture {k + 2} is {name}." for k, (name, _) in enumerate(refs))
            ask = ASK.format(refs_line=refs_line or "There are no reference pictures.",
                             plan=plan_text(shot, names), image_prompt=blocks.get(label, "(not known)"),
                             faces=", ".join(f'"{p}": "yes|no|unsure"' for p in people),
                             product_field=PRODUCT_FIELD if product else "",
                             product_note=PRODUCT_NOTE.format(product=product) if product else "")
            try:
                found = parse(vision.see(ask, [frame] + [b for _, b in refs]))
            except Exception as e:  # noqa: BLE001 - a frame that cannot be checked goes on as it is
                log.warning("%s: vision check failed (%s)", sid, str(e)[:200])
                break
            problems = verdict(found, people, shot)
            (folder / f"{sid}_r{n}.png").write_bytes(frame)
            history.append({"round": n, "found": found, "problems": problems, "notes": notes(found, shot)})
            log.info("frame %s round %d: %s", sid, n, "; ".join(problems) or "ok")
            if not problems or n == rounds:
                break
            face_only = all(p.startswith("the face of") for p in problems)
            if not face_only and writer is not None and label in blocks:
                new = writer.write(promptcraft.fix_block_request(label, blocks[label], problems, shot, names), folder)
                new = re.sub(r"^\s*Opening image \(for Shot\s+[\w-]+\)\s*:\s*", "", new.strip(), flags=re.I)
                shot_label = f"Shot {sid}"
                if new and shot_label in blocks:
                    new = new.rstrip() + promptcraft.head_count(shot, names, kinds)
                    res = eng.import_prompts(pid, f"{shot_label}: {blocks[shot_label]}\n\n{label}: {new}")
                    if sid in (res.get("saved") or []):
                        blocks[label] = new
                        history[-1]["new_prompt"] = new
            try:
                eng.opening_frame_again(pid, sid)
            except EngineError as e:
                log.warning("%s: frame not made again (%s)", sid, e)
                break
            frame = wait_new_frame(eng, pid, sid, frame)
        report[sid] = history
    (folder / "frame_check.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    bad = [sid for sid, h in report.items() if h and h[-1]["problems"]]
    log.info("frame check: %d frame(s) looked at, %d still with notes%s", len(report), len(bad),
             f" ({', '.join(bad)})" if bad else "")
    return {"checked": len(report), "left": bad}
