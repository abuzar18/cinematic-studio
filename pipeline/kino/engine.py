"""Thin HTTP client for the Kinoloom control room (FastAPI on :8080). Stdlib only."""

from __future__ import annotations

import http.client
import json
import logging
import mimetypes
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger("kino.engine")

# project states the director leaves a run in
FINISHED = {"done"}
NEEDS_YOU = {"gate_pending"}
STOPPED = {"error", "stopped"}


class EngineError(RuntimeError):
    """The engine refused a request or could not be reached."""


class Engine:
    def __init__(self, base_url: str, timeout_s: int = 120) -> None:
        self.base = base_url.rstrip("/")
        self.timeout = timeout_s

    # ---- transport -------------------------------------------------------
    def _call(self, method: str, path: str, body: dict | None = None,
              query: dict | None = None) -> Any:
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        log.debug("%s %s", method, path)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            raise EngineError(f"{method} {path} -> HTTP {e.code}: {detail}") from e
        except urllib.error.URLError as e:
            raise EngineError(
                f"engine not reachable at {self.base} ({e.reason}). Start E:\\Kinoloom\\start.bat") from e
        except (TimeoutError, ConnectionError, http.client.HTTPException) as e:
            # a reply that stops halfway (engine busy or restarting) is not a URLError
            raise EngineError(f"{method} {path}: no complete reply from the engine ({e})") from e
        try:
            out = json.loads(raw) if raw else {}
        except json.JSONDecodeError as e:
            raise EngineError(f"{method} {path}: not a JSON reply: {raw[:200]!r}") from e
        if isinstance(out, dict) and out.get("ok") is False:
            raise EngineError(f"{method} {path}: {out.get('error') or out}")
        return out

    # ---- API -------------------------------------------------------------
    def health(self) -> bool:
        self._call("GET", "/api/projects")
        return True

    def create_project(self, title: str, idea: str, duration_s: int, mode: str,
                       genre: str = "", tone: str = "") -> str:
        out = self._call("POST", "/api/projects", {
            "title": title, "idea": idea, "genre": genre, "tone": tone,
            "duration_target": duration_s, "mode": mode})
        return str(out["project"]["id"])

    def update_project(self, pid: str, **fields: Any) -> dict:
        return self._call("POST", f"/api/projects/{pid}", fields)

    def project(self, pid: str) -> dict:
        out = self._call("GET", f"/api/projects/{pid}")
        return out.get("project", out)

    def architect_prompt(self, pid: str, kind: str = "auto") -> dict:
        """The full story prompt (storytelling skill + cast vocabulary) for any chat AI."""
        return self._call("GET", f"/api/projects/{pid}/story/architect-prompt", query={"kind": kind})

    def bible(self, pid: str) -> dict:
        return dict(self._call("GET", f"/api/projects/{pid}").get("bible") or {})

    def import_story(self, pid: str, reply_text: str) -> dict:
        """Hand the AI's raw reply to the engine; it extracts, normalizes and validates the JSON."""
        return self._call("POST", f"/api/projects/{pid}/story/import-all", {"text": reply_text})

    # every mood a story may give a person; a one-word palette made the 3 Dec photo
    # film fail ("emotion 'calm' outside palette ['neutral']")
    EMOTIONS = ["neutral", "calm", "happy", "smiling", "laughing", "excited", "surprised", "curious",
                "thoughtful", "serious", "worried", "nervous", "shy", "hesitant", "sad", "angry",
                "annoyed", "suspicious", "scared", "proud", "confident", "playful", "tender",
                "affectionate", "loving", "relieved", "embarrassed", "determined", "tired", "dramatic"]

    def create_character(self, pid: str, cid: str, name: str, body: str,
                         tier: str = "main", emotions: list[str] | None = None,
                         outfit: str = "") -> dict:
        """Add a cast member. The story writer may only use cast ids, so a product
        added here before the story is written appears in the shots."""
        from .looks import positive_look        # no "no glasses": a named thing gets drawn
        return self._call("POST", f"/api/projects/{pid}/cast/characters", {
            "id": cid, "name": name, "tier": tier, "body": positive_look(body) or body,
            # the engine requires an outfit; for a product it describes the finish
            "outfit": positive_look(outfit) or "as in the reference photos",
            "emotion_palette": emotions or self.EMOTIONS})

    def update_character(self, pid: str, cid: str, **fields: Any) -> dict:
        return self._call("POST", f"/api/projects/{pid}/cast/characters/{cid}", fields)

    def upload_character_refs(self, pid: str, cid: str, images: list[Path]) -> list[str]:
        """Upload photos as the cast member's reference pictures. The renderer feeds
        the first one to the video model in every shot the member appears in."""
        return self._upload(f"/api/projects/{pid}/cast/characters/{cid}/herorefs/upload", images)

    def upload_location_refs(self, pid: str, lid: str, images: list[Path]) -> list[str]:
        """Upload pictures of a location; the renderer uses the first as the background reference."""
        return self._upload(f"/api/projects/{pid}/cast/locations/{lid}/refs/upload", images)

    def character_refs(self, pid: str, cid: str) -> list[str]:
        return list(self._call("GET", f"/api/projects/{pid}/cast/characters/{cid}/herorefs").get("refs") or [])

    def location_refs(self, pid: str, lid: str) -> list[str]:
        return list(self._call("GET", f"/api/projects/{pid}/cast/locations/{lid}/refs").get("refs") or [])

    # ---- Image Studio (stills) ---------------------------------------------
    def create_location(self, pid: str, lid: str, descriptor: str, lighting: str = "") -> dict:
        """Add a place before the story is written, so the writer sets scenes there."""
        return self._call("POST", f"/api/projects/{pid}/cast/locations", {
            "id": lid, "descriptor": descriptor, "lighting": lighting or "as in the reference photos"})

    def image_generate(self, prompt: str, model: str, width: int, height: int, seed: int | None = None,
                       count: int = 1, refs: list[str] | None = None,
                       ref_strength: float | None = None) -> dict:
        """Start an Image Studio job. `refs` are names returned by image_refs_upload
        (Qwen-Image only: it keeps the face or product from the reference)."""
        body: dict = {"prompt": prompt, "model": model, "width": width, "height": height, "count": count}
        if seed is not None:
            body["seed"] = seed
        if refs:
            body["refs"] = [{"file": r} for r in refs]
            if ref_strength:
                body["ref_strength"] = ref_strength
        return self._call("POST", "/api/images/generate", body)

    def image_refs_upload(self, images: list[Path]) -> list[str]:
        """Upload reference pictures for the Image Studio; returns their stored names."""
        return self._upload("/api/images/refs/upload", images)

    def image_status(self) -> dict:
        return self._call("GET", "/api/images/status").get("gen") or {}

    def image_list(self) -> list[dict]:
        """Image Studio pictures, newest first, each with its file name and prompt."""
        return list(self._call("GET", "/api/images/list").get("images") or [])

    def image_files(self) -> list[str]:
        return [str(i.get("file")) for i in self.image_list()]

    def image_bytes(self, name: str) -> bytes:
        url = f"{self.base}/api/images/file?" + urllib.parse.urlencode({"name": name})
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as r:
                return r.read()
        except (OSError, http.client.HTTPException) as e:      # URLError and timeouts are OSErrors
            raise EngineError(f"picture {name} could not be fetched: {e}") from e

    def opening_frame(self, pid: str, sid: str) -> bytes | None:
        """The opening frame (PNG) a take starts from; None when the shot does not
        open a take or its frame is not made yet."""
        url = f"{self.base}/api/projects/{pid}/shots/{urllib.parse.quote(sid)}/opening-frame"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as r:
                return r.read()
        except urllib.error.HTTPError:
            return None
        except (OSError, http.client.HTTPException) as e:
            raise EngineError(f"opening frame of {sid} could not be fetched: {e}") from e

    def opening_frame_again(self, pid: str, sid: str) -> dict:
        """Make the take's opening frame again (new seeds, current image prompt), in the background."""
        return self._call("POST", f"/api/projects/{pid}/shots/{sid}/opening-frame/again", {})

    def frames_to_look_at(self, pid: str) -> list[str]:
        """The shots (first of their take, not rendered yet) whose opening frame is made."""
        out = []
        for r in self.shots(pid):
            if str(r.get("status")) in ("pending", "queued", "prompt", "failed", "") \
                    and self.opening_frame(pid, str(r.get("shot_id"))):
                out.append(str(r.get("shot_id")))
        return out

    def set_gate(self, pid: str, name: str, value: str) -> dict:
        """One of the project's gates (story / keyframes / review): "auto" or "manual"."""
        gates = dict(self.project(pid).get("gates") or {})
        gates[name] = value
        return self.update_project(pid, gates=gates)

    def _upload(self, path: str, images: list[Path]) -> list[str]:
        boundary = f"----kino{uuid.uuid4().hex}"
        parts: list[bytes] = []
        for img in images:
            mime = mimetypes.guess_type(img.name)[0] or "application/octet-stream"
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"files\"; "
                f"filename=\"{img.name}\"\r\nContent-Type: {mime}\r\n\r\n".encode() + img.read_bytes() + b"\r\n")
        data = b"".join(parts) + f"--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            self.base + path,
            data=data, method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                out = json.loads(resp.read().decode("utf-8") or "{}")
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise EngineError(f"reference upload failed: {e}") from e
        if not out.get("ok"):
            raise EngineError(f"reference upload refused: {out.get('error') or out}")
        return list(out.get("refs") or [])

    def set_ai_writer(self, pid: str, base_url: str, model: str, api_key: str = "") -> dict:
        """Point the engine's AI writer (story + shot prompts) at an endpoint. Global setting."""
        return self._call("POST", f"/api/projects/{pid}/story/ai-config",
                          {"base_url": base_url, "model": model, "api_key": api_key})

    def builtin_writer_start(self, pid: str) -> dict:
        return self._call("POST", f"/api/projects/{pid}/story/generate-ai",
                          {"outline": True, "scenes": "all"})

    def builtin_writer_status(self, pid: str) -> dict:
        return self._call("GET", f"/api/projects/{pid}/story/generate-ai/status")

    def run(self, pid: str) -> dict:
        return self._call("POST", f"/api/projects/{pid}/run")

    def resume(self, pid: str) -> dict:
        return self._call("POST", f"/api/projects/{pid}/resume")

    def stop(self, pid: str) -> dict:
        return self._call("POST", f"/api/projects/{pid}/stop")

    def shots(self, pid: str) -> list[dict]:
        out = self._call("GET", f"/api/projects/{pid}/shots")
        return list(out.get("shots", []) if isinstance(out, dict) else out)

    def character(self, pid: str, cid: str) -> dict:
        """One cast member's record from the project's bible ({} when missing)."""
        return dict((self.bible(pid).get("characters") or {}).get(cid) or {})

    def prompt_brief(self, pid: str, sids: list[str]) -> str:
        """The engine's own brief for writing these shots' video prompts: the film,
        the story so far, how the shot joins the one before, the next shot, the
        cast sheet, the model's rules and the reply format."""
        return str(self._call("POST", f"/api/projects/{pid}/prompts/brief", {"shots": sids}).get("text") or "")

    def prompt_brief_full(self, pid: str, sids: list[str]) -> dict:
        """prompt_brief with the engine's whole answer: {"text", "shots" (the ids the
        reply must hold: the take, or the part of a long take), "units", ...}."""
        out = self._call("POST", f"/api/projects/{pid}/prompts/brief", {"shots": sids})
        return out if isinstance(out, dict) else {}

    def import_prompts(self, pid: str, reply: str) -> dict:
        """Store a writer's reply to prompt_brief ("Shot <id>: ..." blocks); the
        engine checks each prompt against its render request first."""
        return self._call("POST", f"/api/projects/{pid}/prompts/import", {"text": reply})

    def approve_shot(self, pid: str, sid: str) -> dict:
        """Mark a flagged ("review") shot passed: the engine assembles passed shots only."""
        return self._call("POST", "/api/review/approve", {"shot_id": sid, "project_id": pid})

    def rerender_shot(self, pid: str, sid: str) -> dict:
        """Queue a shot again with the next seed (same written prompt)."""
        return self._call("POST", f"/api/projects/{pid}/shots/{sid}/rerender", {})

    def eta(self, pid: str) -> dict:
        return self._call("GET", f"/api/projects/{pid}/eta")

    def take_progress(self, pid: str) -> dict | None:
        """The take this project is rendering now, from the engine's step plan:
        {shots, done, total, step}. The engine's shot count only moves when a whole
        take (2-6 shots) is finished, so this is the only sign of life in between."""
        rows = self._call("GET", "/api/videostudio/history?limit=40").get("items") or []
        for r in rows:
            if (r.get("type") == "chain" and (r.get("origin") or {}).get("project") == pid
                    and r.get("status") not in ("completed", "failed", "error", "cancelled")):
                plan = [p for p in (r.get("plan") or []) if isinstance(p, dict)]
                done = sum(1 for p in plan if p.get("state") == "done")
                now = next((p.get("id") for p in plan if p.get("state") != "done"), "")
                return {"shots": list((r.get("origin") or {}).get("shots") or []),
                        "done": done, "total": len(plan), "step": str(now or r.get("status") or "")}
        return None

    def assemble(self, pid: str, title: str) -> str:
        out = self._call("POST", "/api/assembly/run", {"project": pid, "title": title})
        return str(out["master"])
