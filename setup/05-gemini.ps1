<#
.SYNOPSIS
  Adds Google Gemini as a free backup story writer (3rd, after Claude and ChatGPT).
.DESCRIPTION
  1. Open https://aistudio.google.com/apikey, sign in with your Google account,
     press "Create API key" and copy it.
  2. Run this script and paste the key when asked.
  The key is saved only on this PC in config\gemini.env (gitignored, never
  committed) and tested with one tiny request. Free keys have a daily cap;
  when it is used up the run moves on to Ollama.
.EXAMPLE
  .\setup\05-gemini.ps1
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$envFile = Join-Path $repo 'config\gemini.env'

if ((Test-Path $envFile) -and ((Read-Host "A key is already saved. Replace it? [y/N]") -notin 'y', 'yes')) {
    Write-Host 'Keeping the saved key; testing it.'
} else {
    $secure = Read-Host 'Paste your Gemini API key (from aistudio.google.com/apikey)' -AsSecureString
    $key = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
    if (-not $key.Trim()) { throw 'No key entered. Nothing saved.' }
    [IO.File]::WriteAllText($envFile, "GEMINI_API_KEY=$($key.Trim())`r`n", (New-Object Text.UTF8Encoding $false))
    Write-Host "Saved to $envFile" -ForegroundColor Green
}

Write-Host 'Testing the key...'
Push-Location (Join-Path $repo 'pipeline')
try {
    python -c @"
import sys, tempfile
from pathlib import Path
from kino import config, writers
s = config.load()
w = writers.GeminiApi(key=writers.gemini_key(config.CONFIG_DIR), model=s.gemini_model)
print('models tried in order:', ', '.join(w.models()))
print('reply:', w.write('Reply with exactly: OK', Path(tempfile.mkdtemp())).strip()[:40])
"@
    if ($LASTEXITCODE) { throw 'No Gemini model answered (see above). HTTP 400/401/403 = bad key: run again and replace it. HTTP 429 on every model = free quota used up for today: it resets at midnight Pacific time.' }
} finally { Pop-Location }
Write-Host 'Gemini is ready as the 3rd writer (Claude -> ChatGPT -> Gemini -> Ollama).' -ForegroundColor Green
