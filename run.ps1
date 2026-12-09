<#
.SYNOPSIS
  Make a film from one idea, or resume / check a run.
.EXAMPLE
  .\run.ps1 -Idea "A lighthouse keeper finds a message in a bottle during a storm"
  .\run.ps1 -Idea "..." -Writer codex -Duration 20
  .\run.ps1 -Idea "..." -Checkpoints        # stop for your OK after story / keyframes / review
  .\run.ps1 -Idea "..." -StoryOnly          # write the story, render later
  .\run.ps1 -Resume 20261128-2130-a-lighthouse-keeper
  .\run.ps1 -Status
  .\run.ps1 -Preset desi -Idea "Ammi finds out who ate the last paratha"   # presets: kids, desi, ad, mystery
  .\run.ps1 -Shorts "E:\Kinoloom\output\films\My_Film_master.mp4"         # vertical 9:16 copy of any video
  .\run.ps1 -ProductImage .\products\cola -ProductName "Fizzo Cola" -Idea "..."   # ad from your product photos
  .\run.ps1 -IdeaFile .\stories\eid-goat-chase.txt -Preset desi -Duration 90
  .\run.ps1 -ShowConfig
  .\run.ps1 -Help
.PARAMETER Idea
  The story idea. Claude writes characters, scenes, shots and dialogue from it.
.PARAMETER IdeaFile
  A text file with the idea or a whole script with dialogue (use for long stories).
.PARAMETER Preset
  A content type from config\settings.toml [presets.*]: kids, desi, ad, mystery, talk, or your own.
.PARAMETER Duration
  Film length in seconds, 5 s per shot. Overrides the preset's length.
.PARAMETER Title
  Film name for folders and files. Default: first line of the idea.
.PARAMETER Genre
  Overrides the genre.
.PARAMETER Tone
  Overrides the tone; the [film] look from settings is added after it.
.PARAMETER Writer
  claude, codex (ChatGPT), gemini, ollama, manual or builtin. With -Resume it switches writer.
.PARAMETER ProductImage
  Product photos (folder or files) for an ad; the product joins the cast. Turns on the ad preset.
.PARAMETER ProductName
  What the product is called in the story.
.PARAMETER Checkpoints
  Stop after story, first frames and review for your OK in the web app.
.PARAMETER StoryOnly
  Write the story and shot list only; render later with -Resume.
.PARAMETER ItemMode
  With -ProductImage: ad (default) makes an ad; object just puts the thing in the story.
.PARAMETER After
  Folder of an earlier film this one continues (part 2): the writer gets its prompts and cast.
.PARAMETER History
  List the prompts you gave (films, pictures, language changes), newest first.
.PARAMETER NoStyle
  Skip the preset/style notes and the [film] always rules for this film.
.PARAMETER Dub
  A finished film's folder name: make it in another language (-To), no re-render.
.PARAMETER DubVideo
  Your own video file: make it in another language (-To), in your voice.
.PARAMETER To
  The new language for -Dub / -DubVideo: "Roman Urdu", Urdu, Hindi, Punjabi, English.
.PARAMETER Voice
  -Dub: character=voice pairs, e.g. zoya=me (others keep their own voice).
  -DubVideo: one voice name, or original.
.PARAMETER Resume
  Continue a film by its folder name (see -Status); finished shots are kept.
.PARAMETER Status
  List every film and its live state.
.PARAMETER ShowConfig
  Show the settings in force and which writers are ready.
.PARAMETER Shorts
  Make a vertical 1080x1920 copy of any video.
.PARAMETER ShortsMode
  blur (whole picture, blurred background) or crop (fills the screen, cuts the sides).
.PARAMETER Person
  Real people who talk to each other, up to 3: "Name=photo or folder" each (several photos: separate with ;).
  Their photos become that person's face in every shot; the name is what the script calls them.
  Example: -Person "Ayesha=.\photos\ayesha","Mehwish=.\photos\mehwish" -PersonLook "Mehwish=thin metal glasses"
.PARAMETER PersonLook
  Optional look note for a -Person: "Name=note".
.PARAMETER PersonImage
  Photos (or a folder) of a real person, e.g. your avatar. They join the cast and keep their face.
.PARAMETER PersonName
  What to call that person in the story.
.PARAMETER PersonDesc
  Short look note for that person, e.g. "man in his 30s, navy blazer".
