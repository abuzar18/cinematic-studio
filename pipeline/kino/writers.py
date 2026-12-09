"""Story writers: turn the engine's architect prompt into the AI's raw JSON reply.

claude  -> Claude Code CLI in print mode, tools off (uses your Claude plan)
codex   -> OpenAI Codex CLI `exec`, read-only sandbox (uses your ChatGPT plan)
manual  -> prompt to clipboard + file; you paste the reply into a file
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

log = logging.getLogger("kino.writers")

FIX_NOTE = (
    "\n\nYour previous reply could not be imported. The engine said:\n{error}\n"
    "Reply again with the complete JSON object only, no prose, no code fences."
)


class WriterError(RuntimeError):
    pass


class StoryWriter(Protocol):
    name: str

    def write(self, prompt: str, workdir: Path) -> str: ...


def _exe(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise WriterError(f"'{name}' is not on PATH. Run setup\\03-writers.ps1")
    return path


WRITER_SYSTEM = (
    "You are the story and shot-prompt writer inside a film pipeline. A program reads your reply. "
    "Do exactly what the request asks, in the format it asks for. Do not restate, rewrite or "
    "comment on the request, do not ask questions, do not add a preamble or a summary."
)


def _run(cmd: list[str], prompt: str, timeout_s: int, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    log.info("writer: %s (%d chars in)", Path(cmd[0]).name, len(prompt))
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, cwd=cwd,
                              encoding="utf-8", errors="replace", timeout=timeout_s)
    except subprocess.TimeoutExpired as e:
        raise WriterError(f"writer timed out after {timeout_s}s") from e
    if proc.returncode != 0:
        raise WriterError(f"writer exited {proc.returncode}: {(proc.stderr or proc.stdout)[-800:]}")
    return proc


@dataclass
class ClaudeCli:
    model: str = ""
    timeout_s: int = 900
    name: str = "claude"

    def command(self) -> list[str]:
        # tools off, no MCP servers, nothing saved: a plain text completion on your plan
        cmd = [_exe("claude"), "-p", "--output-format", "text", "--tools", "",
               "--no-session-persistence", "--strict-mcp-config",
               "--system-prompt", WRITER_SYSTEM]
        if self.model:
            cmd += ["--model", self.model]
        return cmd

    def write(self, prompt: str, workdir: Path) -> str:
        # run outside the repo so no project CLAUDE.md is pulled in
        out = _run(self.command(), prompt, self.timeout_s, cwd=workdir).stdout
        if not out.strip():
            raise WriterError("claude returned an empty reply")
        return out


@dataclass
class CodexCli:
    model: str = ""
    timeout_s: int = 900
    name: str = "codex"

    def command(self, reply_file: Path) -> list[str]:
        cmd = [_exe("codex"), "exec", "--skip-git-repo-check", "--sandbox", "read-only",
               "--output-last-message", str(reply_file)]
        if self.model:
            cmd += ["--model", self.model]
        return cmd + ["-"]  # prompt from stdin

    def write(self, prompt: str, workdir: Path) -> str:
        reply_file = workdir / "codex_reply.txt"
        reply_file.unlink(missing_ok=True)
        proc = _run(self.command(reply_file), WRITER_SYSTEM + "\n\n" + prompt, self.timeout_s, cwd=workdir)
        out = reply_file.read_text(encoding="utf-8") if reply_file.exists() else proc.stdout
        if not out.strip():
            raise WriterError("codex returned an empty reply")
        return out


@dataclass
class Manual:
    name: str = "manual"

    def write(self, prompt: str, workdir: Path) -> str:
        prompt_file = workdir / "story_prompt.txt"
        reply_file = workdir / "story_reply.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        reply_file.unlink(missing_ok=True)
        copied = _to_clipboard(prompt)
        print(f"\nPrompt saved to {prompt_file}" + (" and copied to the clipboard." if copied else "."))
        print("1. Paste it into claude.ai or chatgpt.com (a long-context model works best).")
        print(f"2. Paste the whole reply into {reply_file} and save.")
        input("3. Press Enter here when the file is saved... ")
        if not reply_file.exists() or not reply_file.read_text(encoding="utf-8").strip():
            raise WriterError(f"{reply_file} is missing or empty")
        return reply_file.read_text(encoding="utf-8")


@dataclass
class OllamaLocal:
    """Free, unlimited, offline writer: a local Ollama model, last in the backup
    chain. Runs on the CPU only (num_gpu 0) so it never takes VRAM from a render
    on the 8 GB card, with thinking off so the reply is just the answer."""
    model: str = "qwen3:8b"
    ctx: int = 32768
    gpu_layers: int = 0
    timeout_s: int = 900
    url: str = "http://127.0.0.1:11434"
    name: str = "ollama"

    def _up(self) -> bool:
        try:
            with urllib.request.urlopen(self.url + "/api/version", timeout=3):
                return True
        except OSError:
            return False

    def ensure_server(self) -> None:
        """Start `ollama serve` in the background when nothing answers."""
        if self._up():
            return
        exe = _exe("ollama")
        log.info("starting the Ollama server")
        subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(30):
            if self._up():
                return
            time.sleep(1)
        raise WriterError("Ollama did not start; open the Ollama app once")

    def write(self, prompt: str, workdir: Path) -> str:
        self.ensure_server()
        body = {"model": self.model, "stream": False, "think": False, "keep_alive": "2m",
                "options": {"num_gpu": self.gpu_layers, "num_ctx": self.ctx},
                "messages": [{"role": "system", "content": WRITER_SYSTEM},
                             {"role": "user", "content": prompt}]}
        req = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        log.info("writer: ollama %s (%d chars in, CPU)", self.model, len(prompt))
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                out = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise WriterError(f"ollama: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:300]}") from e
        except (OSError, ValueError) as e:
            raise WriterError(f"ollama failed: {e}") from e
        text = strip_think(str((out.get("message") or {}).get("content") or ""))
        if not text.strip():
            raise WriterError("ollama returned an empty reply")
        return text


GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"


def gemini_key(config_dir: Path | None = None) -> str:
    """The Gemini API key: GEMINI_API_KEY in the environment, else config/gemini.env
    (a KEY=VALUE file, gitignored). Empty when there is none."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key or config_dir is None:
        return key
    env = Path(config_dir) / "gemini.env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "GEMINI_API_KEY":
                return v.strip().strip('"').strip("'")
    return ""


