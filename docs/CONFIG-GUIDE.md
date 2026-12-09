# Settings guide

Everything is controlled from **one file: `config\settings.toml`**. Open it in VS Code, change a value, save. The next run uses it; nothing needs restarting.

To see what is active right now:

```powershell
.\run.ps1 -ShowConfig
```

Lines starting with `#` are notes, not settings. Text values go in `"double quotes"`, numbers and `true`/`false` don't.

---

## "I want to..." quick table

| I want to... | Section | Change | Example |
|---|---|---|---|
| Use less of my Claude limit | `[writer]` | `claude_model` | `claude_model = "sonnet"` |
| Make ChatGPT the main writer | `[writer]` | `default` | `default = "codex"` |
| Change the backup order | `[auto]` | `fallback_writers` | `fallback_writers = ["gemini", "codex", "ollama"]` |
| Never switch writers | `[auto]` | `fallback_writers` | `fallback_writers = []` |
| Make films longer by default | `[film]` | `duration_s` | `duration_s = 60` (12 shots) |
| Render faster at 720p (default now) | `[film]` | `video_family` | `video_family = "ltx25_s6_cq_720"` |
| Fast-cut edit + captions (on by default) | `[film]` | `tight_cuts` | `tight_cuts = true` |
| Captions/cut detection in Urdu | `[film]` | `speech_lang` | `speech_lang = "ur"` |
| Cast people from another country | `[film]` | `cast_people` | `cast_people = "British"` |
| A different writer just for the story | `[writer]` | `story` | `story = "claude"` (default) or `""` |
| Full 1080p (slow on 32 GB RAM) | `[film]` | `video_family` | `video_family = ""` |
| Change the visual look of every shot | `[film]` | `look` | edit the text (it goes into every shot prompt) |
| Same faces in every shot (on by default) | `[film]` | `auto_cast` | `auto_cast = true` |
| Approve the story and frames myself | `[film]` | `mode` | `mode = "checkpoints"` |
| Best faces and voices on close-ups | `[film.video_models]` | `hero` | `hero = "minimax_h3_singularity32"` (after `setup\04-h3.ps1`) |
| Best quality on every shot (about 3x slower) | `[film.video_models]` | `standard` | `standard = "minimax_h3_singularity32"` |
| One smooth continuous camera instead of cuts | `[film]` | `seamless_takes` | `seamless_takes = true` |
| No vertical Shorts copy | `[film]` | `shorts` | `shorts = ""` |
| Shorts that fill the screen (crops the sides) | `[film]` | `shorts` | `shorts = "crop"` |
| Change what every film is told (style) | `[film]` | `style`, `always` | edit the text |
| Turn off the Windows pop-ups | `[auto]` | `notify` | `notify = false` |
| Give up sooner when writers fail | `[auto]` | `max_retries`, `retry_wait_min` | `max_retries = 4` |
| Get the "stuck" warning sooner | `[auto]` | `stall_min` | `stall_min = 40` |
| Use a bigger local model | `[writer]` | `ollama_model` | `ollama_model = "qwen3.8:27b"` (needs ~17 GB RAM, avoid while rendering) |
| Pick Gemini models myself | `[writer]` | `gemini_model` | `gemini_model = "gemini-3.1-flash-lite"` |
| Add my own content type | `[presets.<name>]` | copy a block | see Presets below |
| Save films somewhere else | `[paths]` | `projects` | `projects = 'D:\Films'` |
| Try the other VoiceStudio voice model | `[voice]` | `voicestudio_model` | `voicestudio_model = "voxcpm2"` |
| Dub on Windows without WSL (no Urdu) | `[voice]` | `engine` | `engine = "chatterbox"` |
| Hear less of the old speech under a dub | `[voice]` | `duck` | `duck = 0` |
| Never speed up a dubbed line | `[voice]` | `max_speedup` | `max_speedup = 1.0` |

---

## Every setting

### `[engine]`: the video engine (Kinoloom)

| Setting | Default | What it does |
|---|---|---|
| `api_url` | `http://127.0.0.1:8080` | Where `E:\Kinoloom\start.bat` runs. Only change if you moved the engine to another port |
| `request_timeout_s` | `120` | How long to wait for one engine answer |
| `poll_s` | `30` | How often the run window checks progress |

### `[writer]`: who writes the story and the shot prompts

| Setting | Default | What it does |
|---|---|---|
| `default` | `"claude"` | Main writer: `claude`, `codex` (ChatGPT), `gemini`, `ollama`, `manual`, `builtin` |
| `claude_model` | `"opus"` | `opus` = best stories, uses your limit fastest. `sonnet` = nearly as good, lasts much longer |
| `codex_model` | `""` | Empty = your Codex default |
| `timeout_s` | `900` | Longest wait for one writer answer |
| `bridge_port` | `8765` | Claude's local port. ChatGPT, Ollama, Gemini use the next ones (8766, 8767, 8768) |
| `ollama_model` | `"qwen3:8b"` | Local backup model. Must be one `ollama list` shows |
| `ollama_ctx` | `32768` | How much text Ollama reads at once. Lower (16384) = less RAM, but long stories may get cut |
| `ollama_gpu_layers` | `0` | `0` = CPU only (safe while rendering). Higher = faster but takes GPU memory from the render |
| `gemini_model` | `"auto"` | `auto` tries gemini-3-flash-preview, then gemini-3.1-flash-lite, then gemini-flash-lite-latest. Or a comma list of your own |

The Gemini **key** is not in this file. It lives in `config\gemini.env` (set it with `.\setup\05-gemini.ps1`) so it never ends up in git.

### `[film]`: how films are made

