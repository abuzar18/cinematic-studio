<#
.SYNOPSIS
  Puts a "Cinematic Studio" icon on your desktop. Double-click it to start everything:
  the engine, VoiceStudio and the studio page (Start-All.bat), each only if it is not running yet.
.EXAMPLE
  .\setup\07-desktop-icon.ps1
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$desktop = [Environment]::GetFolderPath('Desktop')
$lnk = Join-Path $desktop 'Cinematic Studio.lnk'
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($lnk)
$s.TargetPath = Join-Path $repo 'Start-All.bat'
$s.WorkingDirectory = $repo
$s.WindowStyle = 1                       # a small window shows what is starting, then closes
$s.Description = 'Cinematic Studio: make films point-and-click'
$s.IconLocation = "$env:SystemRoot\System32\imageres.dll,186"
$s.Save()
Write-Host "Desktop icon created: $lnk" -ForegroundColor Green
