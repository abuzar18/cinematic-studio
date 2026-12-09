"""Local OpenAI-compatible endpoint backed by your Claude or ChatGPT subscription.

Kinoloom's AI writer speaks /v1/chat/completions. This bridge answers that on
127.0.0.1 by running `claude -p` (Claude plan) or `codex exec` (ChatGPT plan),
so story, shot prompts and fixes all go through the plan you already pay for.

    python -m kino bridge --writer claude --port 8765

Listens on 127.0.0.2, which is loopback (nothing outside this PC can reach it)
but is not a name the engine counts as "an AI on this PC". The engine holds
back requests to a local AI while the GPU renders, because Ollama would share
the card; this bridge does not use the GPU, so shot prompts keep flowing during
renders. One request at a time (the CLIs are rate limited).
"""

from __future__ import annotations

import json
import logging
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import writers

log = logging.getLogger("kino.bridge")


def flatten(messages: list[dict]) -> str:
    """OpenAI chat messages -> one prompt for a CLI that takes a single text."""
    parts: list[str] = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):  # [{"type": "text", "text": ...}, ...]
            content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
        if not content:
            continue
        role = str(m.get("role", "user")).upper()
        parts.append(f"[{role}]\n{content}")
    return "\n\n".join(parts) + "\n\n[ASSISTANT]\n"


def completion(model: str, text: str) -> dict:
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:24]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def make_handler(writer: writers.StoryWriter, model_id: str) -> type[BaseHTTPRequestHandler]:
    lock = threading.Lock()
    workdir = Path(tempfile.mkdtemp(prefix="kino-bridge-"))

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, fmt: str, *args: object) -> None:  # route to logging
            log.debug("%s %s", self.address_string(), fmt % args)

        def do_GET(self) -> None:
            if self.path.rstrip("/").endswith("/models"):
                self._send(200, {"object": "list", "data": [{"id": model_id, "object": "model"}]})
            else:
                self._send(404, {"error": {"message": "not found"}})

        def do_POST(self) -> None:
            if not self.path.rstrip("/").endswith("/chat/completions"):
                self._send(404, {"error": {"message": "not found"}})
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            except json.JSONDecodeError:
                self._send(400, {"error": {"message": "invalid JSON"}})
                return
            if body.get("stream"):
                self._send(400, {"error": {"message": "stream is not supported by this bridge"}})
                return
            prompt = flatten(body.get("messages") or [])
            if not isinstance(body, dict):
                self._send(400, {"error": {"message": "invalid request"}})
                return
            if (body.get("response_format") or {}).get("type") == "json_object":
                prompt = "Reply with one JSON object only, no prose, no code fences.\n\n" + prompt
            t0 = time.time()
            with lock:
                try:
                    text = writer.write(prompt, workdir)
                except writers.WriterError as e:
                    log.error("writer failed: %s", e)
                    self._send(502, {"error": {"message": str(e)}})
                    return
            log.info("answered %d chars in %.0fs", len(text), time.time() - t0)
            self._send(200, completion(model_id, text))

    return Handler


HOST = "127.0.0.2"
# the engine's AI client gives up after 600 s (architect.timeout_s); answer
# before that so a slow reply fails cleanly instead of piling up retries
ENGINE_TIMEOUT_S = 600


BRIDGE_WRITERS = ("claude", "codex", "gemini", "ollama")


def serve(writer_name: str, port: int, claude_model: str = "", codex_model: str = "",
          timeout_s: int = 900, **ollama: object) -> None:
    if writer_name not in BRIDGE_WRITERS:
        raise writers.WriterError(f"the bridge runs with --writer {', '.join(BRIDGE_WRITERS)}")
    writer = writers.make(writer_name, claude_model, codex_model,
                          min(timeout_s, ENGINE_TIMEOUT_S - 60), **ollama)
    srv = ThreadingHTTPServer((HOST, port), make_handler(writer, writer_name))
    log.info("bridge: %s on http://%s:%d/v1 (Ctrl+C to stop)", writer_name, HOST, port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
