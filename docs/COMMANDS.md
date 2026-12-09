# Commands and flags

Everything runs from a PowerShell window in this folder (`E:\PROJECTS\cinematic vedios`). The engine must be running first: `E:\Kinoloom\start.bat`.

**Easiest of all: double-click `Studio.bat`** for the point-and-click page (same as `.\run.ps1 -UI`). Everything below is for when you prefer typing. Anything started from the Studio shows up in its **Tasks** list with progress and a Stop button; runs started from this terminal show their progress in the terminal instead.

Quick card in the terminal: `.\run.ps1 -Help`. Settings (what the flags don't cover): [CONFIG-GUIDE.md](CONFIG-GUIDE.md).

---

## 1. The main command: `run.ps1`

`run.ps1` does one of eight jobs. Pick the job by its flag:

| Job | Command |
|---|---|
| Make a new film | `.\run.ps1 -Idea "..."` or `.\run.ps1 -IdeaFile .\stories\my-script.txt` |
| Continue a stopped or paused film | `.\run.ps1 -Resume <folder-name>` |
| See all films and their state | `.\run.ps1 -Status` |
| Start everything (engine, then Studio) | double-click `Start-All.bat`, or `.\setup\start-all.ps1` (`-WithVoice` opens VoiceStudio too; a dub opens it by itself) |
| Every new episode of a series with the same extras | `cd pipeline; python -m kino series extras <series> --outro ..\banner.png --subtitles` (or the Series tab) |
| Banner at the end, subtitles, a credit line, a logo on a finished film | `.\run.ps1 -Extras <folder-name> -Outro .\banner.png -Subtitles -Caption "Dr Rabia, Psychologist"` |
| Free RAM held by idle engine parts | `cd pipeline; python -m kino free-memory` (the Studio does it every minute) |
| See every prompt you gave, newest first | `.\run.ps1 -History` |
| Start a series (episodes of one show) | `cd pipeline; python -m kino series new --title "Ghar Ki Baatein" --premise "A Lahore family of five..." --language Urdu` |
| Plan its season (or split your own long script) | `python -m kino series plan ghar-ki-baatein --episodes 20` (add `--script-file ..\stories\season1.txt`) |
| Make the next episode | `python -m kino new --series ghar-ki-baatein "what happens in it (optional)"` (`--episode 4` for a given one) |
| List series and what is next | `python -m kino series list` |
| Dub again from scratch (new translation and voices) | `cd pipeline; python -m kino dub <folder> --to Urdu --fresh` |
| Tidy an old film folder into story/raw/clips/final/work | happens on its own the next time the film is resumed or dubbed |
| See your settings and which writers work | `.\run.ps1 -ShowConfig` |
| Make a vertical Shorts copy of any video | `.\run.ps1 -Shorts "path\to\video.mp4"` |
| Same finished film in another language (no re-render) | `.\run.ps1 -Dub <folder-name> -To Hindi` |
| Your own video in another language, in your voice | `.\run.ps1 -DubVideo .\my-video.mp4 -To Urdu -Voice me` |
| Show the quick card | `.\run.ps1 -Help` |

### Flags for a new film

| Flag | What it does | Example |
|---|---|---|
| `-Idea "text"` | The story idea in one or a few sentences. Claude writes everything else: characters, scenes, shots, dialogue | `-Idea "Ammi finds out who ate the last paratha"` |
| `-IdeaFile path` | A whole script from a text file: scenes, actions, exact dialogue. Use this instead of `-Idea` for long stories (no quote problems) | `-IdeaFile .\stories\eid-goat-chase.txt` |
| `-Preset name` | A ready-made content type: its own director's notes, genre, tone and length. See section 2 | `-Preset desi` |
| `-Duration seconds` | Film length. 5 seconds per shot, so 30 = 6 shots, 90 = 18 shots. Overrides the preset's length | `-Duration 60` |
| `-Title "text"` | Film name (folder and file names). Default: the first line of the idea | `-Title "Sultan Ka Escape"` |
| `-Genre "text"` | Overrides the genre (preset or empty) | `-Genre "action comedy"` |
| `-Tone "text"` | Overrides the tone. The realism `look` from settings is always added after it | `-Tone "funny, chaotic"` |
| `-Writer name` | Who writes the story and shot prompts for this film: `claude`, `codex` (ChatGPT), `gemini`, `ollama`, `manual`, `builtin` | `-Writer codex` |
| `-ProductImage path` | Product photos for an ad: a folder or image files (png/jpg/webp). The product joins the cast so the video shows the real thing. Turns on the `ad` preset if you gave none | `-ProductImage .\products\fizzo-cola` |
| `-ProductName "text"` | What the product is called in the story | `-ProductName "Fizzo Cola"` |
| `-After <folder>` | This film continues an earlier one (part 2, next episode). The writer gets the earlier film's prompts and its people (names, looks), up to 5 films back, so the same characters return and nothing is retold | `-After 20261203-1340-paratha-case` |
| `-ItemMode ad\|object` | With `-ProductImage`: `ad` (default) makes an ad; `object` just puts the thing in the story (a guitar, a car, a gift) | `-ItemMode object` |
| `-Language "text"` | Spoken language for this film: `"Roman Urdu"`, `Urdu`, `Hindi`, `Punjabi`, `English`. Empty = the language the script is written in. Script lines are always kept word for word | `-Language "Roman Urdu"` |
| `-StoryWriter name` | Who writes the story and dialogue for this film (the shot prompts still use `-Writer`) | `-StoryWriter claude` |
| `-VideoModel id` | Model for normal shots: `ltx25_s6_cq_720` (720p, ~5 min a shot) or `ltx25_s6_cq` (1080p, 2-3x slower) | `-VideoModel ltx25_s6_cq` |
| `-CloseupModel id` | Model for hero close-ups: `minimax_h3_singularity32` (best faces, ~20 min a shot) or `same` (the normal-shot model) | `-CloseupModel same` |
| `-PersonImage path` | Photos (or a folder) of a real person, e.g. you. They join the cast and keep their face | `-PersonImage .\uploads\me` |
| `-PersonName "text"` / `-PersonDesc "text"` | Name and a short look note for that person | `-PersonName Abuzar -PersonDesc "man in his 30s, navy blazer"` |
| `-Person "Name=photos"` | Up to 3 real people, each with their own photos (a folder, or files split by `;`). They play themselves under that name; the writer invents nobody in their place. Use the names the script uses | `-Person "Ayesha=.\uploads\ayesha" -Person "Mehwish=.\uploads\mehwish"` |
| `-PersonLook "Name=look"` | Optional look note for one of those people | `-PersonLook "Mehwish=woman of 26, thin glasses"` |
| `-PlaceImage path` | Photos (or a folder) of a place; shots set there use it as the background | `-PlaceImage .\uploads\shop` |
| `-PlaceName "text"` / `-PlaceDesc "text"` | Name and a short note for that place | `-PlaceName "my shop"` |
| `-Checkpoints` | Stop after the story, the first frames and the review for your OK in the web app. Without it: fully automatic | `-Checkpoints` |
| `-StoryOnly` | Write the story and shot list, then stop. Render later with `-Resume` | `-StoryOnly` |
| `-NoPlates` | Use the -Person photos as they are. By default each person first gets clean close, medium and full pictures (same face, the film's outfit, poses from the script, no text), each checked against the real photos | `-NoPlates` |
| `-ShortsMode smart\|crop\|blur\|off` | Vertical version for this film: `smart` (default) follows the faces cut by cut, two people sit one above the other; `crop` fills the phone screen (best for dialogue close-ups), `blur` keeps the whole picture, `off` none. Default: the preset's choice (kids3d = crop), else settings | `-ShortsMode crop` |
| `-NoStyle` | Skip the director's notes (preset or `[film] style`) and the `[film] always` rules for this film | `-NoStyle` |
| `-VerboseLog` | More detail in the window and the log | `-VerboseLog` |

### Flags for `-Resume`

| Flag | What it does |
|---|---|
| `-Resume <folder>` | Folder name from `-Status` (or the full path). Continues from where it stopped: finished shots are kept. If the film waits at a checkpoint, this approves it |
| `-Writer name` | Switch writer for the rest of the film, e.g. when Claude's limit is used up |
| `-StoryOnly` | Only finish writing the story |

### Flags for `-Shorts`

| Flag | What it does |
|---|---|
| `-Shorts "file.mp4"` | Makes `<name>_shorts.mp4` (1080x1920) next to it. In the Studio: Voices & tools, Vertical copy (saved in `vertical\`) |
| `-ShortsMode smart` | Default. Framed on the faces of each cut: one person fills the screen, two people far apart are stacked, a group keeps the whole frame |
| `-ShortsMode blur` | Full picture in the middle, blurred copy behind (nothing cut off) |
| `-ShortsMode crop` | Fills the phone screen, cuts off the sides |

### Flags for `-Dub` and `-DubVideo`

Needs a voice engine: `.\setup\08-voice.ps1`. Full guide: [VOICES.md](VOICES.md).

| Flag | What it does | Example |
|---|---|---|
| `-Extras <folder>` | A finished film. Makes `<video>_post.mp4` next to the fast cut, the vertical copy and every language, with the extras below. On a film still rendering they are saved and added when it finishes. `-ClearExtras` drops the old ones | `-Extras choti-fauj -Subtitles` |
| `-Intro` / `-Outro` (+ `-IntroSeconds` / `-OutroSeconds`) | A picture or short clip before / after the video, 1-15 s (default 3 / 4). Fitted to the video's shape with blurred sides. Also works with a new film and `-Resume` | `-Outro .\banner.png -OutroSeconds 5` |
| `-Subtitles` | The spoken lines on screen, in the script's own words (Whisper only times them). On the fast cut and the vertical copy; dubs use their own translated lines | `-Subtitles` |
| `-Caption` (+ `-CaptionPos top/bottom`) | One line of text on screen the whole time: a credit, a handle, a phone number | `-Caption "@mychannel" -CaptionPos bottom` |
| `-Logo` (+ `-LogoPos`) | Watermark: a small picture in a corner the whole time (on a Short, clear of the app's buttons) | `-Logo .\logo.png -LogoPos top-left` |
| `-Watermark` (+ `-LogoOpacity 20-100`) | Small brand text in the watermark corner, under or over the logo; the opacity makes both see-through | `-Watermark "@ChotiFauj" -LogoOpacity 70` |
| `-ChannelIcon` (+ `-ChannelName`, `-EndCard center/corner`, `-EndCardSeconds`, `-SubscribeText`) | End card: over the last seconds (default 4) your channel picture fades and glides in, round with a white ring, with the name and a red Subscribe button that pops. `center` dims the picture behind it; `corner` keeps it small. `-SubscribeText ""` drops the button | `-ChannelIcon .\icon.png -ChannelName "Choti Fauj"` |
| `-SubtitleStyle classic/pop` | `pop`: each word lights up yellow as it is said | `-Subtitles -SubtitleStyle pop` |
| `-Polish` / `-CleanVoice` | A touch more contrast, colour and sharpness / rumble and hiss taken out, speech evened | `-Polish -CleanVoice` |
| `-BrandKit "<name>"` (+ any flags above, `-DefaultBrandKit`, `-ClearBrandKit`, `-RenameBrandKit`) | Create or change a named brand kit: yours, or one per client. Nothing is added to a video unless the kit is the default or the video picks it. Order: kit < series extras < the film's own flags | `-BrandKit "Dr Rabia clinic" -Logo .\rabia.png -Watermark "@drrabia"` |
| `-UseBrandKit "<name>"` / `-NoBrandKit` | Kit for this new film (`none` = no kit). With `-Extras <folder>` it adds that kit to an older film; `-AddBrandKit` adds the default kit | `-UseBrandKit "Dr Rabia clinic"` |
| `-ListBrandKits` / `-RemoveBrandKit "<name>"` | List the kits (* = default) / take one off the list: it moves to `brand\.removed`, nothing is deleted | `-ListBrandKits` |
| `-SidePicture` (+ `-SidePos`, `-SideSize small/medium/large`) | A picture shown small with a white frame in a corner the whole video (the thumbnail look). Subtitles move clear of it | `-SidePicture .\doctor.jpg -SidePos top-right` |
| `-Hook` / `-EndText` | Big words over the first 3 seconds / words over the last 3 seconds of the film | `-Hook "Aap bhi thake ho?" -EndText "Follow for part 2"` |
| `-ProgressBar` | A thin line along the bottom that fills as the video plays | `-ProgressBar` |
| `-Music` (+ `-MusicLevel low/medium/high`) | A track under the film, quieter whenever someone speaks, faded in and out | `-Music .\piano.mp3` |
| `-NoLoudness` | Keep the sound level as it is (copies are set to YouTube's -14 LUFS by default) | `-NoLoudness` |
| `-Cover frame/picture/none` (+ `-CoverPicture`, `-CoverText`) | Cover pictures to upload as the thumbnail: `<Title>_cover.jpg` (1280x720) and `<Title>_cover_vertical.jpg` (1080x1920) in `final\` | `-Cover frame -CoverText "Zehni Thakan"` |
| `-PostingText` | The writer makes `<Title>_posting.txt`: title, description, hashtags. Made once; delete the file for a new one | `-PostingText` |
| `-Dub <folder>` | A finished film. Writes `<Title>_<Language>.mp4`, `.srt` and `<Title>_all-languages.mp4` (every language as its own audio track) into its run folder | `-Dub ghar-news-20261203` |
| `-DubVideo file` | Your own video. Output goes to `dubbed\` | `-DubVideo .\talk.mp4` |
| `-To language` | `"Roman Urdu"`, `Urdu`, `Hindi`, `Punjabi`, `English`, `Arabic` | `-To Hindi` |
| `-Voice` | Film: `character=voice` pairs, `*` = everyone else; unnamed people keep their own cloned voice. Own video: one saved voice name, or `original` | `-Voice zoya=me "*=original"` |

Save a voice from any recording: `cd pipeline; python -m kino voice-add me ..\my-voice.m4a` (or the Studio's Voices tab).

### Exit codes (for scripts)

`0` done · `1` error (bad flag, engine off) · `2` stopped (someone pressed Stop, or engine error after all retries) · `3` waiting for you in the web app

---

## 2. Presets (`-Preset`)

A preset is a saved content type. It sets the director's notes (how the story is written and filmed), genre, tone and default length. Your own presets live in `config\settings.toml` under `[presets.<name>]`; copy one block to make a new one.

| Preset | Default length | What you get |
|---|---|---|
| `kids` | 30 s | 2-3 siblings aged 5-9: whispering, plotting, giggling; a plan that goes wrong; a sweet or funny ending; close-up reactions |
| `desi` | 30 s | Pakistani family at home: Ammi, Abbu, sister, brother. Nok-jhok over the remote, last paratha or charger; slipper threat; sitcom cuts; English with desi words |
| `ad` | 20 s | Product commercial: everyday problem, people react, product hero shot, it works, packshot with space for a slogan |
| `mystery` | 30 s | A strange detail in the first shot, growing fear or wonder, atmosphere and sound, a twist ending |
| `talk` | 45 s | Conversation: one spoken line in every shot, back-and-forth, close-ups so mouths are visible; the mood comes from your idea |
| `explain` | 60 s | Awareness explainer: doctors, teachers or a brand talk to the viewer; calm solo close-ups, faces large, real people, no on-screen text |
| *(none)* | `[film] duration_s` | Uses `[film] style`: 2-3 characters talking and reacting, film-style cuts |

Every film, with or without a preset, also gets `[film] always` (one action per shot, one short line per shot, real-time speed, continuity, live-action look) and `[film] look` (photorealistic, 35 mm, skin texture, film grain, not CGI).

---

## 3. Writers (`-Writer`)

| Writer | Costs | Needs |
|---|---|---|
| `claude` | your Claude plan | `claude auth login` once |
| `codex` | your ChatGPT plan | `codex login` once |
| `gemini` | free, daily cap | a free key: `.\setup\05-gemini.ps1` |
| `ollama` | free, unlimited, offline | Ollama installed (it is). Runs on the CPU, slower and plainer |
| `manual` | free | you paste the prompt into claude.ai / chatgpt.com and save the reply |
| `builtin` | depends | whatever the engine's web app has under AI writer |

If the writer fails mid-film, the run moves on by itself: Claude, then ChatGPT, then Gemini, then Ollama, then back to Claude (`[auto] fallback_writers`).

---

## 4. Setup scripts (`setup\`)

| Script | What it does | When |
|---|---|---|
| `.\setup.ps1` | Everything below in order, skipping what's done. Flags: `-WithH3`, `-WithCodex`, `-AcceptLicenses`, `-SkipPagefile`, `-EngineRoot` | Once, or to repair |
| `.\setup\00-check.ps1` | Checks GPU, driver, RAM, page file, free RAM now, disk, engine, writers. Changes nothing | Any time |
| `.\setup\01-pagefile.ps1` | 64 GB page file on C: + memory compression. **Admin**, then reboot. Flags: `-Drive`, `-SizeGB` | Once |
| `.\setup\02-engine.ps1` | Installs the engine and its model weights. Flag: `-WeightsOnly` | Once |
| `.\setup\03-writers.ps1` | Checks Claude answers. Flag: `-InstallCodex` adds ChatGPT | Once |
| `.\setup\04-h3.ps1` | Downloads MiniMax H3 (~34 GB) for best faces/voices on close-ups; asks about its licence. Resumes broken downloads | Once (re-run to resume) |
| `.\setup\05-gemini.ps1` | Saves and tests your free Gemini key | Once |
| `.\setup\06-ltx-720p.ps1` | Adds the 720p LTX model to the engine (then restart the engine) | Once |
| `.\setup\07-desktop-icon.ps1` | Puts the Cinematic Studio icon on the desktop | Once |
| `.\setup\09-models-home.ps1` | Moves the big model folders (1 GB+, never Python packages) into `E:\Models` and leaves links at the old places, so nothing breaks. Shows the plan first; `-Apply` moves, `-Undo` puts back, `-Only ollama` one at a time. Close the engine, Ollama and VoiceStudio first | Once (run again to finish skipped ones) |
| `.\setup\10-engine-castline.ps1` | Turns off the engine's "Cast:" sentence in every shot prompt, the cause of one person showing up twice. Shows the change first; `-Apply` changes it, `-Undo` puts the original back. Restart the engine after | Once |
| `.\setup\08-voice.ps1 -Engine zonos` | Voice engine for dubbing (WSL2). `-Start` runs it before dubbing. `-Engine chatterbox` is the Windows-only option without Urdu | Once, then `-Start` each time |

---

## 5. Engine and troubleshooting commands

| Need | Command |
|---|---|
| Start the engine (keep the window open) | `E:\Kinoloom\start.bat` |
| Engine web app | open `http://127.0.0.1:8080` |
| Stop one film in the engine | `Invoke-RestMethod http://127.0.0.1:8080/api/projects/<project-id>/stop -Method Post` |
| Run the bridge for a writer by hand | `cd pipeline; python -m kino bridge --writer claude` |
| Is the GPU busy? | `nvidia-smi` |
| Free RAM right now | `.\setup\00-check.ps1` (line "RAM free now") |
| Run the tests | `cd pipeline; python -m unittest discover -s tests -t .` |

The `<project-id>` is the `pid` in `projects\<folder>\state.json`.

---

## 6. Ready-made examples

```powershell
# desi comedy from a one-line idea, 30 s
.\run.ps1 -Preset desi -Idea "Ammi asks who ate the last paratha; the brother and sister blame each other while Abbu hides crumbs in his moustache."

# 90 s film from your own script
.\run.ps1 -Preset desi -Duration 90 -IdeaFile .\stories\eid-goat-chase.txt

# product ad from photos
.\run.ps1 -ProductImage .\products\fizzo-cola -ProductName "Fizzo Cola" -Idea "Karachi heat, a tired rider, one cold sip."

# talk-heavy film with exact dialogue
.\run.ps1 -Preset talk -IdeaFile .\stories\example-remote-war.txt

# write tonight, render later
.\run.ps1 -Preset kids -Idea "Two sisters bake a secret cake and flour the whole kitchen" -StoryOnly
.\run.ps1 -Resume <folder-from-Status>

# Claude ran out mid-film: carry on with ChatGPT
.\run.ps1 -Resume <folder> -Writer codex

# finished film, now in Hindi too (same picture)
.\run.ps1 -Dub <folder-name> -To Hindi

# vertical copy of any finished film
.\run.ps1 -Shorts "E:\Kinoloom\output\films\My_Film_master.mp4"
```
