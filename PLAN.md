# Cinematic video studio: end-to-end plan

Last updated: 3 Dec 2026. How to run it: see `README.md`.

## Goal

Best cinematic quality this PC can do: real motion, dialogue with lip sync and sound rendered with the picture, all local. Repeatable from one command. Story writing through Claude or ChatGPT, user's choice, on existing subscriptions.

## Final stack

| Layer | Choice | Why |
|---|---|---|
| Engine | Kinoloom at `E:\Kinoloom` | Built and timed on an RTX 3070 8 GB. Has its own director, casting, continuity and face QA, story linter and assembler. Installers pin and hash every download |
| Video + audio | LTX-2.5 22B W4A8 (standard/volume) + MiniMax H3 Singularity (hero) | Both make picture and sound in one pass. LTX ~6 min/shot; H3 ranks far higher (3rd vs 26th, Nov 2026) at ~20 min/shot, so it goes where faces matter |
| Stills | Qwen-Image 2.1 (quality), Z-Image Turbo (fast) | Cast portraits and locations that keep faces consistent |
| Writer | Claude Code CLI or Codex CLI through `kino bridge` | The engine expects an OpenAI-style endpoint for the story and every shot prompt. The bridge serves that from the subscription CLIs on localhost |
| Driver | `pipeline\kino` + `run.ps1` + Studio page | One command or one click, state file per run, resume after any stop |
| Dubbing (optional) | VoiceStudio app (OmniVoice / VoxCPM2); ZONOS3-Mini in WSL2 or Chatterbox as fallbacks | Re-voice a finished film or your own video in another language without re-rendering. ZONOS3 is the only local engine with real Urdu |

## Changed from the first plan, and why

| Was | Now | Reason |
|---|---|---|
| Chatterbox TTS + separate lip sync | LTX-2.5 native audio | One pass keeps sound in sync with the picture; fewer models, less RAM |
| ACE-Step music | dropped for now | Not needed for the first films. Add later if the score from LTX isn't enough |
| `mojomast/open-higgsfield-skills` | Kinoloom's own director + storytelling skill | Those skills target 16-24 GB cards and duplicate what Kinoloom already does |
| HyperFrames, Superpowers | optional, not installed | Not needed for the pipeline to work |
| No TTS at all | TTS only for dubbing, after the film is done | Lets one render serve several languages. The video model still makes the first-language speech |

## Status

- [x] Research, model choice, hardware check
- [x] Kinoloom cloned to `E:\Kinoloom` (commit 139c8dd), installers reviewed: pinned sources, SHA-256 checks, asks before admin steps, own Python
- [x] Setup scripts `setup\00-03`
- [x] Driver, bridge, run.ps1, 10 unit tests passing
- [x] Live Claude CLI call: flags accepted, login expired (`claude auth login` needed)
- [ ] **You:** page file + reboot (`01`)
- [ ] **You:** engine + weights (`02`), ~1.5-4 h unattended
- [ ] **You:** `claude auth login`, `03-writers.ps1`
- [x] Films made: Clock Shop, Eid goat, Mano Billi, Ghar News (fixes for identity, speed, language and fast cuts came from these)
- [x] Studio page with tabs for films, photo films, pictures, voices and dubbing
- [x] Dubbing code: tested end to end on the Ghar News clips with a stand-in voice
- [x] Voice engine: VoiceStudio app installed (3 Dec)
- [ ] **You:** move all models to `E:\Models` (`.\setup\09-models-home.ps1 -Apply`, engine/Ollama/VoiceStudio closed)
- [ ] Lip-sync after dubbing (MuseTalk), needs your OK to install
- [ ] First film: `.\run.ps1 -Idea "..." -Duration 15 -Checkpoints`, then send me the folder name if anything fails

## Not verified yet

- Real dubbed speech: no voice engine installed, so Urdu quality and voice likeness are unheard
- Image Studio pictures made from the Studio's Make a picture tab

- The engine's AI writer accepting the bridge and finishing a full story end to end
- LTX-2.5 audio actually present on every Kinoloom render path
- Render time and stability with 32 GB RAM + page file
- `codex exec` flags (`--output-last-message`, stdin `-`) on the Codex version you install