| Setting | Default | What it does |
|---|---|---|
| `duration_s` | `30` | Length when you don't pass `-Duration`. 5 seconds per shot |
| `language` | `""` | Spoken language for every film unless the Studio or `-Language` says otherwise. `""` = as the script is written; or `"Roman Urdu"`, `"Urdu"`, `"Hindi"`, `"English"` |
| `mode` | `"autopilot"` | `autopilot` = never stops for you. `checkpoints` = stops after story, first frames and review |
| `video_family` | `""` | Video model for all shots. Empty = LTX-2.5 quality (1080p, with sound) |
| `style` | 2-3 characters talking... | Director's notes added to every idea, unless a preset replaces them |
| `always` | real-time action, continuity... | Rules added to every film, even with a preset |
| `seamless_takes` | `false` | `false` = real film cuts between shots. `true` = consecutive shots melt into one camera move |
| `shorts` | `"blur"` | Vertical 1080x1920 copy: `blur` (full frame on a blurred background), `crop` (fills the screen), `""` (none) |

### `[film.video_models]`: which model renders which kind of shot

The story writer tags each shot: **hero** (close-ups, big reveals, about 15%), **standard** (most shots), **volume** (wide/atmosphere shots). Empty = `video_family`.

| Model id | Quality | Time per 5 s shot on your PC | Needs |
|---|---|---|---|
| `""` (LTX-2.5) | good, 1080p, sound | ~4-6 min | installed |
| `minimax_h3_singularity32` | best (3rd in the Nov 2026 blind vote), stereo sound | ~20 min | `setup\04-h3.ps1` (~34 GB) |
| `minimax_h3_singularity_544p` | H3 draft, lower resolution | faster | same files |

### `[auto]`: unattended runs

| Setting | Default | What it does |
|---|---|---|
| `notify` | `true` | Windows pop-ups: ready, paused (retrying), looks stuck, needs you. Also written to each run's `notifications.log` |
| `stall_min` | `60` | Minutes without progress before "looks stuck" |
| `max_retries` | `12` | Automatic retries before "needs you" |
| `retry_wait_min` | `20` | Minutes between retries. 12 x 20 = about 4 hours, long enough for a usage limit to reset |
| `fallback_writers` | `["codex", "gemini", "ollama"]` | Order to try when the main writer fails, then back to the main one. Gemini is skipped without a key |

### `[voice]`: dubbing into another language

Used by the Studio's 🗣 Language button, the Voices tab, `-Dub` and `-DubVideo`. Guide: [VOICES.md](VOICES.md).

| Setting | Default | What it does |
|---|---|---|
| `engine` | `"voicestudio"` | `voicestudio` = the VoiceStudio app (keep it open). `zonos` = ZONOS3-Mini in WSL2. `chatterbox` = Chatterbox on Windows (Hindi, no Urdu) |
| `voicestudio_url` | `"auto"` | Where the VoiceStudio app listens. `auto` reads the address the app writes to `%APPDATA%\VoiceStudio\backend.json` each time (4900 on 3 Dec 2026; the port is not fixed) |
| `voicestudio_model` | `"omnivoice"` | `omnivoice` (600+ languages) or `voxcpm2` (download it in the app first) |
| `zonos_url` | `"http://127.0.0.1:1919"` | Where the ZONOS3 server listens |
| `chatterbox_python` | `'E:\KinoVoice\chatterbox\Scripts\python.exe'` | The Chatterbox venv made by `08-voice.ps1` |
| `duck` | `0.02` | How loud the old speech stays under a new line (0.02 is about -34 dB; 0 mutes it). Shots where someone talks without a scripted line are turned down too. Music and effects outside speech are untouched |
| `max_speedup` | `1.3` | A translated line longer than its slot is sped up this much at most, then cut with a fade |

### `[paths]`

| Setting | Default | What it does |
|---|---|---|
| `projects` | `"projects"` | Where each run's folder (state, log, Shorts copy) goes. Relative = inside this repo |

### `[presets.<name>]`: your content types

Used with `.\run.ps1 -Preset <name> -Idea "..."`. A preset's `style` replaces `[film] style`; `[film] always` still applies.

To add one, copy a block, give it a new name, and change the text:

```toml
[presets.horror]
genre = "horror"
tone = "tense, dark"
duration_s = 45
style = "Two friends in an abandoned house at night. Short whispered lines, a sound they can't explain, a jump scare at the end. Torch light only."
```

Then: `.\run.ps1 -Preset horror -Idea "..."`

---

## Settings outside this file

| What | Where | When to touch it |
|---|---|---|
| Gemini API key | `config\gemini.env` | Set or replace with `.\setup\05-gemini.ps1` |
| Hugging Face token (faster downloads) | Windows user variable `HF_TOKEN` | Only for downloads |
| Engine internals (warm models, VRAM, ports) | `E:\Kinoloom\tool\settings.yaml` | Normally never. On 32 GB RAM keep `warm_models: false`, `warm_video: false`, `vram.auto_offload: true` |
| Story scripts | `stories\*.txt` | Your scripts for `-IdeaFile` |
| Product photos | `products\<name>\` | For `-ProductImage` ads |
| Your voices | `voices\<name>\sample.wav` | Made by the Voices tab or `voice-add`. Not committed |
| Studio uploads, pictures, dubbed videos | `uploads\`, `images\`, `dubbed\` | Made by the Studio. Not committed |

## If something breaks after an edit

Run `.\run.ps1 -ShowConfig`. A typo shows up as an error naming the line. The common ones: a missing `"`, a missing `]` in a list, or two settings with the same name. `config\settings.example.toml` has the original values to copy back from.
