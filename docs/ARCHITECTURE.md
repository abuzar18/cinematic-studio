# How it fits together

Read this before opening the code. It says where each job lives, so you only open the file you need. Decisions and their reasons are logged in `CLAUDE.md` (mirrored in `AGENTS.md`). The last review's findings are in `CLAUDE.md` under 4 Dec 2026.

## The pieces

```mermaid
flowchart LR
    subgraph You
        S[Studio page<br>127.0.0.1:8770<br>ui.html + ui.py]
        R[run.ps1]
        T[python -m kino ...]
    end
    S -- builds the same args --> K
    R -- maps -Flags to --flags --> K
    T --> K
    K[kino driver<br>pipeline/kino/cli.py]
    K -- HTTP --> E[Kinoloom engine<br>127.0.0.1:8080<br>E:/Kinoloom]
    E --> F1[ComfyUI 8188<br>stills, post]
    E --> F2[ComfyUI 8189<br>LTX-2.5]
    E --> F3[ComfyUI 8199<br>MiniMax H3]
    E --> F4[Qwen farm<br>pictures]
    K -- writer calls --> B[kino bridge<br>127.0.0.2:8765-8768<br>claude / codex / ollama / gemini]
    E -- shot prompts --> B
    K -- dubbing only --> V[VoiceStudio<br>port from backend.json]
    K -- ffmpeg --> X[extras, fast cut,<br>vertical copy, dubs]
```

- The engine does the filming. Our driver plans, watches, fixes and finishes.
- The bridge binds 127.0.0.2 on purpose: the engine slows down "local" writers on 127.0.0.1 during renders.
- VoiceStudio is opened only by a dub and closed again by that dub.

## One film, start to finish

```mermaid
flowchart TD
    A[idea or script<br>+ photos, flags, Extras: block] --> B[cmd_new<br>read_idea, script_extras,<br>collect_people, film_kit]
    B --> C[create project<br>cast first: product, series cast,<br>photo people, place]
    C --> D[step_story<br>one writer request up to 60 shots<br>+ STORY RULES, photo_ids,<br>register_new_cast]
    D --> E[cast stage<br>casting.ensure_cast_refs:<br>portraits only for people without photos]
    E --> F[step_render<br>engine renders takes,<br>driver polls, retries, frees RAM]
    F --> G[assemble<br>master film]
    G --> H[fast cut<br>tighten.py: whisper-timed<br>trims + script-line subtitles]
    H --> I[vertical copy<br>shorts.py]
    I --> J[extras copy _post.mp4<br>extras.py: watermark, end card,<br>subtitles, music, covers, posting text]
    J --> L[(projects/&lt;film&gt;/final)]
    L -. later .-> M[dub.py: new language<br>over the same picture]
```

`state.json` in the film folder records the stage. `-Resume` carries on from it. Order of settings for extras: brand kit, then the series' extras, then the film's own flags.

## Real people from photos

```mermaid
flowchart LR
    P[Studio person box<br>or --cast-person NAME files<br>up to 3] --> L[look note<br>or the script's Characters line<br>cli.script_look]
    L --> AP[add_person: cast id,<br>tier main, body = look,<br>photos as herorefs]
    AP --> SR[STORY RULE: use these ids]
    SR --> PI[photo_ids: writer's own id<br>mapped back to the photo person]
    PI --> EN[engine keeps name, tier, look,<br>photos: storygen._write_bible]
    EN --> PL[cast stage: avatar.ensure_plates<br>Qwen redraws each person: close/medium/full,<br>scored against the photos, tagged plate:*]
    PL --> RF[ltx_refs: 1 slot per person<br>LTX 4, H3 5, + place;<br>the plate that fits the shot size]
    EN --> OF[opening_frames: Qwen gets<br>up to 4 refs + 'The people: looks']
```

- The look words are how the engine tells two people apart. A person without a look note gets the line from the script's `Characters:` list.
- Put the best solo, front-facing photo first. The engine uses one picture per person per shot: the plate that matches the shot size (`ltx_refs._plate_for_shot`), else the first photo.
- The engine copies everything in that picture, text on clothes included. Plates are drawn without text.
- After the render, shots whose faces failed the engine's QA are rendered again once (`[film] face_retries`), with their opening frame made again first when it scored under `frame_floor`.

## Where each job lives

