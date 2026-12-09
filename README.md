# Cinematic videos

One idea in, a finished short film out: real motion, dialogue with lip sync, and sound effects rendered together with the picture. Everything renders on this PC (RTX 3070 8 GB). The story and shot prompts are written by Claude or ChatGPT on the plan you already pay for, with no API key needed.

Case study (architecture, decisions, what broke and how it was fixed): https://abuzar18.github.io/projects/cinematic-studio/

```
idea -> story + shots (Claude / ChatGPT) -> cast stills (Qwen-Image) -> shots with sound (LTX-2.5) -> QA -> final cut
```

The engine is [Kinoloom](https://github.com/harlixay7/Kinoloom) (MIT) at `E:\Kinoloom`. This repo is the driver: settings, the Claude/ChatGPT bridge, one-command runs that survive a crash or reboot.

## Models (not in this repo)

No model weights, renders, photos or keys are kept in git. The setup scripts download the models and check them against SHA-256 hashes:

| Model | Used for | Size | Installed by | Lives in |
|---|---|---|---|---|
| LTX-2.5 22B W4A8 | video with its own sound and speech | ~45 GB together with the two image models | `setup\02-engine.ps1` (weights mode 3) | `E:\Kinoloom\models\` |
| Qwen-Image 2.1, Z-Image Turbo | cast portraits, places, opening frames | (in the 45 GB above) | same | same |
| MiniMax H3 Singularity (optional) | hero shots | ~34 GB | `setup\04-h3.ps1` | same |
| faster-whisper large-v3-turbo | trimming shots to the spoken moment, subtitles | 1.5 GB | first fast cut | Hugging Face cache |
| qwen3:8b on Ollama (optional) | last writer in the chain, CPU only | 5.2 GB | `ollama pull qwen3:8b` | Ollama's models folder |
| VoiceStudio (optional) | dubbing into another language | managed by the app | the VoiceStudio installer | the app's own cache |

`setup\09-models-home.ps1` can move every model folder to one place (`E:\Models`) and leave links behind, so nothing has to be reconfigured.

**Daily start:** double-click `Start-All.bat`. It starts the engine, waits for it, then opens the Studio page in your browser. `.\setup\00-check.ps1` tells you what is missing.

## One-time setup

One command, in a VS Code terminal (PowerShell) in this folder:

```powershell
.\setup.ps1
```

It does every step below in order, skips what's already done, and logs to `setup\logs\`. Stay at the PC for the first few minutes: there's one Windows admin prompt, the model licence question, and maybe a Visual C++ prompt (press Enter). After that it runs on its own for 1.5-4 hours. If anything breaks, run it again. When it says so, reboot.

Options: `-WithH3` adds MiniMax H3 for hero shots (recommended, see below), `-WithCodex` adds the ChatGPT writer, `-AcceptLicenses` skips the licence question once you've read the licences.

### Quality setup: LTX-2.5 + MiniMax H3

| Shot tier | Model | Why |
|---|---|---|
| hero (close-ups, big reveals, ~15%) | MiniMax H3 Singularity 1080p | 3rd on the Nov 2026 blind-vote board with audio, native stereo sound, strong faces. ~20 min/shot |
| standard, volume | LTX-2.5 | 26th on the board but ~6 min/shot, keeps films overnight-sized |

`setup\04-h3.ps1` (run by `setup.ps1 -WithH3`) downloads the 5 H3 files (~34 GB) from Hugging Face, checks each against Kinoloom's SHA-256, registers them and sets `hero = "minimax_h3_singularity32"` in `config\settings.toml`. To put H3 on every shot, set `standard` to the same id; films get about 3x slower.

**H3 licence:** not allowed in the EU, UK, South Korea or USA. Monetized videos are fine elsewhere, and you must label published videos as AI-generated. The script asks you to confirm before downloading.

The individual steps, if you want to run one by hand:

| Step | Command | Time | Notes |
|---|---|---|---|
| 1 | `.\setup\01-pagefile.ps1` in an **admin** PowerShell, then reboot | 2 min | 64 GB page file on C: + memory compression. Needed with 32 GB RAM |
| 2 | `.\setup\02-engine.ps1` | 20-60 min | Engine, ComfyUI, its own Python. ~6.3 GB |
| 2b | same script, in the weights menu pick mode **[3]**: **LTX-2.5**, **Qwen-Image 2.1**, **Z-Image Turbo** | 1-3 h | ~45 GB, SHA-256 checked. Skip MiniMax H3 (94 GB, 20 min per clip) |
| 3 | `claude auth login` | 1 min | The CLI login on this PC has expired |
| 3b | `.\setup\03-writers.ps1` (add `-InstallCodex` for the ChatGPT option, then `codex login`) | 2 min | Confirms the writers answer |
| 4 | `.\setup\00-check.ps1` | | All green |
| 5 (optional) | `.\setup\09-models-home.ps1`, then `-Apply` | 10-20 min | Moves every model into `E:\Models` with links at the old places |
| 6 | `.\setup\10-engine-castline.ps1 -Apply`, then restart the engine | 1 min | Stops the engine from describing everyone in a take in every shot, which made one person appear twice |

If a download breaks, run the same step again: finished parts are skipped.

## Easiest: Cinematic Studio (no commands)

Double-click the **Cinematic Studio** icon on your desktop (made by `setup\07-desktop-icon.ps1`), or **`Start-All.bat`** in File Explorer (opening it inside VS Code only shows its text). It starts everything in turn and waits for each: the Kinoloom engine (`start.bat`), then the Studio page in your browser. VoiceStudio is not opened (it holds about 8 GB of RAM even when idle): a language change opens it by itself, and `-WithVoice` opens it straight away. While the Studio is open it also frees RAM every minute from engine parts that have finished their job (the picture engine after casting, for example), so a render and your browser keep room; `python -m kino free-memory` does one pass by hand. Anything already running is left as it is, so clicking it twice is harmless. `Studio.bat` alone still opens just the Studio, and pressing Start there also starts the engine if it is off. Your browser opens a page with four tabs: **Make a film** (the full 4-step version), **Quick video** (one box for what should happen, plus language and length; add up to 3 real people with their own photos, a place or any object if you like, everything else sits under More options), **Make a picture**, and **Brand, voices & tools** (your brand kit, your voices, dubbing your own video, a vertical copy of any video). Making a film is four steps: pick what to make (each type explained), give the story (short idea, saved script, or write a new one), choose length and options (it shows how many shots and how long the render takes), review and press Start. Step 3 also has the spoken language, the story writer and the video models. The right side lists your films with Watch / Fast cut / Folder / Stop / Resume / 🗣 Language buttons and a Start engine button. Above the films, **Tasks** lists everything running or just finished (films, language changes, vertical copies): what step it is on, a progress bar, time left, the last log lines, and Stop, Run again (a film carries on where it stopped), Open result and Folder buttons. While something runs, the top of the page shows a thin progress line and a "⏳ 1 running · 42%" badge, and the browser tab shows the percentage. A task with no news for 15 minutes gets a "may be stuck" warning. **Real people from photos** (Quick video, and step 2 of Make a film): up to 3 people, each with their own photos and the name the script uses, say Ayesha and Mehwish talking to each other. They join the cast with those faces before the story is written, and the writer has to use them under those names instead of inventing new people; when a script lists `Characters:`, the names fill in by themselves. **Continues an earlier film** (step 2 of Make a film, and in Quick video) makes a part 2: the writer gets the earlier film's prompts and cast, so the same people come back. **Recent prompts** at the bottom of the right side lists every idea, script, picture description and language change you gave, with Use again and Continue this film buttons. **Series** is for a show you post episode by episode (say 1.5 minutes each on YouTube). Make a series once (name, what it is about, language, style, episode length), then either press **Make next episode** and say what should happen, or first **Plan the season**: the writer lays out up to 80 episodes in one go, or cuts your own long script (from `stories\`) into episodes without changing a line. Every episode gets the series memory (who is who, the last 5 episodes, what comes next) and starts with the same people and the same face pictures as the episodes before it. Series live in `series\<name>\` (not in git). Every film folder has the same layout: `story\` (the idea, the writer's prompt and replies), `raw\cast\` (people and place pictures), `raw\audio\` (the film's sound, the background without voices, the voices alone), `clips\` (every shot, hard-linked from the engine), `final\` (the film, fast cut, vertical copies, every language with subtitles) and `work\` (files a rerun reuses). Older films move into it the first time they are resumed or dubbed. **Extras** sit in one box in four places: Quick video, step 3 of Make a film, the Series tab (every new episode gets them) and **✨ Extras** on each finished film. Brand: a watermark (your logo and/or @handle, see-through if you like) and a channel icon end card (your icon pops in round at the end, with the channel name and a Subscribe button). Save them as a **brand kit** (one for your channel, one for each client) in **Brand, voices & tools**, then pick a kit per video, or none; a kit marked as the default is picked for you, and a series can have its own. **Make a picture** has a "What is the picture for" choice (clean, thumbnail, poster) that leaves room for text you add later. Hover over any button for what it does, or press **❓ Help** at the top. Pictures: a start picture, an end picture or banner, a side picture (small, framed, in a corner the whole video: the thumbnail look). Text: subtitles in the script's own words (classic, or pop: each word lights up as it is said), one line the whole time, a hook over the first seconds, a line over the last seconds, a progress bar. Sound: background music that dips when people speak, the level set to YouTube's -14 LUFS, and an optional clean-voice pass; a light picture polish too. Posting: cover pictures to upload as the thumbnail (16:9 and 9:16, from the best frame or your picture, with big words) and a title, description and hashtags from the writer. Everything goes on a copy named `..._post.mp4` (**▶ With extras**, **🖼 Cover**, **📝 Posting text** on the card), so the film itself never changes; a new language gets them too. A script can ask for them itself with an `Extras:` block (`Subtitles: on`, `Hook text: ...`, `Cover text: ...`), which `docs\SCRIPT-WRITER-PROMPT.md` teaches the writer to add. It runs only on this PC (127.0.0.1:8770); closing it never stops a render.

## Same film, another language

A finished film can be re-voiced in Urdu, Hindi, Punjabi, English or Arabic without rendering it again: the lines are translated, spoken in each character's own cloned voice (or yours), and laid over the same picture. You also get one file holding every language as a separate audio track. Your own recorded videos can be dubbed the same way, in your voice. In the Studio: **🗣 Language** on a film, or the **Voices & tools** tab. From the terminal: `.\run.ps1 -Dub <folder> -To Hindi`.

It uses the VoiceStudio app as its voice engine: keep it open while dubbing. Lips still move for the old words. Details, limits and the engine choice: [docs/VOICES.md](docs/VOICES.md).

## Commands

Every command and flag, with examples: [docs/COMMANDS.md](docs/COMMANDS.md). In the terminal: `.\run.ps1 -Help` (quick card with your presets) or `Get-Help .\run.ps1 -Detailed`.

## Settings

Everything is in one file, `config\settings.toml`. The guide [docs/CONFIG-GUIDE.md](docs/CONFIG-GUIDE.md) has an "I want to... change this" table and every setting explained. `.\run.ps1 -ShowConfig` shows what is active and which writers are ready.

## Making a film

Start the engine and leave its window open:

```powershell
E:\Kinoloom\start.bat
```

Then:

```powershell
.\run.ps1 -Idea "A lighthouse keeper finds a message in a bottle during a storm and reads it aloud"
```

| Option | What it does |
|---|---|
| `-Writer claude` / `codex` / `manual` / `builtin` | Who writes. Default `claude` (in `config\settings.toml`) |
| `-Duration 30` | Seconds. 5 s per shot, so ~6.5 min of render per shot |
| `-Checkpoints` | Stops after the story, keyframes and review so you can approve them in the web app |
| `-StoryOnly` | Writes and validates the story, renders nothing |
| `-Resume <folder>` | Continues a run from where it stopped. If the run is waiting at a checkpoint, this approves it |
| `-Status` | Lists every run and its live state |
| `-Language Urdu` | Spoken language. Script lines are kept word for word |

The finished film path is printed at the end and saved in `projects\<folder>\state.json`. A JSON log of every step is in `projects\<folder>\run.log.jsonl`.

### Presets, ads, Shorts and longer films

| You want | Command |
|---|---|
| Kids banter | `.\run.ps1 -Preset kids -Idea "..."` |
| Desi family comedy | `.\run.ps1 -Preset desi -Idea "..."` |
| Mystery / story | `.\run.ps1 -Preset mystery -Idea "..."` |
| **Product ad from your photos** | `.\run.ps1 -ProductImage .\products\fizzo-cola -ProductName "Fizzo Cola" -Idea "..."` |
| A longer film | `.\run.ps1 -Idea "..." -Duration 120` (24 shots, ~2-3 h on LTX) |
| Vertical copy of any video | `.\run.ps1 -Shorts "path\to\video.mp4"` |

Every film also gets a 1080x1920 Shorts copy next to it (`[film] shorts` in settings). Presets live in `config\settings.toml` under `[presets.*]`; copy a block to make your own. `[film] always` holds the rules added to every film (real-time action, continuity, establishing shots).

**Ads:** put 1-4 clear product photos (front, side, label close-up, plain background; png/jpg/webp under 25 MB) in `products\<name>\`. The product joins the cast as `product` with those photos as its reference pictures before the story is written, so the writer puts it in the shots and the video model sees the real product. Without `-Preset`, product photos switch on the `ad` preset (20 s).

### Unattended runs: what happens without you

Runs are on autopilot: no approvals. You get a **Windows notification** for:

| Notification | Meaning | You do |
|---|---|---|
| Film ready | Final film and Shorts copy are saved | Watch it |
| Film paused, retrying by itself | The AI writer failed (usage limit, closed bridge window) | Nothing. It restarts the bridge and continues; from the 2nd failure on it moves down the writer chain: **Claude, ChatGPT, Gemini, Ollama**, then back to Claude |
| Film looks stuck | No progress for 60 min (a hung engine job) | Close `start.bat`, start it again, then `.\run.ps1 -Resume <folder>` |
| Film needs you | 12 automatic retries used up, or someone pressed Stop | Open the web app, then `-Resume` |

Every notification is also saved in `projects\<folder>\notifications.log`. Tune it under `[auto]` in `config\settings.toml`.

### Writers

- **claude**: a small bridge window opens (`python -m kino bridge`) and the engine talks to Claude through it for the story and every shot prompt. **Leave that window open until the film is done.**
- **codex**: same bridge, using your ChatGPT plan through the Codex CLI.
- **manual**: the story prompt is copied to your clipboard. Paste it into claude.ai or chatgpt.com and save the reply to the file it names. Shot prompts then also need pasting on the web app's Shots page, so this is the slow option.
- **builtin**: whatever is set under AI writer in the web app (an API key or Ollama).

- **gemini**: Google Gemini on a free AI Studio key. Save the key once with `.\setup\05-gemini.ps1` (stored in `config\gemini.env`, never committed). Free keys have a daily cap.
- **ollama**: a local model (`qwen3:8b`) on your CPU. Free, unlimited, offline; slower and plainer than Claude, so it is last in the chain. It never touches the GPU, so renders keep full speed.

Backup order when a writer fails: `[auto] fallback_writers` (default ChatGPT, Gemini, Ollama). Gemini is skipped until its key is saved. Switch writers by hand with `.\run.ps1 -Resume <folder> -Writer codex`.

## Many characters

- A film or series can have as many characters as you want. Each gets a tier: `main`, `supporting`, `recurring` or `crowd`.
- Each shot can carry 5 reference pictures with LTX-2.5: one per named character on screen, plus the place. So 3-4 named people per shot. Anyone extra becomes background crowd, or the action is split across shots.
- For a series, keep the same cast across episodes so faces stay the same: build the cast once in the web app (Casting, Cast & World) and every new project starts from it.

## Running on 32 GB RAM

The engine is written for 64 GB. On 32 GB it still runs; it just pages more. Why it works:

- The GPU holds one model at a time. Kinoloom unloads idle models after 8 minutes (`vram.auto_offload`).
- Weight files are loaded memory-mapped where ComfyUI can, so Windows can drop those pages and read them back from the NVMe drive when RAM runs short.
- Your page file (64 GB on C:) plus 32 GB RAM gives a commit limit of 96 GB. The whole LTX-2.5 set is 28.8 GB on disk, so even fully loaded it fits with room to spare. Out-of-memory crashes come from hitting the commit limit, and the default 12 GB page file is what makes that likely today.
- C: and E: are separate NVMe drives (~3 GB/s each), so paging and weight streaming don't fight over one disk.

What you need to do:

1. Run `01-pagefile.ps1` once and reboot.
2. Before a render, close Chrome. Right now it holds ~6 GB. Run `00-check.ps1` and look for **RAM free now** at 20 GB or more.
3. Leave these at their defaults in `E:\Kinoloom\tool\settings.yaml`: `warm_models: false`, `warm_video: false`, `vram.auto_offload: true`. Keeping models warm is a 64 GB setting; on 32 GB it pushes the working set into the page file.
4. Don't use Image Studio while a film renders. Two farms loaded at once is the main thing that runs RAM out.
5. MiniMax H3 is the heaviest model (15.7 GB text encoder + 11.8 GB transformer). Keep it on hero shots only until a test film shows it is stable on 32 GB. If H3 shots crash, empty `hero` in `config\settings.toml` and everything renders on LTX-2.5.

Expect each shot to take longer than the 6 minutes measured on 64 GB. My guess is 1.2-2x, but the first smoke test will give the real number. If a long seamless take crashes, set `seamless_takes` off for that project in the web app so each shot renders on its own.

Hardware fix when you want it: you have 2 of 4 slots used (2 x 16 GB DDR5-6400). Adding another 2 x 16 GB kit of the same speed makes 64 GB. With four DDR5 sticks the board may run them a bit slower than 6400, which matters far less than not paging.

## Speed

| Knob | Effect |
|---|---|
| Keep `start.bat` open between films | ComfyUI and the web app stay up; no cold start |
| Shorter `-Duration` | Linear: 30 s ≈ 40 min, 60 s ≈ 80 min on 64 GB; more on 32 GB |
| `video_family` in `config\settings.toml` | Pick a faster preset id from the web app's Generate tab. Empty = LTX-2.5 quality (1080p) |
| Claude/ChatGPT bridge | Writes shot prompts while the GPU renders other shots, so the GPU never waits on text |

## When something goes wrong

| Symptom | Fix |
|---|---|
| `engine not reachable` | Start `E:\Kinoloom\start.bat` |
| `Failed to authenticate` from claude | `claude auth login`. For long unattended runs use `claude setup-token` and set `CLAUDE_CODE_OAUTH_TOKEN` |
| Exit code 3 (waiting for your OK) | Approve in the web app, then `-Resume` |
| Exit code 2 (render stopped) | Web app > System > Logs, then `-Resume` |
| Out of memory / crash on a long take | Check the page file (`00-check.ps1`), close Chrome, turn `seamless_takes` off for the project |
| `a claude bridge is already running` | Close the old bridge window, then run again with the other writer |
| Face changes between shots | Web app > Casting: approve better portraits for that character, then rerender the shot |

## Development

```powershell
cd pipeline; python -m unittest discover -s tests -t .
```

Stdlib only, Python 3.11+. Code lives in `pipeline\kino\`: `engine.py` (HTTP client), `writers.py` (claude / codex / manual), `bridge.py` (OpenAI-style endpoint over the CLIs), `cli.py` (runs, state, resume), `casting.py` (portraits and places), `tighten.py` (fast cut + captions), `shorts.py` (vertical copy), `dub.py` + `voice.py` (re-voicing in another language), `ui.py` + `ui.html` + `studio.py` (the Studio page), `jobs.py` (the Tasks list: each job writes its step and progress to `jobs\<id>.json`), `notify.py` (Windows pop-ups).
