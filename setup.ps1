<#
.SYNOPSIS
  Whole setup in one go: page file, engine, model weights, writers, checks.
.DESCRIPTION
  Safe to run again at any time: every step checks first and skips what is done.
  A broken download just needs another run.

    1. Page file 64 GB on C: + memory compression (one Windows admin prompt)
    2. Kinoloom engine cloned to E:\Kinoloom
    3. Engine install: own Python, ComfyUI x3, ffmpeg (~6.3 GB, 20-60 min)
    4. Model weights: LTX-2.5, Qwen-Image 2.1, Z-Image Turbo, post/face models
       (~50 GB, 1-3 h, every file SHA-256 checked)
       With -WithH3: MiniMax H3 for hero shots (~34 GB more, asks about its licence)
    5. config\settings.toml
    6. Story writers: Claude CLI login check (+ Codex/ChatGPT with -WithCodex)
    7. Final check

  You only need to be at the PC for the first minutes: the admin prompt, the
  model licence question (skip it with -AcceptLicenses once you have read them),
  and a Visual C++ runtime prompt if this PC lacks it (press Enter).
  Everything is logged to setup\logs\.
.EXAMPLE
  .\setup.ps1
  .\setup.ps1 -WithCodex
  .\setup.ps1 -WithH3 -WithCodex     # best quality: H3 hero shots + both writers
  .\setup.ps1 -AcceptLicenses        # fully unattended weights step
#>
[CmdletBinding()]
param(
    [string]$EngineRoot = 'E:\Kinoloom',
    [ValidatePattern('^[A-Za-z]$')][string]$PagefileDrive = 'C',
    [ValidateRange(32, 256)][int]$PagefileGB = 64,
    [string[]]$Models = @('ltx25', 'qwen21', 'zimage', 'post'),
    [switch]$WithCodex,
    [switch]$WithH3,
    [switch]$AcceptLicenses,
    [switch]$SkipPagefile
)
$ErrorActionPreference = 'Stop'
$Repo = $PSScriptRoot
$LogDir = Join-Path $Repo 'setup\logs'
New-Item -ItemType Directory -Force $LogDir | Out-Null
Start-Transcript -Path (Join-Path $LogDir ("setup-{0:yyyyMMdd-HHmm}.log" -f (Get-Date))) | Out-Null
$t0 = Get-Date
$needReboot = $false
$problems = @()

function Step([string]$n, [string]$text) {
    Write-Host ''
    Write-Host ("== [{0}/7] {1:HH:mm}  {2}" -f $n, (Get-Date), $text) -ForegroundColor Cyan
}

