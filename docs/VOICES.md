# Voices and dubbing

Change the spoken language of a film that is already finished, without rendering it again. Or take a video you recorded yourself and make it speak another language in your own voice.

The picture is never touched. Only the sound changes: each spoken line is translated, said again in the new language by a voice engine, fitted into the time the old line had, and laid over the film's background sound with the old voices taken out (VoiceStudio splits voice from background with its built-in Demucs; nothing to install). Music and sound effects stay. If the separation fails, the old speech is turned right down instead.

**Want the lips to match?** Dubbing can't do that: the mouths in the picture still say the old words. For real lip sync, make the film in that language in the first place (Spoken language in step 3 of Make a film, or `-Language Urdu`). The video model then speaks the lines itself, so mouth and voice come from the same render. Use dubbing for extra languages of a film you already have.

## What you get

For a film called `Ghar News` dubbed into Hindi, the film folder's `final\` gets:

| File | What it is |
|---|---|
| `Ghar News_Hindi.mp4` | The film with Hindi speech |
| `Ghar News_Hindi.srt` | Hindi subtitles |
| `Ghar News_all-languages.mp4` | One file with every audio track: the original plus each dub. VLC, MPC and most TVs let you pick the track. YouTube takes it as a multi-language upload |
| `Ghar News_Hindi_shorts.mp4` | Vertical copy, if the film has Shorts on |

Dub the same film again into another language and it is added to the all-languages file. The original film is never overwritten.

