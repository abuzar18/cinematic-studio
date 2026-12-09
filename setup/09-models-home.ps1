<#
.SYNOPSIS
  Puts every AI model on this PC in one folder, E:\Models, and leaves a link
  (NTFS junction) at each old place so every app keeps working unchanged.

.DESCRIPTION
  Only model weight folders are listed, never Python packages or venvs, and
  folders under -MinGB (1 GB) stay put unless named with -Only.

  Without -Apply it only shows the plan: what moves, sizes, and what is in use.
  With -Apply it moves each folder that is not in use:
    - same drive (E: -> E:): a rename, instant, no extra space
    - other drive (C: -> E:): robocopy, then checks file count and bytes match,
      and only then deletes the original
  then creates a junction at the old path pointing to the new one. Apps read
  and write through the junction as if nothing changed.

  Close the apps that use a folder first (the plan says which). A folder in use
  is skipped, so you can run the script again later for the rest.

  E:\Models\README.md lists where everything is; E:\Models\links.json is what
  -Undo uses to put things back.

  New projects should point at E:\Models directly (see README.md there).

.PARAMETER Apply
  Do the moves. Without it nothing changes.
.PARAMETER Undo
  Move everything listed in links.json back to its old place and remove the links.
.PARAMETER Root
  The models folder. Default E:\Models. Keep it on an NVMe drive (C: or E:).
.PARAMETER Only
  Move just these entries by name, e.g. -Only ollama,huggingface. Named entries move
  whatever their size.
.PARAMETER MinGB
  Folders smaller than this stay where they are (default 1 GB): only the big model
  folders are worth moving. Python packages (site-packages, venvs) are never touched.

.EXAMPLE
  .\setup\09-models-home.ps1                    # see the plan
  .\setup\09-models-home.ps1 -Apply             # move what is not in use
  .\setup\09-models-home.ps1 -Apply -Only ollama
  .\setup\09-models-home.ps1 -Undo
#>
[CmdletBinding(DefaultParameterSetName = 'Plan')]
param(
    [Parameter(ParameterSetName = 'Apply')][switch]$Apply,
    [Parameter(ParameterSetName = 'Undo')][switch]$Undo,
    [string]$Root = 'E:\Models',
    [string[]]$Only = @(),
    [double]$MinGB = 1
)
$ErrorActionPreference = 'Stop'

$U = $env:USERPROFILE
# Name, where it is today, folder under $Root, process names that hold it open, what uses it
$entries = @(
    @{ Name = 'kinoloom';    Src = 'E:\Kinoloom\models';                       Dst = 'kinoloom';            Procs = @('python', 'pythonw');  Note = 'Kinoloom engine: LTX-2.5, MiniMax H3, Qwen-Image, Z-Image, face/post models (ComfyUI layout)' },
    @{ Name = 'ollama';      Src = "$U\.ollama\models";                        Dst = 'ollama';              Procs = @('ollama', 'ollama app'); EnvVar = 'OLLAMA_MODELS'; Note = 'Ollama LLMs (qwen3 family)' },
    @{ Name = 'huggingface'; Src = "$U\.cache\huggingface\hub";                Dst = 'huggingface\hub';     Procs = @();                     Note = 'Hugging Face cache: faster-whisper (fast cuts, dubbing)' },
    # VoiceStudio is left out on purpose (user, 3 Dec 2026): the app manages and re-checks its own model cache.
    @{ Name = 'kokoro';      Src = 'E:\AIWorkbench\data\models';               Dst = 'aiworkbench';         Procs = @();                     Note = 'AIWorkbench: Kokoro TTS' },
    @{ Name = 'insightface'; Src = "$U\.insightface\models";                   Dst = 'insightface';         Procs = @('python', 'pythonw');  Note = 'InsightFace face models' },
    @{ Name = 'keras';       Src = "$U\.keras\models";                         Dst = 'keras';               Procs = @();                     Note = 'Keras downloaded models' }
)
if ($Only.Count) { $entries = $entries | Where-Object { $Only -contains $_.Name } }

$manifest = Join-Path $Root 'links.json'
$logDir = Join-Path $PSScriptRoot 'logs'
New-Item -ItemType Directory -Force $logDir | Out-Null

