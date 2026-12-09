<#
.SYNOPSIS
  Checks this PC before the install. Changes nothing.
.EXAMPLE
  .\setup\00-check.ps1
#>
[CmdletBinding()]
param([string]$EngineRoot = 'E:\Kinoloom')

$ErrorActionPreference = 'Continue'
$fail = 0
function Test-Item([string]$Name, [bool]$Ok, [string]$Detail, [string]$Fix = '') {
    $mark = if ($Ok) { '[ OK ]' } else { '[FAIL]'; $script:fail++ }
    $color = if ($Ok) { 'Green' } else { 'Red' }
    Write-Host ("{0} {1,-22} {2}" -f $mark, $Name, $Detail) -ForegroundColor $color
    if (-not $Ok -and $Fix) { Write-Host "        fix: $Fix" -ForegroundColor Yellow }
}

# GPU and driver: LTX-2.5 runs on Kinoloom's CUDA 13.0 build, which needs driver R580+
$smi = & nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>$null
if ($smi) {
    $name, $mem, $drv = ($smi -split ',').ForEach({ $_.Trim() })
    Test-Item 'GPU' $true "$name, $mem"
    Test-Item 'NVIDIA driver' ([double]$drv -ge 580) $drv 'update the Game Ready / Studio driver to 580 or newer'
} else {
    Test-Item 'GPU' $false 'nvidia-smi not found' 'install the NVIDIA driver'
}

$ramGB = [math]::Round((Get-CimInstance Win32_PhysicalMemory | Measure-Object Capacity -Sum).Sum / 1GB)
Test-Item 'RAM' ($ramGB -ge 32) "$ramGB GB (64 GB recommended)" 'add RAM'

# page file: with 32 GB RAM the engine spills weights into it
$pf = Get-CimInstance Win32_PageFileUsage | Measure-Object AllocatedBaseSize -Sum
$pfGB = [math]::Round($pf.Sum / 1024)
$needPf = $ramGB -lt 64
Test-Item 'Page file' ((-not $needPf) -or $pfGB -ge 48) "$pfGB GB allocated" 'run setup\01-pagefile.ps1 as administrator, then reboot'

# free RAM right now. 20 GB is a rough target: the 4-bit LTX-2.5 transformer
# (~13 GB) streams from RAM while the GPU works; the rest spills to the page file
$os = Get-CimInstance Win32_OperatingSystem
$freeRam = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
Test-Item 'RAM free now' ($freeRam -ge 20) "$freeRam GB (want 20+ before a render)" 'close Chrome and other big apps before rendering'
if ($freeRam -lt 20) {
    Get-Process | Group-Object Name | ForEach-Object {
        [pscustomobject]@{ Name = $_.Name; GB = [math]::Round(($_.Group | Measure-Object WorkingSet64 -Sum).Sum / 1GB, 1) } } |
        Sort-Object GB -Descending | Select-Object -First 5 |
        ForEach-Object { Write-Host ("        {0,-20} {1} GB" -f $_.Name, $_.GB) -ForegroundColor Yellow }
}

$drive = (Split-Path -Qualifier $EngineRoot).TrimEnd(':')
$freeGB = [math]::Round((Get-PSDrive $drive).Free / 1GB)
Test-Item "Free on ${drive}:" ($freeGB -ge 90) "$freeGB GB (need ~90 GB: 17 install + 45 weights + renders)" 'free up space'

Test-Item 'Engine folder' (Test-Path "$EngineRoot\INSTALL.bat") $EngineRoot "git clone --depth 1 https://github.com/harlixay7/Kinoloom.git $EngineRoot"
Test-Item 'Engine installed' (Test-Path "$EngineRoot\tool\.venv") 'tool\.venv' 'run setup\02-engine.ps1'
Test-Item 'Python 3.11+' ([bool](Get-Command python -ErrorAction SilentlyContinue)) (& python --version 2>&1) 'install Python 3.11+'
Test-Item 'ffmpeg' ([bool](Get-Command ffmpeg -ErrorAction SilentlyContinue)) 'on PATH' 'winget install Gyan.FFmpeg'

$claude = [bool](Get-Command claude -ErrorAction SilentlyContinue)
$codex = [bool](Get-Command codex -ErrorAction SilentlyContinue)
Test-Item 'Story writer' ($claude -or $codex) ("claude: $claude, codex: $codex") 'run setup\03-writers.ps1'

Write-Host ''
if ($fail) { Write-Host "$fail check(s) failed. Fix them, then run this again." -ForegroundColor Yellow; exit 1 }
Write-Host 'All checks passed.' -ForegroundColor Green
