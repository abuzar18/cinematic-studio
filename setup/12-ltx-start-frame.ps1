<#
.SYNOPSIS
  LTX-2.5 shots start ON their opening frame instead of only being guided by it.
.DESCRIPTION
  Found on 4 Dec 2026 (Anorexia reel). The engine makes a clean opening frame
  for each LTX shot (Qwen-Image, scored against the cast's pictures), but gives
  it to LTX-2.5 only as the MSR key image (pic1): "it guides the render but is
  not pinned as the exact first frame" (Kinoloom PIPELINE_AND_CONTINUITY.md
  4.4.2). The draft then runs at 640x352, where a face is about 60 px tall, and
  the 720p finish refines it with no reference at all. Measured against the
  doctors' own photos (ArcFace): Mehwish's opening frames scored 0.44-0.47, the
  first frame of the clip made from them 0.15, and she stayed at 0.03-0.20 in
  every LTX clip. H3, which pins its start image as frame 0, kept Ayesha at
  0.50-0.64.

  This pins the opening frame as frame 0 of the take's first link in both LTX
  stages (LTXVImgToVideoInplace, the node the engine already uses to pin the
  carried frames between links), keeps it as pic1 too, and tells the prompt
  writer the clip now starts on that exact image. Later links of a take are
  unchanged (they carry the frames before them). H3 is unchanged.

  Files: tool\chain_graphs.py, tool\chain_engine.py, tool\chain_studio.py,
  tool\prompt_check.py. Backups: <file>.bak-kino12. Needs an engine restart.
  A render made before this is not affected until it renders again.
.EXAMPLE
  .\setup\12-ltx-start-frame.ps1            # dry run
  .\setup\12-ltx-start-frame.ps1 -Apply
  .\setup\12-ltx-start-frame.ps1 -Undo
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$Undo,
    [string]$EngineRoot = 'E:\Kinoloom'
)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$mark = '# cinematic-videos setup\12-ltx-start-frame.ps1'

$draftFieldOld = @'
    carry: LtxCarry | None = None
'@
$draftFieldNew = @"
    carry: LtxCarry | None = None
    start_image: str = ""                     # link 1: pin this image as frame 0 $mark
    start_strength: float = 1.0
"@

$draftOld = @'
    kf = g.add("LTXVAddGeneratedKeyframes", positive=pos, negative=neg,
               vae=ref(vae), latent=ref(latent), interval_frames=int(p.keyframe_interval))
'@
$draftNew = @"
    if not p.carry and p.start_image:
        # the opening frame is frame 0, not only a reference $mark
        start = g.add("LoadImage", image=p.start_image)
        latent = pinned = g.add("LTXVImgToVideoInplace", vae=ref(vae), image=ref(start),
                                latent=ref(latent), strength=float(p.start_strength), bypass=False)
    kf = g.add("LTXVAddGeneratedKeyframes", positive=pos, negative=neg,
               vae=ref(vae), latent=ref(latent), interval_frames=int(p.keyframe_interval))
"@

$finishFieldOld = @'
    carry_tail: str | None = None             # previous link's FINAL tail frames relpath
'@
$finishFieldNew = @"
    carry_tail: str | None = None             # previous link's FINAL tail frames relpath
    start_image: str = ""                     # link 1: pin this image as frame 0 $mark
    start_strength: float = 1.0
"@

$finishOld = @'
    else:
        # the stage-1 video is non-zero everywhere: without a mask the keyframe node
'@
$finishNew = @"
    elif p.start_image:
        # the opening frame is frame 0 at full size too $mark
        start = g.add("LoadImage", image=p.start_image)
        latent = g.add("LTXVImgToVideoInplace", vae=ref(vae), image=ref(start), latent=ref(latent),
                       strength=float(p.start_strength), bypass=False)
    else:
        # the stage-1 video is non-zero everywhere: without a mask the keyframe node
"@

$specOld = @'
    refs: dict[str, str]                           # MSR slot -> ComfyUI input image name
    fps: float = 24.0
'@
$specNew = @"
    refs: dict[str, str]                           # MSR slot -> ComfyUI input image name
    fps: float = 24.0
    start_image: str = ""                          # pinned as frame 0 of link 1 $mark
"@

$engDraftOld = @'
                        seam_adain=s.seam_adain, seam_ramp=s.seam_ramp, seam_mode=s.seam_mode,
                        cq_strength=s.cq_strength)
'@
$engDraftNew = @"
                        seam_adain=s.seam_adain, seam_ramp=s.seam_ramp, seam_mode=s.seam_mode,
                        start_image=s.start_image if i == 0 else "",  $mark
                        cq_strength=s.cq_strength)
"@

$engFinishOld = @'
                         seam_adain=s.seam_adain, seam_ramp=s.seam_ramp, seam_mode=s.seam_mode)
        for k, v in overrides.items():
