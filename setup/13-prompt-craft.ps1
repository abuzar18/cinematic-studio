<#
.SYNOPSIS
  The engine's shot-prompt writer is told how to make people move and act, and
  its opening images stop being posed portraits.
.DESCRIPTION
  Found on 4 Dec 2026 (Anorexia reel review). The writer that turns each shot
  into a video prompt was told only "one clear action: how it starts and how it
  ends". The prompts it wrote named feelings ("a look of surprise", "a sense of
  clinical gravity") instead of what the body does, gave no timing, and nobody
  listening reacted. The opening image was described as "their pose at that
  instant", so it came out as a portrait facing the camera, prop in hand, close
  to the identity plate. With setup\12 that image is now the clip's exact first
  frame, so a stiff image means a stiff shot.

  LTX's own prompting guide (docs.ltx.io, prompting guide, read 4 Dec 2026):
  give every sentence a verb that moves something, express emotion through
  physical cues, pace the beats in the prompt itself ("she pauses"), say how
  the subject looks after a camera move.

  This adds those rules to the brief for every video model, and asks for an
  opening image that is the first instant of the action: bodies turned to
  whoever they talk to, eyes on them, hands visible and natural, a dialogue
  between two people framed so they read as talking to each other.

  Files: tool\prompt_check.py, tool\movie_prompts.py. Backups: <file>.bak-kino13.
  Only text sent to the writer changes. Needs an engine restart.
.EXAMPLE
  .\setup\13-prompt-craft.ps1            # dry run
  .\setup\13-prompt-craft.ps1 -Apply
  .\setup\13-prompt-craft.ps1 -Undo
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$Undo,
    [string]$EngineRoot = 'E:\Kinoloom'
)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$mark = '# cinematic-videos setup\13-prompt-craft.ps1'

$actionOld = @'
    add("- One clear action: how it starts and how it ends."
        + (" The end of a segment is where the next one starts." if p.chain else ""))
'@
$actionNew = @"
    add("- One clear action: how it starts and how it ends."
        + (" The end of a segment is where the next one starts." if p.chain else ""))
    # how people move and act $mark
    add("- Pace it: what happens first, next and at the end (\"she pauses\", \"on the word "
        "'kyun' she opens her hand\"). Every sentence has a verb that moves something.")
    add("- Feelings as the body shows them (brows draw together, a slow breath out, shoulders drop, "
        "a small smile), never as labels like \"a look of surprise\".")
    add("- A speaker acts the line: a lean, a head tilt, one hand gesture on the key word. Anyone "
        "listening on screen reacts (a nod, eyes widening, a smile) with the mouth closed. Say where "
        "each person looks.")
    add("- Hands stay simple and visible: a hand that gestures is empty; no writing, typing or fine "
        "finger work. Real-time speed, natural weight, no slow motion.")
"@

$imageOld = @'
_IMAGE_RULE = ("Write that image's prompt as well: one paragraph describing the first frame exactly "
               "(shot size and angle, the setting and its light, who is where, how they look, their "
               "pose at that instant). No motion, no sound and no camera move in it. Segment 1 then "
               "starts from that frame.")
'@
$imageNew = @"
_IMAGE_RULE = ("Write that image's prompt as well: one paragraph describing the first frame exactly "
               "(shot size and angle, the setting and its light, who is where, how they look, their "
               "pose at that instant). It is the first instant of the action, not a posed portrait: "
               "bodies turned toward whoever they talk to, eyes on that person (or where the action "
               "says), hands visible and natural (resting on a table, starting a gesture), a prop only "
               "if the action uses it; two people in a conversation are framed so they clearly face each "
               "other (a two-shot or over the shoulder). No motion, no sound and no camera move in it. "
               "Segment 1 then starts from that frame.")  $mark
"@

$changes = @(
    @{ Name = 'shot prompts: movement, acting, hands'; File = 'tool\prompt_check.py'; Old = $actionOld; New = $actionNew },
    @{ Name = 'opening images: the first instant of the action'; File = 'tool\movie_prompts.py'; Old = $imageOld; New = $imageNew }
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
    $backup = "$path.bak-kino13"
    if (-not $Undo -and -not (Test-Path $backup)) { Copy-Item $path $backup }
    $out = $text.Replace($old, $new)
    if ($crlf) { $out = $out.Replace("`n", "`r`n") }
    [IO.File]::WriteAllText($path, $out, $utf8)
    Write-Host "  done  $($c.Name)" -ForegroundColor Green
}
Write-Host 'Restart the engine (close start.bat, start it again) when no film is rendering.'