.PARAMETER PlaceImage
  Photos (or a folder) of a place or scenery to set the film in.
.PARAMETER PlaceName
  What to call that place.
.PARAMETER PlaceDesc
  Short note about the place.
.PARAMETER Language
  Dialogue language for this film: "Roman Urdu", "Urdu", "Hindi", "English". Empty = as the script is written.
.PARAMETER StoryWriter
  Who writes the story and dialogue for this film: claude, codex, gemini, ollama.
.PARAMETER VideoModel
  Model for normal shots: ltx25_s6_cq_720 (720p, fast) or ltx25_s6_cq (1080p, slower).
.PARAMETER CloseupModel
  Model for hero close-ups: minimax_h3_singularity32 (best faces, ~20 min a shot) or same (use the normal model).
.PARAMETER Extras
  Film folder to add extras to (banners, subtitles, caption, logo). Makes <video>_post.mp4 copies.
.PARAMETER ClearExtras
  With -Extras: drop the extras set before.
.PARAMETER Intro
  Picture or short clip shown before the film (with -IntroSeconds, 1-15, default 3).
.PARAMETER Outro
  Picture or short clip shown after the film, e.g. an end banner (with -OutroSeconds, 1-15, default 4).
.PARAMETER Subtitles
  Burn the spoken lines (the script's own words) into the fast cut and the vertical copy.
.PARAMETER Caption
  One line of text on screen the whole time, e.g. a credit or a handle (-CaptionPos top or bottom).
.PARAMETER Logo
  Small picture in a corner the whole time (-LogoPos top-right, top-left, bottom-right, bottom-left).
.PARAMETER SidePicture
  A picture shown small with a white frame in a corner the whole video (the thumbnail look). -SidePos, -SideSize small/medium/large.
.PARAMETER Hook
  Big words over the first seconds, e.g. "Wait for the end!". -HookSeconds 1-10 (default 3).
.PARAMETER EndText
  Words over the last seconds of the film, e.g. "Follow for part 2". -EndTextSeconds 1-10 (default 3).
.PARAMETER DropExtras
  With -Extras/-Resume: remove these extras and keep the rest, e.g. -DropExtras music,logo
  (intro outro side logo caption hook cta music cover_pic cover_text brand channel_icon channel_name).
  To switch an on/off extra off, write it with :$false, e.g. -Subtitles:$false -ProgressBar:$false.
.PARAMETER Series
  Make the next episode of a series (its slug from `python -m kino series list`); -Episode picks a number.
  Create and plan series in the Studio's Series tab or with `python -m kino series new|plan`.
.PARAMETER Fresh
  With -Dub/-DubVideo: translate and speak every line again instead of reusing an earlier run.
.PARAMETER Out
  With -Shorts/-DubVideo: the folder for the result (default: next to the video).
.PARAMETER ProgressBar
  A thin bar along the bottom that fills as the video plays.
.PARAMETER Music
  A music track under the film; it gets quieter when people speak. -MusicLevel low/medium/high.
.PARAMETER NoLoudness
  Leave the sound level as it is (by default copies are brought to YouTube's -14 LUFS).
.PARAMETER Cover
  Cover pictures to upload as the thumbnail (16:9 and 9:16): frame (best frame), picture (-CoverPicture) or none. -CoverText puts big words on it.
.PARAMETER PostingText
  The writer makes a title, description and hashtags (<title>_posting.txt in final\).
.PARAMETER Watermark
  Small brand text (e.g. "@MyChannel") in the watermark corner, under or over -Logo. -LogoOpacity 20-100 makes both see-through.
.PARAMETER ChannelIcon
  Your channel picture: at the end it pops in, round, with -ChannelName and a Subscribe button (-SubscribeText "" for none).
  -EndCard center (default, over a dimmed picture) or corner; -EndCardSeconds 2-10 (default 4).
.PARAMETER SubtitleStyle
  classic, or pop: each word lights up as it is said.
.PARAMETER Polish
  A touch more contrast, colour and sharpness on the copies.
.PARAMETER CleanVoice
  Take out rumble and hiss and even out the speech on the copies.
.PARAMETER BrandKit
  Create or change a named brand kit (yours or a client's) with the extras flags, e.g. -BrandKit "Dr Rabia clinic" -Logo .\rabia.png.
  -DefaultBrandKit makes it the one new videos get unless they pick another; -ClearBrandKit empties it first; -RenameBrandKit.
  A kit is only added when it is the default or a film picks it (-UseBrandKit). -ListBrandKits, -RemoveBrandKit (moved aside, not deleted).
.PARAMETER UseBrandKit
  The brand kit for this new film (or, with -Extras, the kit to add to an older film); none = no kit.
.PARAMETER AddBrandKit
  With -Extras: add your default brand kit to a film made before (its own choices stay).
.PARAMETER NoBrandKit
  Make this film without the brand kit.
.PARAMETER NoPlates
  Use the photos of real people (-Person) as they are. By default clean close, medium and full
  pictures are made from them first (same face, the film's outfit, no text).
.PARAMETER Help
  Quick card of commands, flags and your presets.
.PARAMETER UI
  Open Cinematic Studio in the browser: point-and-click, no flags (same as Studio.bat).
.PARAMETER VerboseLog
  More detail in the window and the log.
.NOTES
  The engine must be running: E:\Kinoloom\start.bat
  Exit codes: 0 done, 1 error, 2 render stopped, 3 waiting for your OK in the web app.
  Full guide: docs\COMMANDS.md   Settings: docs\CONFIG-GUIDE.md
#>
[CmdletBinding(DefaultParameterSetName = 'New')]
param(
    [Parameter(ParameterSetName = 'New', Position = 0)][string]$Idea = '',
    [Parameter(ParameterSetName = 'New')][string]$IdeaFile = '',
    [Parameter(ParameterSetName = 'New')][string]$Title = '',
    [Parameter(ParameterSetName = 'New')][int]$Duration = 0,
    [Parameter(ParameterSetName = 'New')][string]$Genre = '',
    [Parameter(ParameterSetName = 'New')][string]$Tone = '',
    [Parameter(ParameterSetName = 'New')][switch]$Checkpoints,
    [Parameter(ParameterSetName = 'New')][switch]$NoStyle,
    [Parameter(ParameterSetName = 'New')][ValidateSet('ad', 'object')][string]$ItemMode = '',
    [Parameter(ParameterSetName = 'New')][string]$Preset = '',
    [Parameter(ParameterSetName = 'New')][string]$After = '',
    [Parameter(ParameterSetName = 'New')][string[]]$ProductImage = @(),
    [Parameter(ParameterSetName = 'New')][string]$ProductName = '',
    [Parameter(ParameterSetName = 'New')][string[]]$PersonImage = @(),
    [Parameter(ParameterSetName = 'New')][string[]]$Person = @(),
    [Parameter(ParameterSetName = 'New')][string[]]$PersonLook = @(),
    [Parameter(ParameterSetName = 'New')][string]$PersonName = '',
    [Parameter(ParameterSetName = 'New')][string]$PersonDesc = '',
    [Parameter(ParameterSetName = 'New')][string[]]$PlaceImage = @(),
    [Parameter(ParameterSetName = 'New')][string]$PlaceName = '',
    [Parameter(ParameterSetName = 'New')][string]$PlaceDesc = '',
    [Parameter(ParameterSetName = 'New')][string]$Language = '',
    [Parameter(ParameterSetName = 'New')][ValidateSet('', 'claude', 'codex', 'gemini', 'ollama')][string]$StoryWriter = '',
    [Parameter(ParameterSetName = 'New')][string]$VideoModel = '',
    [Parameter(ParameterSetName = 'New')][string]$CloseupModel = '',
    [Parameter(ParameterSetName = 'Shorts', Mandatory)][string]$Shorts,
    [Parameter(ParameterSetName = 'Shorts')][Parameter(ParameterSetName = 'New')]
    [ValidateSet('', 'smart', 'blur', 'crop', 'off')][string]$ShortsMode = '',
    [Parameter(ParameterSetName = 'Resume', Mandatory)][string]$Resume,
    [Parameter(ParameterSetName = 'Dub', Mandatory)][string]$Dub,
    [Parameter(ParameterSetName = 'DubVideo', Mandatory)][string]$DubVideo,
    [Parameter(ParameterSetName = 'Dub', Mandatory)][Parameter(ParameterSetName = 'DubVideo', Mandatory)][string]$To,
    [Parameter(ParameterSetName = 'Dub')][Parameter(ParameterSetName = 'DubVideo')][string[]]$Voice = @(),
    [Parameter(ParameterSetName = 'Status', Mandatory)][switch]$Status,
    [Parameter(ParameterSetName = 'History', Mandatory)][switch]$History,
    [Parameter(ParameterSetName = 'ShowConfig', Mandatory)][switch]$ShowConfig,
    [Parameter(ParameterSetName = 'Help', Mandatory)][switch]$Help,
    [Parameter(ParameterSetName = 'UI', Mandatory)][switch]$UI,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')]
    [ValidateSet('claude', 'codex', 'gemini', 'ollama', 'manual', 'builtin')][string]$Writer,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][switch]$StoryOnly,
    [Parameter(ParameterSetName = 'Extras', Mandatory)][string]$Extras,
    [Parameter(ParameterSetName = 'Extras')][switch]$ClearExtras,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$Intro = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [double]$IntroSeconds = 0,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$Outro = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [double]$OutroSeconds = 0,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [switch]$Subtitles,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$Caption = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateSet('', 'top', 'bottom')][string]$CaptionPos = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$Logo = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateSet('', 'top-right', 'top-left', 'bottom-right', 'bottom-left')][string]$LogoPos = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$SidePicture = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateSet('', 'top-right', 'top-left', 'bottom-right', 'bottom-left')][string]$SidePos = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateSet('', 'small', 'medium', 'large')][string]$SideSize = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$Hook = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$EndText = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [switch]$ProgressBar,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$Music = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateSet('', 'low', 'medium', 'high')][string]$MusicLevel = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [switch]$NoLoudness,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateSet('', 'frame', 'picture', 'none')][string]$Cover = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$CoverPicture = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$CoverText = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [switch]$PostingText,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$Watermark = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateRange(0, 100)][int]$LogoOpacity = 0,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$ChannelIcon = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$ChannelName = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateSet('', 'center', 'corner')][string]$EndCard = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [double]$EndCardSeconds = 0,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [string]$SubscribeText = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateSet('', 'classic', 'pop')][string]$SubtitleStyle = '',
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [switch]$Polish,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [switch]$CleanVoice,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateRange(0, 10)][double]$HookSeconds = 0,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateRange(0, 10)][double]$EndTextSeconds = 0,
    [Parameter(ParameterSetName = 'Resume')][Parameter(ParameterSetName = 'Extras')][Parameter(ParameterSetName = 'BrandKit')]
    [ValidateSet('intro', 'outro', 'side', 'logo', 'caption', 'hook', 'cta', 'music', 'cover_pic', 'cover_text', 'brand', 'channel_icon', 'channel_name')]
    [string[]]$DropExtras = @(),
    [Parameter(ParameterSetName = 'New')][string]$Series = '',
    [Parameter(ParameterSetName = 'New')][int]$Episode = 0,
    [Parameter(ParameterSetName = 'Dub')][Parameter(ParameterSetName = 'DubVideo')][switch]$Fresh,
    [Parameter(ParameterSetName = 'Shorts')][Parameter(ParameterSetName = 'DubVideo')][string]$Out = '',
    [Parameter(ParameterSetName = 'BrandKit', Mandatory)][string]$BrandKit,
    [Parameter(ParameterSetName = 'BrandKit')][switch]$ClearBrandKit,
    [Parameter(ParameterSetName = 'BrandKit')][switch]$DefaultBrandKit,
    [Parameter(ParameterSetName = 'BrandKit')][string]$RenameBrandKit = '',
    [Parameter(ParameterSetName = 'BrandList', Mandatory)][switch]$ListBrandKits,
    [Parameter(ParameterSetName = 'BrandRemove', Mandatory)][string]$RemoveBrandKit,
    [Parameter(ParameterSetName = 'New')][Parameter(ParameterSetName = 'Extras')][string]$UseBrandKit = '',
    [Parameter(ParameterSetName = 'Extras')][switch]$AddBrandKit,
    [Parameter(ParameterSetName = 'New')][switch]$NoBrandKit,
    [Parameter(ParameterSetName = 'New')][switch]$NoPlates,
    [switch]$VerboseLog
)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'