'@
$engFinishNew = @"
                         seam_adain=s.seam_adain, seam_ramp=s.seam_ramp, seam_mode=s.seam_mode,
                         start_image=s.start_image if i == 0 else "")  $mark
        for k, v in overrides.items():
"@

$studioOld = @'
                               refs={s: up(p) for s, p in slots.items()}, width=dw, height=dh)
'@
$studioNew = @"
                               refs={s: up(p) for s, p in slots.items()}, width=dw, height=dh,
                               start_image=up(start_image) if start_image is not None else "")  $mark
"@

$briefOld = @'
        add(f"- The {what} opens on the key image (pic1). It guides the render but is not pinned as "
            f"the exact first frame, so open segment 1 with its shot size and setting, e.g. \"A medium "
            f"shot begins from the ... established in the opening key image.\"")
'@
$briefNew = @"
        add(f"- The {what} opens on the key image (pic1): it is pinned as the exact first frame, "
            f"so segment 1 starts exactly as that image shows the "
            f"people, their faces, clothes and places; carry on from it without changing anyone's face, "
            f"e.g. \"A medium shot begins from the ... established in the opening key image.\"")
"@

$changes = @(
    @{ Name = 'draft: start image field'; File = 'tool\chain_graphs.py'; Old = $draftFieldOld; New = $draftFieldNew },
    @{ Name = 'draft: pin the opening frame as frame 0'; File = 'tool\chain_graphs.py'; Old = $draftOld; New = $draftNew },
    @{ Name = 'finish: start image field'; File = 'tool\chain_graphs.py'; Old = $finishFieldOld; New = $finishFieldNew },
    @{ Name = 'finish: pin the opening frame as frame 0'; File = 'tool\chain_graphs.py'; Old = $finishOld; New = $finishNew },
    @{ Name = 'take spec: start image'; File = 'tool\chain_engine.py'; Old = $specOld; New = $specNew },
    @{ Name = 'take: pass it to link 1 (draft)'; File = 'tool\chain_engine.py'; Old = $engDraftOld; New = $engDraftNew },
    @{ Name = 'take: pass it to link 1 (finish)'; File = 'tool\chain_engine.py'; Old = $engFinishOld; New = $engFinishNew },
    @{ Name = 'studio: give the take its start image'; File = 'tool\chain_studio.py'; Old = $studioOld; New = $studioNew },
    @{ Name = 'prompt writer: the clip starts on the image'; File = 'tool\prompt_check.py'; Old = $briefOld; New = $briefNew }
)

$todo = @()
$bad = 0
foreach ($c in $changes) {
    $path = Join-Path $EngineRoot $c.File
    if (-not (Test-Path $path)) { throw "not found: $path (is the engine at $EngineRoot?)" }
    $text = [IO.File]::ReadAllText($path).Replace("`r`n", "`n")
    $old = $c.Old.Replace("`r`n", "`n"); $new = $c.New.Replace("`r`n", "`n")
    if ($Undo) { $old, $new = $new, $old }
    if ($text.Contains($new) -and -not $text.Contains($old)) {
        Write-Host "  ok    $($c.Name): already done" -ForegroundColor Green
        continue
    }
    $n = ([regex]::Matches($text, [regex]::Escape($old))).Count
    if ($n -ne 1) {
        Write-Host "  STOP  $($c.Name): the expected text is in $($c.File) $n times, not once (the engine changed?)" -ForegroundColor Red
        $bad++
        continue
    }
    $todo += $c
    if (-not ($Apply -or $Undo)) { Write-Host "  would $($c.Name) ($($c.File))" }
}
# all or nothing: half of these changes would break the engine
if ($bad) { throw "$bad change(s) cannot be made; nothing was changed" }
if (-not ($Apply -or $Undo)) {
    Write-Host 'Dry run only. Run again with -Apply to make the changes.' -ForegroundColor Yellow
    return
}
foreach ($c in $todo) {
    $path = Join-Path $EngineRoot $c.File
    $raw = [IO.File]::ReadAllText($path)
    $crlf = $raw.Contains("`r`n")
    $text = $raw.Replace("`r`n", "`n")
    $old = $c.Old.Replace("`r`n", "`n"); $new = $c.New.Replace("`r`n", "`n")
    if ($Undo) { $old, $new = $new, $old }
    $backup = "$path.bak-kino12"
    if (-not $Undo -and -not (Test-Path $backup)) { Copy-Item $path $backup }
    $out = $text.Replace($old, $new)
    if ($crlf) { $out = $out.Replace("`n", "`r`n") }
    [IO.File]::WriteAllText($path, $out, $utf8)
    Write-Host "  done  $($c.Name)" -ForegroundColor Green
}
Write-Host 'Restart the engine (close start.bat, start it again) when no film is rendering.'
