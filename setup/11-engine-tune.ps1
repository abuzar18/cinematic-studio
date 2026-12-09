<#
.SYNOPSIS
  Engine fixes: idle engines give their RAM back, continuous takes honour the
  720p model, and opening frames must look like the cast.
.DESCRIPTION
  1. Memory (tool\settings.yaml). The engine's GPU broker unloads an idle
     engine (pictures on 8188, Qwen on 8190, LTX on 8189) when another one
     needs the card, but with gpu_broker.evict_keep_conditioning = true it asks
     ComfyUI to keep its RAM caches. On 3 Dec 2026 the picture engine still
     held 20 GB of RAM an hour after casting ended, Windows paged 16 GB to disk
     and the LTX finish pass went from 3 min 43 s to 22 min 44 s for the same
     work. One /free call with free_memory brought it to 4 GB. This sets the
     switch to false, so every unload also frees RAM. The engine reads
     settings.yaml once at start, so this too waits for a restart; until then
     the Studio's memory keeper (kino.memory) frees idle engines itself.

  2. 720p takes (tool\chain_studio.py). ltx_draft_size() always drafted
     continuous takes at 960x544 and finished them at 1920x1088, whatever model
     was picked, so ltx25_s6_cq_720 only applied to single clips. Now a request
     of 1280 px or smaller drafts at 640x352 and finishes at 1280x704 (the
     720p model's own size); bigger requests keep the old 1080p recipe. Needs
     an engine restart (close start.bat, start it again).

  3. Faces (tool\settings.yaml, added 4 Dec 2026). Every shot starts from an
     opening frame Qwen draws from the cast's pictures. The engine tried 2
     candidates and kept a frame whose likeness was only 0.25 or more; the
     Anorexia reel kept frames at 0.18 and 0.33 and those shots lost the
     faces (and the take that followed started from that frame). Now 3
     candidates and a bar of 0.40 (two more are tried under it). Costs about
     a minute more per take. Needs an engine restart.

  Without -Apply it only shows what it would change. -Undo puts back only
  these changes (it leaves setup\10-engine-castline.ps1's change alone).
.EXAMPLE
  .\setup\11-engine-tune.ps1            # dry run
  .\setup\11-engine-tune.ps1 -Apply
  .\setup\11-engine-tune.ps1 -Undo
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$Undo,
    [string]$EngineRoot = 'E:\Kinoloom'
)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)

$draftOld = @'
    w, h = ce.LtxChainSpec.width, ce.LtxChainSpec.height
    return (h, w) if width and height and int(height) > int(width) else (w, h)
'@
$draftNew = @'
    w, h = ce.LtxChainSpec.width, ce.LtxChainSpec.height
    if width and height and max(int(width), int(height)) <= 1280:
        w, h = 640, 352  # 720p take (finish 1280x704); set by cinematic-videos setup\11-engine-tune.ps1
    return (h, w) if width and height and int(height) > int(width) else (w, h)
'@

$changes = @(
    @{ Name = 'idle engines free their RAM'; File = 'tool\settings.yaml'
       Old = '  evict_keep_conditioning: true'; New = '  evict_keep_conditioning: false'
       Live = $false },
    @{ Name = 'continuous takes at 720p with the 720p model'; File = 'tool\chain_studio.py'
       Old = $draftOld; New = $draftNew; Live = $false },
    @{ Name = 'three opening-frame candidates'; File = 'tool\settings.yaml'
       Old = '  key_image_candidates: 2'; New = '  key_image_candidates: 3'; Live = $false },
    @{ Name = 'opening frames must reach likeness 0.40'; File = 'tool\settings.yaml'
       Old = '  key_image_min_likeness: 0.25'; New = '  key_image_min_likeness: 0.4'; Live = $false }
)

$restart = $false
foreach ($c in $changes) {
    $path = Join-Path $EngineRoot $c.File
    if (-not (Test-Path $path)) { throw "not found: $path (is the engine at $EngineRoot?)" }
    $raw = [IO.File]::ReadAllText($path)
    $crlf = $raw.Contains("`r`n")
    $text = $raw.Replace("`r`n", "`n")
    $old = $c.Old.Replace("`r`n", "`n"); $new = $c.New.Replace("`r`n", "`n")
    if ($Undo) { $old, $new = $new, $old }
    if ($text.Contains($new) -and -not $text.Contains($old)) {
        Write-Host "  ok    $($c.Name): already done" -ForegroundColor Green
        continue
    }
    $n = ([regex]::Matches($text, [regex]::Escape($old))).Count
    if ($n -ne 1) {
        Write-Host "  skip  $($c.Name): the expected text is not in $($c.File) (the engine changed?)" -ForegroundColor Yellow
        continue
    }
    if (-not ($Apply -or $Undo)) {
        Write-Host "  would $($c.Name) ($($c.File))"
        continue
    }
    $backup = "$path.bak-kino11"
    if (-not $Undo -and -not (Test-Path $backup)) { Copy-Item $path $backup }
    $out = $text.Replace($old, $new)
    if ($crlf) { $out = $out.Replace("`n", "`r`n") }
    [IO.File]::WriteAllText($path, $out, $utf8)
    Write-Host "  done  $($c.Name)" -ForegroundColor Green
    if (-not $c.Live) { $restart = $true }
}
if (-not ($Apply -or $Undo)) {
    Write-Host 'Dry run only. Run again with -Apply to make the changes.' -ForegroundColor Yellow
} elseif ($restart) {
    Write-Host 'Restart the engine (close start.bat, start it again) when no film is rendering.'
}
