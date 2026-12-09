"""Settings: config/settings.toml, falling back to config/settings.example.toml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO / "config"


@dataclass(frozen=True)
class Settings:
    api_url: str
    request_timeout_s: int
    poll_s: int
    writer: str
    claude_model: str
    codex_model: str
    writer_timeout_s: int
    bridge_port: int
    duration_s: int
    mode: str
    video_family: str
    style: str
    always: str
    seamless_takes: bool | None
    shorts_mode: str
    presets: dict[str, dict[str, object]]
    video_models: dict[str, str]
    projects_dir: Path
    # [auto]: what a run does on its own when nobody is watching
    notify: bool = True
    stall_min: int = 60
    max_retries: int = 12
    retry_wait_min: int = 20
    fallback_writers: tuple[str, ...] = ()
    # [writer] local Ollama backup
    ollama_model: str = "qwen3:8b"
    ollama_ctx: int = 32768
    ollama_gpu_layers: int = 0

    gemini_model: str = "auto"
    # [film] casting: portraits made before rendering
    look: str = ""
    cast_people: str = ""
    tight_cuts: bool = True
    speech_lang: str = ""
    tight_silent_max: float = 3.0
    story_writer: str = ""
    language: str = ""
    # [voice]: dubbing finished films / your own videos into another language
    voice_engine: str = "voicestudio"        # voicestudio (Windows app), zonos (WSL2) or chatterbox (no Urdu)
    voicestudio_url: str = "auto"             # auto = read the app's backend.json
    voicestudio_model: str = "omnivoice"     # omnivoice (600+ languages) or voxcpm2
    voicestudio_wait_s: int = 180            # a dub waits this long for an app that is still starting
    voicestudio_exe: str = r"C:\Program Files\VoiceStudio\VoiceStudio.exe"  # opened by a dub when not running
    zonos_url: str = "http://127.0.0.1:1919"
    chatterbox_python: str = r"E:\KinoVoice\chatterbox\Scripts\python.exe"
    dub_duck: float = 0.02                   # old speech level under a new line (0.02 = -34 dB)
    dub_max_speedup: float = 1.3             # how much a long translated line may be sped up
    auto_cast: bool = True
    cast_model: str = "zimage"
    plates: bool = True                      # clean framing plates of photo people (kino.avatar)
    plate_min: float = 0.45                  # a plate must be this alike to the real photos
    plate_model: str = "qwen21_fast"         # needs a reference photo: Qwen only
    face_retries: int = 1                    # fix rounds for shots a new prompt can fix (kino.fixer)
    face_pass: float = 0.35                  # a person's median likeness in a shot must reach this
    prompt_checks: bool = True               # check the story and every shot prompt in code, fix what fails (kino.promptcraft)
    own_prompts: bool = True                 # write each take's prompts here, before the render, instead of the engine
    prompt_rounds: int = 2                   # focused fix requests per story / per take
    review: bool = True                      # two-pass review of the story and the shot prompts (kino.review)
    review_rounds: int = 2                   # review -> refine -> review the changed shots again
    reviewer: str = "auto"                   # who reviews; auto = a different writer from the author
    frame_check: bool = True                 # a vision model looks at every opening frame before the render (kino.framecheck)
    frame_rounds: int = 1                    # times a failing opening frame is fixed and made again

    def ollama_kwargs(self) -> dict:
        """Settings for the non-CLI writers (Ollama, Gemini), passed to writers.make."""
        from .writers import gemini_key
        return {"ollama_model": self.ollama_model, "ollama_ctx": self.ollama_ctx,
                "ollama_gpu_layers": self.ollama_gpu_layers, "gemini_model": self.gemini_model,
                "gemini_key_value": gemini_key(CONFIG_DIR)}


def load(path: Path | None = None) -> Settings:
    """Read settings. An explicit path wins; then settings.toml; then the example."""
    if path is None:
        path = CONFIG_DIR / "settings.toml"
        if not path.exists():
            path = CONFIG_DIR / "settings.example.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    eng, wr, film, paths = data["engine"], data["writer"], data["film"], data["paths"]
    auto = data.get("auto") or {}
    vc = data.get("voice") or {}
    projects = Path(paths.get("projects") or REPO / "projects")
    if not projects.is_absolute():
        projects = REPO / projects
    return Settings(
        api_url=str(eng["api_url"]).rstrip("/"),
        request_timeout_s=int(eng.get("request_timeout_s", 120)),
        poll_s=int(eng.get("poll_s", 30)),
        writer=str(wr.get("default", "claude")),
        claude_model=str(wr.get("claude_model", "")),
        codex_model=str(wr.get("codex_model", "")),
        writer_timeout_s=int(wr.get("timeout_s", 900)),
        bridge_port=int(wr.get("bridge_port", 8765)),
        duration_s=int(film.get("duration_s", 30)),
        mode=str(film.get("mode", "autopilot")),
        video_family=str(film.get("video_family", "")),
        style=str(film.get("style", "")).strip(),
        always=str(film.get("always", "")).strip(),
        # None = leave the engine's default (seamless takes on)
        seamless_takes=bool(film["seamless_takes"]) if "seamless_takes" in film else None,
        shorts_mode=str(film.get("shorts", "")),
        presets={str(k): dict(v) for k, v in (data.get("presets") or {}).items()},
        # only tiers with a model set; empty ones fall back to video_family in the engine
        video_models={k: str(v) for k, v in (film.get("video_models") or {}).items()
                      if k in ("hero", "standard", "volume") and v},
        projects_dir=projects,
        notify=bool(auto.get("notify", True)),
        stall_min=int(auto.get("stall_min", 60)),
        max_retries=int(auto.get("max_retries", 12)),
        retry_wait_min=int(auto.get("retry_wait_min", 20)),
        # fallback_writers = ["codex", "ollama"]; the older single fallback_writer still works
        fallback_writers=tuple(str(w) for w in (auto.get("fallback_writers")
                                                or ([auto["fallback_writer"]] if auto.get("fallback_writer") else []))),
        ollama_model=str(wr.get("ollama_model", "qwen3:8b")),
        ollama_ctx=int(wr.get("ollama_ctx", 32768)),
        ollama_gpu_layers=int(wr.get("ollama_gpu_layers", 0)),
        gemini_model=str(wr.get("gemini_model", "auto")),
        look=str(film.get("look", "")).strip(),
        cast_people=str(film.get("cast_people", "")).strip(),
        tight_cuts=bool(film.get("tight_cuts", True)),
        speech_lang=str(film.get("speech_lang", "")).strip(),
        tight_silent_max=float(film.get("tight_silent_max", 3.0)),
        story_writer=str(wr.get("story", "")).strip(),
        language=str(film.get("language", "")).strip(),
        voice_engine=str(vc.get("engine", "voicestudio")),
        voicestudio_url=str(vc.get("voicestudio_url", "auto")),
        voicestudio_model=str(vc.get("voicestudio_model", "omnivoice")),
        voicestudio_wait_s=int(vc.get("voicestudio_wait_s", 180)),
        voicestudio_exe=str(vc.get("voicestudio_exe", r"C:\Program Files\VoiceStudio\VoiceStudio.exe")),
        zonos_url=str(vc.get("zonos_url", "http://127.0.0.1:1919")),
        chatterbox_python=str(vc.get("chatterbox_python", r"E:\KinoVoice\chatterbox\Scripts\python.exe")),
        dub_duck=float(vc.get("duck", 0.02)),
        dub_max_speedup=float(vc.get("max_speedup", 1.3)),
        auto_cast=bool(film.get("auto_cast", True)),
        cast_model=str(film.get("cast_model", "zimage")),
        plates=bool(film.get("plates", True)),
        plate_min=float(film.get("plate_min", 0.45)),
        plate_model=str(film.get("plate_model", "qwen21_fast")),
        face_retries=int(film.get("face_retries", 1)),
        face_pass=float(film.get("face_pass", 0.35)),
        prompt_checks=bool(film.get("prompt_checks", True)),
        own_prompts=bool(film.get("own_prompts", True)),
        prompt_rounds=int(film.get("prompt_rounds", 2)),
        review=bool(film.get("review", True)),
        review_rounds=int(film.get("review_rounds", 2)),
        reviewer=str(wr.get("reviewer", "auto")).strip() or "auto",
        frame_check=bool(film.get("frame_check", True)),
        frame_rounds=int(film.get("frame_rounds", 1)),
    )
