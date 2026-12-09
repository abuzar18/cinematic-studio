<#
.SYNOPSIS
  Sets a fixed page file on one drive so the 4-bit LTX-2.5 weights can spill out
  of 32 GB RAM without crashing. Run once, as administrator, then reboot.
.DESCRIPTION
  Turns off "Automatically manage paging file size" and sets a fixed size on the
  chosen drive. Other drives keep their page files. Undo: System Properties >
  Advanced > Performance > Settings > Advanced > Virtual memory > Automatic.
  Default is C: (Samsung 970 EVO NVMe). The model weights live on E: (SK hynix
  NVMe), so paging and weight streaming read from two different drives at once.
  Also makes sure Windows memory compression is on: it squeezes idle pages in
  RAM before anything goes to disk.
.EXAMPLE
  .\setup\01-pagefile.ps1
  .\setup\01-pagefile.ps1 -Drive E -SizeGB 64
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidatePattern('^[A-Za-z]$')][string]$Drive = 'C',
    [ValidateRange(16, 256)][int]$SizeGB = 64
)
$ErrorActionPreference = 'Stop'

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw 'Run this from an administrator PowerShell (right-click > Run as administrator).' }

$freeGB = [math]::Floor((Get-PSDrive $Drive).Free / 1GB)
if ($freeGB -lt $SizeGB + 20) { throw "Only $freeGB GB free on ${Drive}:, need $($SizeGB + 20) GB." }

$sizeMB = $SizeGB * 1024
$path = "${Drive}:\pagefile.sys"

if ($PSCmdlet.ShouldProcess($path, "fixed page file of $SizeGB GB")) {
    $cs = Get-CimInstance Win32_ComputerSystem
    if ($cs.AutomaticManagedPagefile) {
        Set-CimInstance -InputObject $cs -Property @{ AutomaticManagedPagefile = $false }
    }
    $existing = Get-CimInstance Win32_PageFileSetting | Where-Object { $_.Name -ieq $path }
    if ($existing) {
        Set-CimInstance -InputObject $existing -Property @{ InitialSize = [uint32]$sizeMB; MaximumSize = [uint32]$sizeMB }
    } else {
        New-CimInstance -ClassName Win32_PageFileSetting -Property @{
            Name = $path; InitialSize = [uint32]$sizeMB; MaximumSize = [uint32]$sizeMB } | Out-Null
    }
    Write-Host "Page file on ${Drive}: set to $SizeGB GB. Reboot for it to take effect." -ForegroundColor Green
}

if ($PSCmdlet.ShouldProcess('memory compression', 'enable')) {
    if (-not (Get-MMAgent).MemoryCompression) {
        Enable-MMAgent -MemoryCompression
        Write-Host 'Memory compression turned on (takes effect after reboot).' -ForegroundColor Green
    } else {
        Write-Host 'Memory compression already on.'
    }
}