function Test-Link([string]$p) {
    (Test-Path -LiteralPath $p) -and ((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)
}
function Get-Size([string]$p) {
    $m = Get-ChildItem -LiteralPath $p -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum
    [pscustomobject]@{ Files = [int]$m.Count; Bytes = [int64]($m.Sum) }
}
function Get-Holders($e) {
    # A process name alone is too broad for python: only count ones running from the same place.
    $base = Split-Path $e.Src -Qualifier
    Get-Process -ErrorAction SilentlyContinue | Where-Object { $e.Procs -contains $_.ProcessName } | Where-Object {
        if ($_.ProcessName -notlike 'python*') { return $true }
        $path = try { $_.Path } catch { '' }
        $path -like 'E:\Kinoloom\*'      # the engine's own Python (ComfyUI loads these models)
    }
}
function Remove-Junction([string]$p) {
    # Never Remove-Item -Recurse on a junction in PowerShell 5.1: it can delete the target's files.
    cmd /c rmdir "$p" | Out-Null
    if (Test-Path -LiteralPath $p) { throw "could not remove the link at $p" }
}
function Set-AppPath($name, [string]$value) {
    # Some apps do not follow a junction at their top folder (Ollama lists nothing), so set their own setting too.
    $e = $entries | Where-Object { $_.Name -eq $name -and $_.EnvVar }
    if (-not $e) { return }
    [Environment]::SetEnvironmentVariable($e.EnvVar, $(if ($value) { $value } else { $null }), 'User')
    Write-Host "$($e.EnvVar) = $value (user setting). Quit $name from the tray and start it again to use it." -ForegroundColor Yellow
}
function Read-Manifest {
    if (-not (Test-Path $manifest)) { return @() }
    # PowerShell 5.1 hands back a JSON array as one object, and older runs wrapped entries in {value, Count}
    $all = foreach ($x in (Get-Content $manifest -Raw | ConvertFrom-Json)) { $x }
    @(foreach ($x in $all) { if ($x.PSObject.Properties['value']) { $x.value } else { $x } })
}
function Save-Manifest($items) {
    ConvertTo-Json -InputObject @($items | ForEach-Object { $_ }) -Depth 3 | Set-Content $manifest -Encoding UTF8
}
function Write-Readme {
    $rows = Read-Manifest | ForEach-Object { "| ``$($_.name)`` | ``$($_.dst)`` | ``$($_.src)`` | $($_.note) |" }
    @"
# Models

Every AI model on this PC lives here. The old folders are links (junctions) that point here, so apps
that still use the old paths keep working. Made by ``E:\PROJECTS\cinematic vedios\setup\09-models-home.ps1``.

| Name | Folder here | Old path (now a link) | Used by |
|---|---|---|---|
$($rows -join "`n")

New projects: point straight at this folder, e.g. a ComfyUI ``extra_model_paths.yaml`` with
``base_path: E:\Models\kinoloom``, ``OLLAMA_MODELS=E:\Models\ollama`` (set for you; Ollama ignores the link otherwise), ``HF_HUB_CACHE=E:\Models\huggingface\hub``.

Put things back: ``.\setup\09-models-home.ps1 -Undo``. Never delete a link with Remove-Item -Recurse; use ``rmdir <path>``.
"@ | Set-Content (Join-Path $Root 'README.md') -Encoding UTF8
}

# ---- undo ------------------------------------------------------------------------
if ($Undo) {
    Start-Transcript (Join-Path $logDir "09-models-undo-$(Get-Date -f yyyyMMdd-HHmmss).log") | Out-Null
    $left = @()
    foreach ($m in Read-Manifest) {
        if ($Only.Count -and $Only -notcontains $m.name) { $left += $m; continue }
        Write-Host "`n== $($m.name): $($m.dst) -> $($m.src)" -ForegroundColor Cyan
        if (-not (Test-Link $m.src)) { Write-Warning "$($m.src) is not a link any more; leaving it"; $left += $m; continue }
        Remove-Junction $m.src
        if ((Split-Path $m.src -Qualifier) -eq (Split-Path $m.dst -Qualifier)) {
            Move-Item -LiteralPath $m.dst -Destination $m.src
        } else {
            robocopy $m.dst $m.src /E /COPY:DAT /DCOPY:DAT /R:2 /W:5 /MT:8 /NFL /NDL /NP | Out-Host
            if ($LASTEXITCODE -ge 8) { throw "robocopy failed ($LASTEXITCODE); $($m.dst) is untouched" }
            Remove-Item -LiteralPath $m.dst -Recurse -Force
        }
        Set-AppPath $m.name ''
        Write-Host 'back in place' -ForegroundColor Green
    }
    Save-Manifest $left
    Write-Readme
    Stop-Transcript | Out-Null
    exit 0
}

# ---- plan --------------------------------------------------------------------------
$plan = foreach ($e in $entries) {
    $dst = Join-Path $Root $e.Dst
    $state = 'move'; $size = [pscustomobject]@{ Files = 0; Bytes = 0 }
    if (Test-Link $e.Src) {
        $state = 'done (already a link)'
        if ($e.EnvVar -and [Environment]::GetEnvironmentVariable($e.EnvVar, 'User') -ne $dst) {
            $state = "done, but $($e.EnvVar) not set"
            if ($Apply) { Set-AppPath $e.Name $dst }
        }
    }
    elseif (-not (Test-Path -LiteralPath $e.Src)) {
        $state = if ($e.Name -eq 'voicestudio') { 'link only (folder not made yet)' } else { 'not on this PC' }
    } else {
        $size = Get-Size $e.Src
        if (-not $Only.Count -and -not $e.Grows -and $size.Bytes -lt $MinGB * 1GB) { $state = "small, stays (under $MinGB GB)" }
    }
    $holders = @(Get-Holders $e)
    if ($state -eq 'move' -and $holders.Count) { $state = 'IN USE: close ' + (($holders.ProcessName | Sort-Object -Unique) -join ', ') }
    [pscustomobject]@{
        Name = $e.Name; State = $state; GB = [math]::Round($size.Bytes / 1GB, 1)
        Copy = (Split-Path $e.Src -Qualifier) -ne (Split-Path $Root -Qualifier)
        From = $e.Src; To = $dst; Entry = $e; Size = $size
    }
}
$plan | Format-Table Name, State, GB, @{n = 'Copies'; e = { if ($_.Copy) { 'yes' } else { 'no (rename)' } } }, From, To -AutoSize | Out-String -Width 250 | Write-Host

$need = ($plan | Where-Object { $_.State -eq 'move' -and $_.Copy } | ForEach-Object { $_.Size.Bytes } | Measure-Object -Sum).Sum
if (-not $need) { $need = 0 }
$free = (Get-PSDrive (Split-Path $Root -Qualifier).TrimEnd(':')).Free
'{0:N1} GB will be copied across drives; {1:N1} GB free on {2} now, {3:N1} GB after.' -f ($need / 1GB), ($free / 1GB), (Split-Path $Root -Qualifier), (($free - $need) / 1GB) | Write-Host
if (-not $Apply) {
    Write-Host "`nNothing changed. Close the apps marked IN USE, then run with -Apply." -ForegroundColor Yellow
    exit 0
}
if ($need -gt $free - 20GB) { throw "not enough room on $Root (keep 20 GB spare). Free space first or use -Only." }

# ---- apply -------------------------------------------------------------------------
Start-Transcript (Join-Path $logDir "09-models-$(Get-Date -f yyyyMMdd-HHmmss).log") | Out-Null
New-Item -ItemType Directory -Force $Root | Out-Null
$done = [Collections.ArrayList]::new()
foreach ($x in Read-Manifest) { [void]$done.Add($x) }
foreach ($p in $plan) {
    $e = $p.Entry
    if ($p.State -like 'IN USE*') { Write-Warning "$($e.Name): skipped, $($p.State)"; continue }
    if ($p.State -notin @('move', 'link only (folder not made yet)')) { continue }
    Write-Host "`n== $($e.Name): $($p.From) -> $($p.To)" -ForegroundColor Cyan
    New-Item -ItemType Directory -Force (Split-Path $p.To) | Out-Null
    if ($p.State -eq 'move') {
        if ((Test-Path -LiteralPath $p.To) -and @(Get-ChildItem -LiteralPath $p.To -Force).Count) {
            Write-Warning "$($p.To) already has files; skipping $($e.Name) so nothing is overwritten"; continue
        }
        if (Test-Path -LiteralPath $p.To) { Remove-Item -LiteralPath $p.To -Force }
        if (-not $p.Copy) {
            Move-Item -LiteralPath $p.From -Destination $p.To          # same drive: a rename
        } else {
            robocopy $p.From $p.To /E /COPY:DAT /DCOPY:DAT /R:2 /W:5 /MT:8 /NFL /NDL /NP | Out-Host
            if ($LASTEXITCODE -ge 8) { throw "robocopy failed ($LASTEXITCODE) for $($e.Name); the original is untouched" }
            $after = Get-Size $p.To
            if ($after.Files -ne $p.Size.Files -or $after.Bytes -ne $p.Size.Bytes) {
                throw "$($e.Name): copy does not match ($($after.Files) files/$($after.Bytes) bytes vs $($p.Size.Files)/$($p.Size.Bytes)); the original is untouched"
            }
            try {
                Remove-Item -LiteralPath $p.From -Recurse -Force
            } catch {
                # something still had a file open: put back whatever was deleted and leave it as it was
                robocopy $p.To $p.From /E /COPY:DAT /R:2 /W:5 /NFL /NDL /NP | Out-Null
                Remove-Item -LiteralPath $p.To -Recurse -Force -ErrorAction SilentlyContinue
                Write-Warning "$($e.Name): a file is still in use ($($_.Exception.Message)). Nothing changed; close the app and run again."
                continue
            }
        }
    } else {
        New-Item -ItemType Directory -Force $p.To | Out-Null
        New-Item -ItemType Directory -Force (Split-Path $p.From) | Out-Null
    }
    New-Item -ItemType Junction -Path $p.From -Target $p.To | Out-Null
    [void]$done.Add([pscustomobject]@{ name = $e.Name; src = $p.From; dst = $p.To; note = $e.Note; moved = (Get-Date -f s) })
    Save-Manifest $done
    Write-Host "moved; $($p.From) now links to $($p.To)" -ForegroundColor Green
    Set-AppPath $e.Name $p.To
}
Write-Readme
Stop-Transcript | Out-Null
Write-Host "`nDone. See $Root\README.md. Run the script again (no -Apply) to check: every row should say done." -ForegroundColor Green
