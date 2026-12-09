<#
.SYNOPSIS
  Stops the engine from writing a "Cast:" sentence about everyone in a take into
  every shot's prompt. That sentence is the main cause of one person showing up
  twice in a frame.
.DESCRIPTION
  Kinoloom's seamless takes (tool\chain_studio.py) add "Cast, the same age and
  look in every shot: <everyone in the take>" to every link prompt. Our shot
  prompts already describe each person who is in the shot, so that person ends
  up described twice, and people who are not in the shot are described too.
  On 3 Dec 2026 every duplicate person in Ghar News (s01_009, s02_002, s02_003,
  s02_009) and Mano Billi (s01_003) was in a shot written that way.

  This flips one switch, LTX_CAST_LINE = True -> False, in chain_studio.py.
  A backup is kept as chain_studio.py.bak-kino. Faces still come from the cast
  pictures (reference slots), which this does not touch.

  Without -Apply it only shows what it would change. Restart the engine
  (close start.bat, start it again) afterwards.
.EXAMPLE
  .\setup\10-engine-castline.ps1            # dry run
  .\setup\10-engine-castline.ps1 -Apply     # turn the cast line off
  .\setup\10-engine-castline.ps1 -Undo      # put the original file back
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$Undo,
    [string]$EngineRoot = 'E:\Kinoloom'
)
$ErrorActionPreference = 'Stop'
$file = Join-Path $EngineRoot 'tool\chain_studio.py'
$backup = "$file.bak-kino"
if (-not (Test-Path $file)) { throw "not found: $file (is the engine at $EngineRoot?)" }

if ($Undo) {
    if (-not (Test-Path $backup)) { throw "no backup at $backup; nothing to undo" }
    Copy-Item $backup $file -Force
    Write-Host "Restored $file from the backup. Restart the engine." -ForegroundColor Green
    return
}

$text = [IO.File]::ReadAllText($file)
$on = '(?m)^LTX_CAST_LINE = True\b'
if ($text -match '(?m)^LTX_CAST_LINE = False\b') {
    Write-Host 'The cast line is already off. Nothing to do.' -ForegroundColor Green
    return
}
if ($text -notmatch $on) {
    throw 'LTX_CAST_LINE = True not found; the engine changed. Not touching it.'
}
Write-Host "Will change in ${file}:"
Write-Host '  LTX_CAST_LINE = True   ->   LTX_CAST_LINE = False'
if (-not $Apply) {
    Write-Host 'Dry run only. Run again with -Apply to make the change.' -ForegroundColor Yellow
    return
}
Copy-Item $file $backup -Force
$new = [regex]::Replace($text, $on, 'LTX_CAST_LINE = False  # off: set by cinematic-videos setup\10-engine-castline.ps1 (duplicate people)', 1)
# keep the file's own encoding: UTF-8 without a BOM, as Python expects
[IO.File]::WriteAllText($file, $new, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "Done. Backup: $backup" -ForegroundColor Green
Write-Host 'Restart the engine (close start.bat, start it again) so it takes effect.'