**Running it again is cheap.** A dub that stopped half way (VoiceStudio closed, writer limit hit) carries on where it was: the listening is kept in `work\dub\lines.json`, the translation in `work\dub\<Language>\translation.json`, and every spoken line that has the same words, voice and length is used again. To fix one line, edit its `say`/`show` in `translation.json` and run the dub again: only that line is spoken anew. Adding `--fresh` (see COMMANDS.md) translates and speaks everything again. The separated `background.wav` and `vocals.wav` are kept in `raw\audio\` and shared by every language.

## Doing it in the Studio

1. **My films**, next to a finished film: press **🗣 Language**.
2. Pick the language. Every speaker in the film is listed; for each one choose a voice: **their own** (cloned from what they said in the film) or one of your saved voices.
3. Press **Make it**. The **Tasks** list at the top of the right-hand panel shows each step (listening to each clip, translating, speaking line 5 of 14, mixing) with a progress bar, time left, the last log lines and a Stop button. The film shows a ▶ button per language when it is done, plus **All languages**.

The engine (`start.bat`) must be running, because the line text comes from its shot list.

### Your own voice

Open the **🎙 Voices & tools** tab.

- **Add a voice:** give it a name, then either pick a file (wav, mp3, m4a, even a video) or press **⏺ Record** and talk for 15-30 seconds. Save. It is cleaned up (mono, levelled, silence trimmed, 60 s max) and stored in `voices\<name>\sample.wav`.
- **Dub my own video:** pick the video, the language and the voice (your saved voice, or *original* to clone it from the video itself). The output goes to `dubbed\`: `<name>_<language>.mp4` (new speech only) and `<name>_with-<language>.mp4` (both audio tracks).

There is no training step. These engines clone a voice from a short sample on the fly ("zero-shot"), so the sample is the whole model. A clean sample matters more than a long one: quiet room, one person, normal talking speed, no music.

## Commands

`<folder>` is the film's folder name from `.\run.ps1 -Status`.

```powershell
.\run.ps1 -Dub <folder> -To Hindi
```

```powershell
.\run.ps1 -Dub <folder> -To English -Voice zoya=me "*=original"
```

```powershell
.\run.ps1 -DubVideo .\my-talk.mp4 -To Urdu -Voice me
```

```powershell
cd pipeline; python -m kino voice-add me ..\my-voice.m4a
```

`-Voice` for a film takes `character=voice` pairs; `*` means everyone else. Anyone not named keeps their own (cloned) voice. Languages: `"Roman Urdu"` (spoken as Urdu), `Urdu`, `Hindi`, `Punjabi`, `English`, `Arabic`.

## Installing a voice engine

**Default: VoiceStudio** (installed 3 Dec 2026). The free VoiceStudio desktop app for Windows runs OmniVoice (600+ languages, Urdu included) and VoxCPM2. If the app is closed, a dub opens it by itself and waits for it (it is not opened at start-up any more, because it holds about 8 GB of RAM even when idle); leave it open until the dub ends. When the dub opened it, it closes it again once the lines are spoken (unless another language change is still using it); an app you opened yourself is left open. Its port changes when it restarts (4900 and 3900 both seen on 3 Dec), so it is looked up every time: first the address the app writes to `%APPDATA%\VoiceStudio\backend.json`, then every port the app's own processes listen on. A dub started while the app is still loading waits up to 3 minutes for it (`voicestudio_wait_s`), and if the app restarts in the middle of a dub, the dub finds it on its new port and carries on. Your voices are sent to it as voice profiles named `kino-...`, so you'll see them in the app too. To try VoxCPM2, download it in the app's Model Manager and set `[voice] voicestudio_model = "voxcpm2"`. The translation is still done by Claude: VoiceStudio's own dub translator changed what was said in a Hindi test.

If its Urdu doesn't sound right, the two fallbacks:

| | ZONOS3-Mini | Chatterbox Multilingual V3 |
|---|---|---|
| Maker, licence | Zyphra, Apache 2.0, Nov 2026 | Resemble AI, MIT, archived Aug 2026 |
| Languages | 43, including **Urdu**, Punjabi, Hindi | 23. Hindi yes, **no Urdu** (Urdu is read out through the Hindi voice, from Devanagari text) |
| Runs | inside WSL2 (Ubuntu); no Windows build exists | on Windows, in its own venv |
| Download | ~4 GB CUDA toolkit + ~9 GB model | ~3 GB PyTorch + ~2 GB model |
| Install | `.\setup\08-voice.ps1 -Engine zonos` | `.\setup\08-voice.ps1 -Engine chatterbox`, then set `[voice] engine = "chatterbox"` |
| Before dubbing | `.\setup\08-voice.ps1 -Engine zonos -Start`, leave the window open | nothing |

If WSL isn't set up, the zonos script tells you the one admin command to run first (`wsl --install -d Ubuntu`). Both engines share the 8 GB GPU with the video engine: dub when no film is rendering.

Settings are under `[voice]` in `config\settings.toml`; see [CONFIG-GUIDE.md](CONFIG-GUIDE.md).

## Limits, honestly

- **Lips don't move with the new words.** The mouths still say the old line. Fine for voice-over, ads with a narrator, and wide shots; noticeable on close-ups. Lip-sync is the next step (below).
- Every new line is asked from VoiceStudio at the length of the line it replaces plus 0.3 s (its `duration` option), so it starts and ends where the old one did. Anything still too long is sped up by at most 1.3x, then cut with a short fade.
- The old voice is taken out with VoiceStudio's Demucs (Ghar News test: speech left in the background at -58 dB against -14 dB before). Only when that fails does it fall back to turning the old voice down to about -34 dB (`duck = 0.02`); set `duck = 0` to mute it then.
- The voice samples cloned from the film itself now come from the separated voice track, so music and room noise don't end up in the clone.
- The `torchcodec` warnings in VoiceStudio's log are harmless: it writes the audio with soundfile instead. Don't install packages into the app's own runtime; an app update replaces it anyway.
- Accept the OmniVoice licence once in the VoiceStudio app (it asks on first use). Until then it refuses to speak.
- Urdu speech quality from ZONOS3 has not been heard on this PC yet.
- Lines come from the engine's shot list and timings from Whisper, so a film the engine lost track of (the old scene-2 bug) may have gaps.

## How this compares with the big platforms (Dec 2026)

| Platform feature | What it does | Here |
|---|---|---|
| Higgsfield Audio: Translate (18 languages, lip-sync) | Re-voice a video in another language | Dubbing above, 6 languages incl. Urdu. No lip-sync yet |
| Higgsfield Change Voice / ElevenLabs voice clone | Your voice from a sample | Voices tab, zero-shot from 15-60 s, local, free |
| HeyGen video translation (175+ languages) | Translate + clone + lip-sync a talking video | Dub my own video. Lip-sync pending |
| Higgsfield Lipsync Studio | Make a face say new audio | Not yet. Plan: MuseTalk (MIT, fast, works on 8 GB) |
| Higgsfield Soul ID | Same face across every shot | Auto-casting + Video from my photos (`-PersonImage`) |
| Higgsfield Reframe | Landscape to vertical | Shorts copy (crop or blur) on every film |
| ChatGPT / Gemini image editing | Make or edit a picture from text and a photo | Make a picture tab (Z-Image, Qwen-Image with a reference photo) |

### Next: lip-sync

First choice: make the film in the target language (above), which gives real lip sync for free. For a film that already exists, MuseTalk (MIT) re-draws the mouth area to match new audio, runs on an 8 GB card, and is fast enough for Shorts. It would run as an optional last step after dubbing. LatentSync 1.6 looks better but wants 18 GB of VRAM; Wav2Lip is non-commercial. Not installed: it needs your OK first.
