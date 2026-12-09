---
name: cinematic-studio
description: How this repo turns an idea or script into a finished short (Kinoloom engine, kino driver, Studio page), and the rules for writing scripts, picking real people from photos, brand kits and extras. Use when writing a script or idea for a film, starting or resuming a run, adding extras or a brand kit, or changing the prompts the pipeline sends to writers.
---

# Cinematic Studio

The driver is `pipeline\kino` (stdlib Python 3.11). It talks to the Kinoloom engine on `http://127.0.0.1:8080`, which renders with LTX-2.5 (standard shots) and MiniMax H3 (close-ups). The Studio page (`python -m kino ui`, port 8770) builds the same command lines as `run.ps1`. Decisions and their reasons are logged in `CLAUDE.md`; read it before changing behaviour.

## Flow of one film

story -> cast -> rendering -> assemble -> fast cut -> vertical copy -> extras

- **story**: films up to 60 shots get the whole story in one writer request (architect prompt + idea + STORY RULES from `cli.story_rules`). Longer ones go scene by scene through the engine.
- **review** (before anything renders): `kino.review` has a second model (Claude by default) read the whole story, and later every shot prompt, against the script and the cast sheet. Only must-fix findings that quote their proof count; the writer rewrites those shots and may reject a wrong finding; the changed shots are checked once more. Every check knows whether a cast member is a person, an animal or the product (`promptcraft.subject_kinds`), so product ads and shots without faces are judged by their own rules.
- **cast**: `kino.casting` makes a portrait per invented person and a picture per place. People and products that came with photos keep their photos.
- **extras** never touch the film. They go on a `_post.mp4` copy.

## Writing a script that renders well

- Every clip is about 5 s. Give each shot one action, at most 3 people, and one line of 10 words or fewer.
- Keep dialogue in the language it is written in. With 2+ quoted speaker lines the writer must use them word for word, so write them exactly as they should be spoken.
- Name people by name, with age and look, in a `Characters:` list. The video model only sees what the shot prompt says.
- Put no text, logos, signs or "subscribe" moments inside shots. The model draws text badly, and extras add it later.
- When extras are on (watermark, subtitles, end card), keep faces centred, make the first shot strong enough to carry hook words, and end on a calm held shot with no new line in its last seconds. `extras.framing_note` tells the engine writers the same thing.
- Leave out "4K" and "9:16". Renders are 720p drafts and the vertical copy is cut from them.

`docs\SCRIPT-WRITER-PROMPT.md` is the prompt to paste into a chat writer. Keep it in step with `[film] always` in `config\settings.toml`.

## Real people from photos (up to 3)

Use this when the user wants themselves or named people (say Ayesha and Mehwish) to act and talk, rather than invented faces.

- CLI: `--cast-person Ayesha f1.jpg f2.jpg --cast-person Mehwish n1.jpg`, plus an optional `--cast-look "Mehwish=woman of 26, thin glasses"`. In run.ps1 that is `-Person "Ayesha=.\uploads\ayesha"` and `-PersonLook`. In the Studio, use the person boxes in Quick video and in step 2 of Make a film.
- The names must match the script's names. Each person joins the cast before the story is written. The STORY RULE gives the writer their exact ids, and `cli.photo_ids` maps any id the writer makes up back to the photo person.
- Ask for solo photos with the face clear: 1-6 per person.
- At the cast stage `kino.avatar` redraws each photo person as clean close/medium/full plates (same face, the film's outfit, a pose from the script, no text), keeps only plates that score 0.45+ against the photos, and tags them `plate:*` so the engine picks the one that fits each shot. Turn off with `--no-plates`.
- Never ask for names or logos on clothes: the video model copies text badly ("FIZZ3").
- The vertical copy defaults to `smart`: framed on the faces cut by cut.
- A photo that should only sit in a corner (an expert or a logo) is a Side picture or Logo extra. It is not a cast member.

## Brand kits and extras

- Kits live in `brand\<slug>\kit.json`, one per brand: the user's own and one for each client. They are optional. Only a kit marked as the default is used without being asked. `--brand-kit NAME` or `--brand-kit none` decides it per film. A series can carry its own kit.
- Order of settings: kit, then the series' extras, then the film's own flags.
- A script can carry an `Extras:` block (`Subtitles: on`, `Watermark: @handle`, `Channel name: ...`, `Subtitle style: pop`, `Polish: on`). It is read and taken out before the writer sees the script. A `Screen text: A | B` line inside a scene shows those words at the top while that scene plays (fast cut and its Short only); repeated `Caption:` lines make a 2-3 line strip (contact details, `Caption position: bottom`).
- A plan written elsewhere (scene timings, AI video prompts, voice-over, Urdu script, contact details) is rewritten into a script, not summarised: lines of 10 words or fewer in the chosen language, voice-over turned into cuts to the speaker on camera, screens and text in shots replaced by actions, labels as `Screen text:`, contacts as Caption lines. `stories\behind-the-silence-mdd.txt` is a worked example; `docs\SCRIPT-WRITER-PROMPT.md` has the full rules.

## Running

```powershell
.\run.ps1 -IdeaFile .\stories\my-script.txt -Language "Roman Urdu" -Person "Ayesha=.\uploads\ayesha" -Person "Mehwish=.\uploads\mehwish"
```

- `-Resume <folder>` carries on from where a film stopped.
- Tests: `cd pipeline; python -m unittest discover -s tests -t .`

Rules that hold here:

- Never commit weights, renders, uploads, brand kits or keys.
- Ask before installing or downloading anything.
- The user runs long downloads themselves.