$py = @('-m', 'kino')
if ($VerboseLog) { $py += '-v' }
switch ($PSCmdlet.ParameterSetName) {
    'New' {
        if (-not $Idea -and -not $IdeaFile -and -not $Series) { throw 'Give -Idea "..." or -IdeaFile .\stories\my-script.txt' }
        $py += @('new')
        if ($Idea) { $py += $Idea }
        if ($IdeaFile) { $py += @('--idea-file', (Resolve-Path $IdeaFile).Path) }
        if ($Title) { $py += @('--title', $Title) }
        if ($Duration) { $py += @('--duration', "$Duration") }
        if ($Genre) { $py += @('--genre', $Genre) }
        if ($Tone) { $py += @('--tone', $Tone) }
        if ($Checkpoints) { $py += '--checkpoints' }
        if ($NoStyle) { $py += '--no-style' }
        if ($ItemMode) { $py += @('--item-mode', $ItemMode) }
        if ($After) { $py += @('--after', $After) }
        if ($Series) { $py += @('--series', $Series) }
        if ($Episode) { $py += @('--episode', "$Episode") }
        if ($Preset) { $py += @('--preset', $Preset) }
        if ($ProductImage.Count) {
            # a folder means every image in it
            $imgs = foreach ($p in $ProductImage) {
                if (Test-Path $p -PathType Container) {
                    Get-ChildItem $p -File | Where-Object { $_.Extension -match '^\.(png|jpe?g|webp)$' } | ForEach-Object { $_.FullName }
                } else { (Resolve-Path $p).Path }
            }
            if (-not $imgs) { throw "no png/jpg/webp images found in $($ProductImage -join ', ')" }
            $py += @('--product-image') + @($imgs)
        }
        if ($ProductName) { $py += @('--product-name', $ProductName) }
        if ($ShortsMode) { $py += @('--shorts-mode', $ShortsMode) }
        # python takes files or folders for these and checks them itself
        foreach ($p in $Person) {
            # "Name=photo-or-folder[;more photos]": one entry per real person, up to 3
            $name, $files = $p -split '=', 2
            if (-not $files) { throw '-Person: write "Name=path", e.g. -Person "Ayesha=.\photos\ayesha","Mehwish=.\photos\mehwish"' }
            $py += @('--cast-person', $name.Trim()) + @($files -split ';' | Where-Object { $_ } | ForEach-Object { (Resolve-Path $_.Trim()).Path })
        }
        foreach ($l in $PersonLook) { $py += @('--cast-look', $l) }
        if ($PersonImage.Count) { $py += @('--person-image') + @($PersonImage | ForEach-Object { (Resolve-Path $_).Path }) }
        if ($PersonName) { $py += @('--person-name', $PersonName) }
        if ($PersonDesc) { $py += @('--person-desc', $PersonDesc) }
        if ($PlaceImage.Count) { $py += @('--place-image') + @($PlaceImage | ForEach-Object { (Resolve-Path $_).Path }) }
        if ($PlaceName) { $py += @('--place-name', $PlaceName) }
        if ($PlaceDesc) { $py += @('--place-desc', $PlaceDesc) }
        if ($Language) { $py += @('--language', $Language) }
        if ($StoryWriter) { $py += @('--story-writer', $StoryWriter) }
        if ($VideoModel) { $py += @('--video-model', $VideoModel) }
        if ($CloseupModel) { $py += @('--closeup-model', $CloseupModel) }
        if ($NoPlates) { $py += '--no-plates' }
        if ($NoBrandKit) { $py += '--no-brand-kit' } elseif ($UseBrandKit) { $py += @('--brand-kit', $UseBrandKit) }
    }
    'Shorts' { $m = if ($ShortsMode -in 'smart', 'blur', 'crop') { $ShortsMode } else { 'smart' }; $py += @('shorts', (Resolve-Path $Shorts).Path, '--mode', $m); if ($Out) { $py += @('--out', $Out) } }
    'Resume' { $py += @('resume', $Resume) }
    'Dub' { $py += @('dub', $Dub, '--to', $To); if ($Voice.Count) { $py += @('--voice') + $Voice }; if ($Fresh) { $py += '--fresh' } }
    'DubVideo' { $py += @('dub-video', (Resolve-Path $DubVideo).Path, '--to', $To); if ($Voice.Count) { $py += @('--voice', $Voice[0]) }; if ($Fresh) { $py += '--fresh' }; if ($Out) { $py += @('--out', $Out) } }
    'Status' { $py += 'status' }
    'History' { $py += 'history' }
    'ShowConfig' { $py += 'config' }
    'Help' { $py += 'help' }
    'UI' { $py += 'ui' }
    'Extras' { $py += @('extras', $Extras); if ($ClearExtras) { $py += '--clear' }; if ($UseBrandKit) { $py += @('--brand-kit', $UseBrandKit) } elseif ($AddBrandKit) { $py += '--brand-kit' } }
    'BrandKit' {
        $py += @('brand', 'set', $BrandKit)
        if ($ClearBrandKit) { $py += '--clear' }
        if ($DefaultBrandKit) { $py += '--default' }
        if ($RenameBrandKit) { $py += @('--rename', $RenameBrandKit) }
    }
    'BrandList' { $py += @('brand', 'list') }
    'BrandRemove' { $py += @('brand', 'remove', $RemoveBrandKit) }
}
if ($Writer) { $py += @('--writer', $Writer) }
if ($StoryOnly) { $py += '--story-only' }
# extras: banners before/after, subtitles, a caption, a logo (on the _post copies)
if ($Intro) { $py += @('--intro', (Resolve-Path $Intro).Path) }
if ($IntroSeconds) { $py += @('--intro-s', "$IntroSeconds") }
if ($Outro) { $py += @('--outro', (Resolve-Path $Outro).Path) }
if ($OutroSeconds) { $py += @('--outro-s', "$OutroSeconds") }
if ($PSBoundParameters.ContainsKey('Subtitles')) { $py += $(if ($Subtitles) { '--subtitles' } else { '--no-subtitles' }) }
if ($Caption) { $py += @('--caption', $Caption) }
if ($CaptionPos) { $py += @('--caption-pos', $CaptionPos) }
if ($Logo) { $py += @('--logo', (Resolve-Path $Logo).Path) }
if ($LogoPos) { $py += @('--logo-pos', $LogoPos) }
if ($SidePicture) { $py += @('--side', (Resolve-Path $SidePicture).Path) }
if ($SidePos) { $py += @('--side-pos', $SidePos) }
if ($SideSize) { $py += @('--side-size', $SideSize) }
if ($Hook) { $py += @('--hook', $Hook) }
if ($EndText) { $py += @('--cta', $EndText) }
if ($PSBoundParameters.ContainsKey('ProgressBar')) { $py += $(if ($ProgressBar) { '--progress' } else { '--no-progress' }) }
if ($Music) { $py += @('--music', (Resolve-Path $Music).Path) }
if ($MusicLevel) { $py += @('--music-level', $MusicLevel) }
if ($PSBoundParameters.ContainsKey('NoLoudness')) { $py += $(if ($NoLoudness) { '--no-loudness' } else { '--loudness' }) }
if ($Cover) { $py += @('--cover', $Cover) }
if ($CoverPicture) { $py += @('--cover-pic', (Resolve-Path $CoverPicture).Path) }
if ($CoverText) { $py += @('--cover-text', $CoverText) }
if ($HookSeconds) { $py += @('--hook-s', "$HookSeconds") }
if ($EndTextSeconds) { $py += @('--cta-s', "$EndTextSeconds") }
if ($DropExtras.Count) { $py += @('--drop') + $DropExtras }
if ($PSBoundParameters.ContainsKey('PostingText')) { $py += $(if ($PostingText) { '--posting' } else { '--no-posting' }) }
if ($Watermark) { $py += @('--watermark', $Watermark) }
if ($LogoOpacity) { $py += @('--logo-opacity', "$LogoOpacity") }
if ($ChannelIcon) { $py += @('--channel-icon', (Resolve-Path $ChannelIcon).Path) }
if ($ChannelName) { $py += @('--channel-name', $ChannelName) }
if ($EndCard) { $py += @('--endcard', $EndCard) }
if ($EndCardSeconds) { $py += @('--endcard-s', "$EndCardSeconds") }
if ($PSBoundParameters.ContainsKey('SubscribeText')) { $py += @('--subscribe-text', $SubscribeText) }
if ($SubtitleStyle) { $py += @('--subtitle-style', $SubtitleStyle) }
if ($PSBoundParameters.ContainsKey('Polish')) { $py += $(if ($Polish) { '--polish' } else { '--no-polish' }) }
if ($PSBoundParameters.ContainsKey('CleanVoice')) { $py += $(if ($CleanVoice) { '--clean-voice' } else { '--no-clean-voice' }) }

Push-Location (Join-Path $PSScriptRoot 'pipeline')
try { python @py; $code = $LASTEXITCODE } finally { Pop-Location }
exit $code