try {
    # ---------------------------------------------------------------- 1
    Step 1 "Page file ${PagefileDrive}: $PagefileGB GB + memory compression"
    $pf = Get-CimInstance Win32_PageFileSetting | Where-Object { $_.Name -ieq "${PagefileDrive}:\pagefile.sys" }
    $auto = (Get-CimInstance Win32_ComputerSystem).AutomaticManagedPagefile
    if ($SkipPagefile) {
        Write-Host 'skipped (-SkipPagefile)'
    } elseif ($pf -and -not $auto -and $pf.MaximumSize -ge $PagefileGB * 1024) {
        Write-Host "already set: $($pf.MaximumSize / 1024) GB"
    } else {
        Write-Host 'Windows will ask for administrator rights once.' -ForegroundColor Yellow
        $p = Start-Process powershell -Verb RunAs -Wait -PassThru -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$Repo\setup\01-pagefile.ps1`"",
            '-Drive', $PagefileDrive, '-SizeGB', $PagefileGB)
        if ($p.ExitCode -eq 0) { $needReboot = $true; Write-Host 'done; takes effect after a reboot' -ForegroundColor Green }
        else { $problems += "page file step exited $($p.ExitCode): run setup\01-pagefile.ps1 as admin" }
    }

    # ---------------------------------------------------------------- 2
    Step 2 "Engine source at $EngineRoot"
    if (Test-Path "$EngineRoot\INSTALL.bat") {
        Write-Host 'already there'
    } else {
        git clone --depth 1 https://github.com/harlixay7/Kinoloom.git $EngineRoot
        if ($LASTEXITCODE) { throw 'git clone failed: check the internet connection and run again' }
    }
    $enginePy = "$EngineRoot\tool\.venv\Scripts\python.exe"

    # ---------------------------------------------------------------- 3
    Step 3 'Engine install (Python, ComfyUI, ffmpeg) - 20 to 60 min'
    if ((Test-Path $enginePy) -and (Test-Path "$EngineRoot\tool\settings.yaml")) {
        Write-Host 'already installed (re-run INSTALL.bat yourself to repair)'
    } else {
        Push-Location $EngineRoot
        try { cmd /c 'install\INSTALL-MAIN.bat /auto' ; $rc = $LASTEXITCODE } finally { Pop-Location }
        if ($rc -eq 2) { $problems += 'some engine parts failed: run .\setup.ps1 again' }
        elseif ($rc -ne 0) { throw "engine install stopped (code $rc). Reason: $EngineRoot\logs\install\LAST-FAILURE.txt. Fix it and run .\setup.ps1 again" }
    }

    # ---------------------------------------------------------------- 4
    Step 4 "Model weights: $($Models -join ', ') - 1 to 3 h"
    $args4 = @("$EngineRoot\install\install_components.py", '--components', ($Models -join ','))
    if ($AcceptLicenses) { $args4 += '--yes' }
    else { Write-Host 'It lists each model with its size and licence and asks you to accept. Use -AcceptLicenses to skip that next time.' -ForegroundColor Yellow }
    Push-Location $EngineRoot
    try { & $enginePy @args4; $rc = $LASTEXITCODE } finally { Pop-Location }
    if ($rc -ne 0) { $problems += "weights step exited $rc (a broken download?): run .\setup.ps1 again, finished files are kept" }

    if ($WithH3) {
        Write-Host ''
        Write-Host '-- MiniMax H3 for hero shots (~34 GB, licence check first) --' -ForegroundColor Cyan
        try {
            & (Join-Path $Repo 'setup\04-h3.ps1') -EngineRoot $EngineRoot
            if ($LASTEXITCODE) { $problems += 'H3 step did not finish: run .\setup\04-h3.ps1 again (downloads resume)' }
        } catch {
            $problems += "H3 step: $_ (run .\setup\04-h3.ps1 again; downloads resume)"
        }
    }

    # ---------------------------------------------------------------- 5
    Step 5 'Driver settings'
    $toml = Join-Path $Repo 'config\settings.toml'
    if (Test-Path $toml) { Write-Host 'config\settings.toml kept as is' }
    else { Copy-Item (Join-Path $Repo 'config\settings.example.toml') $toml; Write-Host 'config\settings.toml created' }

    # ---------------------------------------------------------------- 6
    Step 6 'Story writers'
    if (Get-Command claude -ErrorAction SilentlyContinue) {
        $probe = 'Reply with the single word OK.' | claude -p --output-format text --tools '""' --no-session-persistence --strict-mcp-config 2>&1
        if ("$probe" -notmatch '\bOK\b') {
            Write-Host 'Claude CLI is not signed in. A browser opens to sign in.' -ForegroundColor Yellow
            claude auth login
        }
        Write-Host 'claude: ready' -ForegroundColor Green
    } else {
        $problems += 'Claude Code CLI not found'
    }
    if ($WithCodex) {
        if (-not (Get-Command codex -ErrorAction SilentlyContinue)) {
            npm install -g @openai/codex
            if ($LASTEXITCODE) { $problems += 'npm install @openai/codex failed' }
        }
        if (Get-Command codex -ErrorAction SilentlyContinue) {
            Write-Host "Sign in with 'Sign in with ChatGPT' in the browser that opens." -ForegroundColor Yellow
            codex login
        }
    }

    # ---------------------------------------------------------------- 7
    Step 7 'Checks'
    Push-Location $EngineRoot
    try { & $enginePy install\verify_install.py; if ($LASTEXITCODE) { $problems += 'engine verify reported problems (see above)' } }
    finally { Pop-Location }
    Push-Location (Join-Path $Repo 'pipeline')
    try { python -W ignore -m unittest discover -s tests -t . 2>&1 | Select-Object -Last 1 }
    finally { Pop-Location }
    & (Join-Path $Repo 'setup\00-check.ps1') -EngineRoot $EngineRoot
} catch {
    $problems += "$_"
} finally {
    $mins = [math]::Round(((Get-Date) - $t0).TotalMinutes)
    Write-Host ''
    Write-Host ('=' * 70)
    if ($problems) {
        Write-Host "Setup finished in $mins min with problems:" -ForegroundColor Yellow
        $problems | ForEach-Object { Write-Host "  - $_" -ForegroundColor Yellow }
        Write-Host 'Run .\setup.ps1 again after fixing them; finished steps are skipped.'
    } else {
        Write-Host "Setup complete in $mins min." -ForegroundColor Green
    }
    if ($needReboot) { Write-Host 'REBOOT NOW so the page file takes effect.' -ForegroundColor Yellow }
    Write-Host 'Then: E:\Kinoloom\start.bat, and .\run.ps1 -Idea "..." -Duration 30 -Checkpoints'
    Write-Host ('=' * 70)
    Stop-Transcript | Out-Null
}