| File | Job |
|---|---|
| `cli.py` | Every command; film driver (`drive`, `step_story`, `step_render`); people, kits, extras flags |
| `engine.py` | HTTP client for Kinoloom (`/api/projects/...`) |
| `writers.py`, `bridge.py` | Writer chain (Gemini, Claude, ChatGPT, Ollama) and the OpenAI-style bridge over the CLIs |
| `casting.py` | Portraits and place pictures for the cast stage |
| `avatar.py` | Identity plates of photo people (close/medium/full, same face, no text) |
| `promptcraft.py` | Before the render: trims the engine's fantasy-only story rules, checks the story's shot list and every take's prompts and opening image in code, sends only the failing parts back to the writer, adds a head-count line, imports the prompts |
| `review.py` | Before the render, two passes: a reviewer (Claude by default) reads the whole story, then every shot prompt, against the script and the cast sheet; must-fix findings that quote their proof go back to the writer, who may reject them; changed shots are reviewed once more |
| `framecheck.py` | At the engine's keyframes gate: a vision model (Gemini, else Ollama qwen3-vl:8b) checks every opening frame against each person's picture; failing frames get a rewritten picture prompt and are made again before any video renders |
| `fixer.py` | After the render: per-person face check of every shot, cause (frame/duplicate/drift/missing), prompt rewrite with the engine's own brief, re-render; up to `face_retries` rounds |
| `face_tool.py` | Runs in the engine's Python: ArcFace likeness and face boxes (InsightFace is not in ours) |
| `series.py` | Series memory, season plan, cast carried between episodes |
| `history.py` | Prompt history and "continues an earlier film" |
| `extras.py` | Everything added after the film: one ffmpeg pass, libass text, covers, posting text |
| `brand.py` | Named brand kits (`brand/<slug>/kit.json`, default in `brand/default.txt`) |
| `tighten.py`, `shorts.py` | Fast cut with subtitles; vertical copy (`smart` frames each cut on its faces) |
| `dub.py`, `voice.py`, `voice_worker.py` | New language for a finished film; VoiceStudio client |
| `ui.py`, `ui.html`, `studio.py` | The Studio page, its API, uploads, Make a picture |
| `jobs.py` | Task progress files for the Tasks panel (`jobs/<id>.json`) |
| `layout.py` | Film folder layout (`story`, `raw`, `clips`, `final`, `work`) |
| `memory.py` | Frees RAM from idle engine parts every minute |
| `enginecheck.py` | Warns when one of our engine changes was undone |
| `notify.py` | Windows pop-ups for unattended runs |
| `config.py` | `config/settings.toml` (example in `config/settings.example.toml`) |

## What we change inside Kinoloom

Kinoloom lives outside this repo. Our setup scripts patch a few of its files. Each patch keeps a backup next to the file and can be undone with `-Undo`.

| Script | File | Change |
|---|---|---|
| `setup/06-ltx-720p.ps1` | `tool/video_models_user.json` | adds the 720p LTX model `ltx25_s6_cq_720` |
| `setup/10-engine-castline.ps1` | `tool/chain_studio.py` | `LTX_CAST_LINE = False` (one person showed up twice) |
| `setup/11-engine-tune.ps1` | `tool/chain_studio.py` | continuous takes at 720p |
| `setup/11-engine-tune.ps1` | `tool/settings.yaml` | `evict_keep_conditioning: false` (idle parts give back RAM) |
| `setup/11-engine-tune.ps1` | `tool/settings.yaml` | `key_image_candidates: 3`, `key_image_min_likeness: 0.4` (opening frames must look like the cast) |
| `setup/12-ltx-start-frame.ps1` | `tool/chain_graphs.py`, `chain_engine.py`, `chain_studio.py`, `prompt_check.py` | LTX shots start exactly on their opening frame (pinned as frame 0 on link 0), and the prompt writer is told so |
| `setup/13-prompt-craft.ps1` | `tool/prompt_check.py`, `tool/movie_prompts.py` | shot prompts ask for paced acting, body-language feelings, listener reactions and simple hands; opening images show the first instant of the action, not a portrait |

Two things can undo these patches without warning:

- Kinoloom's settings page writes its whole in-memory config back to `settings.yaml`. If you change any setting there before restarting the engine, the old values come back.
- An engine update replaces the files.

`enginecheck.missing()` looks for all of them. Any that are gone show up in the film log, in `kino status` and as a red line in the Studio.

Things we rely on but do not change:

- The engine keeps an existing cast member's look and pictures when the story is written (`storygen._write_bible`).
- It gives each person one reference slot per shot (`ltx_refs.resolve_reference_set`).
- The linter checks that a shot's characters fit the reference budget.

## Options: CLI, run.ps1 and Studio

Everything a user would set is in all three places. These are the exceptions:

- `kino ui --port`, `kino bridge --port` and `--no-browser` are plumbing, so they are CLI only.
- Series are created and planned in the Studio or with `python -m kino series new|plan|list|extras`. run.ps1 only makes episodes (`-Series NAME -Episode N`).
- Brand kits are full objects in the Studio. The CLI also has `--rename` and `--clear` for them.
- In run.ps1, switch an on/off extra off with `:$false` (for example `-Subtitles:$false`).

`ParityTests` in `pipeline/tests/test_kino.py` lists every argparse option and looks it up in `ui.py` and `run.ps1`, so a new flag missing from either fails the tests.

## Tests

```powershell
cd pipeline; python -m unittest discover -s tests -t .
```

Stdlib only, about 25 s, no engine needed. `python -W error -m compileall -q kino` catches stray backslashes in strings.
