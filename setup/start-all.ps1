<#
.SYNOPSIS
  Starts everything the studio needs, one after the other: the Kinoloom engine,
  then Cinematic Studio in your browser (VoiceStudio only with -WithVoice).
.DESCRIPTION
  Anything already running is left alone. Each part is waited for until it
  answers, so the Studio opens with the engine ready. Closing this window
  never stops a render.
.PARAMETER WithVoice
  Open VoiceStudio too. Off by default: it holds about 8 GB of RAM even when
  idle, and a language change opens it by itself when it is needed.
.PARAMETER NoVoice
  Kept for old shortcuts; VoiceStudio is skipped by default now.
.PARAMETER EngineDir
  Where Kinoloom is installed.
.EXAMPLE
  .\setup\start-all.ps1
.EXAMPLE
  .\setup\start-all.ps1 -WithVoice
#>
[CmdletBinding()]
param(
    [switch]$WithVoice,
    [switch]$NoVoice,
    [string]$EngineDir = 'E:\Kinoloom',
    [int]$EnginePort = 8080,
    [int]$EngineWaitSec = 300,
    [string]$VoiceStudioExe = 'C:\Program Files\VoiceStudio\VoiceStudio.exe',
    [int]$VoiceWaitSec = 180
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$Host.UI.RawUI.WindowTitle = 'Cinematic Studio: starting'

function Test-Port([int]$Port) {
    $c = New-Object Net.Sockets.TcpClient
    try {
        $iar = $c.BeginConnect('127.0.0.1', $Port, $null, $null)
        return ($iar.AsyncWaitHandle.WaitOne(500) -and $c.Connected)
    } catch { return $false } finally { $c.Close() }
}

function Wait-Until([scriptblock]$Ready, [int]$Seconds, [string]$What) {
    $t0 = Get-Date
    while (((Get-Date) - $t0).TotalSeconds -lt $Seconds) {
        if (& $Ready) { Write-Host " ready" -ForegroundColor Green; return $true }
        Write-Host '.' -NoNewline
        Start-Sleep -Seconds 3
    }
    Write-Host " not ready after $Seconds s" -ForegroundColor Yellow
    Write-Host "  $What" -ForegroundColor Yellow
    return $false
}

function Get-VoiceStudioUrl {
    $f = Join-Path $env:APPDATA 'VoiceStudio\backend.json'
    try { return ((Get-Content $f -Raw | ConvertFrom-Json).url).TrimEnd('/') } catch { return '' }
}

function Test-VoiceStudio {
    # the port changes on every restart: ask the address the app wrote down
    $u = Get-VoiceStudioUrl
    if (-not $u) { return $false }
    try { return ((Invoke-RestMethod -Uri "$u/health" -TimeoutSec 3).status -eq 'ok') } catch { return $false }
}

Write-Host ''
Write-Host 'Cinematic Studio: starting everything' -ForegroundColor Cyan
Write-Host ''

# 1. the engine: the slowest part (it loads its models), so it goes first
Write-Host '1/3 Kinoloom engine ' -NoNewline
if (Test-Port $EnginePort) {
    Write-Host 'already running' -ForegroundColor Green
} else {
    $bat = Join-Path $EngineDir 'start.bat'
    if (-not (Test-Path $bat)) {
        Write-Host "not found at $bat" -ForegroundColor Red
    } else {
        Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', 'start', '"Kinoloom engine"', '/min', "`"$bat`"" `
            -WorkingDirectory $EngineDir -WindowStyle Hidden
        Write-Host 'starting' -NoNewline
        [void](Wait-Until { Test-Port $EnginePort } $EngineWaitSec `
            "Look at the 'Kinoloom engine' window for an error. The Studio still opens; Start film waits for it.")
    }
}

# 2. VoiceStudio: only for dubbing, and ~8 GB of RAM while open, so only on -WithVoice
Write-Host '2/3 VoiceStudio ' -NoNewline
if ($NoVoice -or -not $WithVoice) {
    Write-Host 'not opened (a language change opens it when needed; -WithVoice opens it now)'
} elseif (Test-VoiceStudio) {
    Write-Host 'already running' -ForegroundColor Green
} elseif (-not (Test-Path $VoiceStudioExe)) {
    Write-Host "not installed ($VoiceStudioExe); dubbing will not work" -ForegroundColor Yellow
} else {
    if (-not (Get-Process -Name 'VoiceStudio' -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $VoiceStudioExe -WindowStyle Minimized
    }
    Write-Host 'starting' -NoNewline
    [void](Wait-Until { Test-VoiceStudio } $VoiceWaitSec `
        'It may still be loading; a dub waits for it on its own.')
}

# 3. the Studio itself (Studio.bat opens the browser, or just the page if it already runs)
Write-Host '3/3 Cinematic Studio ' -NoNewline
Start-Process -FilePath (Join-Path $repo 'Studio.bat') -WorkingDirectory $repo -WindowStyle Minimized
Write-Host 'opening in your browser' -ForegroundColor Green
Write-Host ''
Write-Host 'All started. This window closes in 5 seconds.' -ForegroundColor Cyan
Start-Sleep -Seconds 5
