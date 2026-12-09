<#
.SYNOPSIS
  Installs the Kinoloom engine (ComfyUI + its own Python), then the model weights.
.DESCRIPTION
  Step A runs Kinoloom's INSTALL.bat: ~6.3 GB download, 20-60 min, safe to re-run.
  Step B runs install\INSTALL-MAIN.bat. Pick mode [3] and select:
    - LTX-2.5 (the W4A8 set, 28.8 GB)          video + synced audio
    - Qwen-Image 2.1 (15.4 GB)                  character / location stills
    - Z-Image Turbo                             fast draft stills
  Skip MiniMax H3 for now (94 GB, ~20 min per clip on this card).
  Every weight file is SHA-256 checked by the installer.
.EXAMPLE
  .\setup\02-engine.ps1
  .\setup\02-engine.ps1 -WeightsOnly
#>
[CmdletBinding()]
param(
    [string]$EngineRoot = 'E:\Kinoloom',
    [switch]$WeightsOnly
)
$ErrorActionPreference = 'Stop'

if (-not (Test-Path "$EngineRoot\INSTALL.bat")) {
    Write-Host "Cloning Kinoloom into $EngineRoot ..."
    git clone --depth 1 https://github.com/harlixay7/Kinoloom.git $EngineRoot
    if ($LASTEXITCODE) { throw 'git clone failed' }
}

Push-Location $EngineRoot
try {
    if (-not $WeightsOnly) {
        Write-Host "`n== Step A: engine install (window asks before admin steps) ==" -ForegroundColor Cyan
        cmd /c INSTALL.bat
        if ($LASTEXITCODE -notin 0, 2) { throw "INSTALL.bat stopped (code $LASTEXITCODE). See $EngineRoot\logs\install\LAST-FAILURE.txt" }
    }
    Write-Host "`n== Step B: model weights. Choose mode [3], then LTX-2.5, Qwen-Image 2.1, Z-Image Turbo ==" -ForegroundColor Cyan
    cmd /c install\INSTALL-MAIN.bat
    Write-Host "`nVerifying install ..." -ForegroundColor Cyan
    $enginePy = "$EngineRoot\tools\python\python.exe"
    if (Test-Path $enginePy) { & $enginePy install\verify_install.py }
    else { Write-Host "Engine Python not found at $enginePy; step A did not finish." -ForegroundColor Yellow }
} finally {
    Pop-Location
}
Write-Host "`nDone. Start the engine with: $EngineRoot\start.bat  (web app on http://127.0.0.1:8080)" -ForegroundColor Green