# Free-tier models that answered on a fresh AI Studio key on 28 Nov 2026, best first.
# Pro models and the plain "*-latest" aliases had a free quota of 0.
GEMINI_FREE_MODELS = ("gemini-3-flash-preview", "gemini-3.1-flash-lite", "gemini-flash-lite-latest")


@dataclass
class GeminiApi:
    """Google Gemini through its OpenAI-compatible API, on a free AI Studio key.
    model may be a comma list: on quota (429), missing (404) or busy (5xx) the
    next one is tried. "auto" = GEMINI_FREE_MODELS."""
    key: str = ""
    model: str = "auto"
    timeout_s: int = 900
    base: str = GEMINI_BASE
    name: str = "gemini"

    def models(self) -> list[str]:
        if not self.model or self.model == "auto":
            return list(GEMINI_FREE_MODELS)
        return [m.strip() for m in self.model.split(",") if m.strip()]

    def _get(self, path: str) -> dict:
        req = urllib.request.Request(self.base + path, headers={"Authorization": f"Bearer {self.key}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def _ask(self, model: str, prompt: str) -> str:
        body = {"model": model,
                "messages": [{"role": "system", "content": WRITER_SYSTEM},
                             {"role": "user", "content": prompt}]}
        req = urllib.request.Request(self.base + "/chat/completions", method="POST",
                                     data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {self.key}"})
        log.info("writer: gemini %s (%d chars in)", model, len(prompt))
        with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
            out = json.loads(r.read().decode("utf-8"))
        return strip_think(str(((out.get("choices") or [{}])[0].get("message") or {}).get("content") or ""))

    def write(self, prompt: str, workdir: Path) -> str:
        if not self.key:
            raise WriterError("gemini: no API key (config\\gemini.env or GEMINI_API_KEY)")
        errors = []
        for model in self.models():
            try:
                text = self._ask(model, prompt)
            except urllib.error.HTTPError as e:
                # 429 quota used up / 404 model gone / 5xx busy: try the next model
                errors.append(f"{model}: HTTP {e.code}")
                if e.code in (429, 404) or e.code >= 500:
                    continue
                raise WriterError(f"gemini: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:300]}") from e
            except (OSError, ValueError) as e:
                errors.append(f"{model}: {e}")
                continue
            if text.strip():
                return text
            errors.append(f"{model}: empty reply")
        raise WriterError("gemini: no model answered (" + "; ".join(errors) + ")")


def strip_think(text: str) -> str:
    """Drop the <think>/<thought> blocks some models (Qwen, Gemma) put before the answer."""
    return re.sub(r"<(think|thought)>.*?</\1>", "", text, flags=re.S).strip()


def _to_clipboard(text: str) -> bool:
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
                       input=text, text=True, encoding="utf-8", check=True, timeout=30)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def make(name: str, claude_model: str = "", codex_model: str = "", timeout_s: int = 900,
         ollama_model: str = "qwen3:8b", ollama_ctx: int = 32768, ollama_gpu_layers: int = 0,
         gemini_model: str = "auto", gemini_key_value: str = "") -> StoryWriter:
    if name == "gemini":
        return GeminiApi(key=gemini_key_value, model=gemini_model, timeout_s=timeout_s)
    if name == "claude":
        return ClaudeCli(model=claude_model, timeout_s=timeout_s)
    if name == "codex":
        return CodexCli(model=codex_model, timeout_s=timeout_s)
    if name == "ollama":
        return OllamaLocal(model=ollama_model, ctx=ollama_ctx, gpu_layers=ollama_gpu_layers, timeout_s=timeout_s)
    if name == "manual":
        return Manual()
    raise WriterError(f"unknown writer '{name}' (claude, codex, gemini, ollama, manual, builtin)")
