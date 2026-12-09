<#
.SYNOPSIS
  Installs (or starts) the voice engine used for dubbing: changing the spoken
  language of finished films and of your own videos, in a cloned voice.

.DESCRIPTION
  Two engines; pick one with -Engine (you can install both):

  zonos       ZONOS3-Mini by Zyphra (Apache 2.0, Nov 2026). 43 languages including
              Urdu, Punjabi and Hindi; clones a voice from 10-60 s of audio.
              Zyphra publishes no Windows build, so it runs inside WSL2 (Ubuntu).
              Download: ~4 GB CUDA toolkit + ~9 GB model on first start.
              Recommended: it is the only local engine here that speaks real Urdu.

  chatterbox  Chatterbox Multilingual V3 by Resemble AI (MIT). Runs on Windows
              directly in its own venv. 23 languages: Hindi yes, Urdu no (Urdu
              lines are spoken through the Hindi voice). Archived Aug 2026.
              Download: ~3 GB (PyTorch CUDA) + ~2 GB model on first use.

  Nothing here touches the system Python or E:\Kinoloom. After installing, set
  [voice] engine in config\settings.toml if you picked chatterbox.

  Not tested on this PC yet: run it, and send the last 30 lines if a step fails.

.PARAMETER Engine
  zonos or chatterbox.
.PARAMETER Start
  zonos only: start the ZONOS3 server (keep that window open while dubbing).
.PARAMETER Distro
  WSL distribution to use for zonos. Default Ubuntu.
.PARAMETER Root
  Windows folder for the chatterbox venv. Default E:\KinoVoice (path without spaces).

.EXAMPLE
  .\setup\08-voice.ps1 -Engine zonos           # install (first time)
  .\setup\08-voice.ps1 -Engine zonos -Start    # start the server before dubbing
  .\setup\08-voice.ps1 -Engine chatterbox
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('zonos', 'chatterbox')][string]$Engine,
    [switch]$Start,
    [string]$Distro = 'Ubuntu',
    [string]$Root = 'E:\KinoVoice'
)
$ErrorActionPreference = 'Stop'

function Step($t) { Write-Host "`n== $t" -ForegroundColor Cyan }

if ($Engine -eq 'chatterbox') {
    $venv = Join-Path $Root 'chatterbox'
    $py = Join-Path $venv 'Scripts\python.exe'
    Step "Chatterbox venv in $venv"
    if (-not (Test-Path $py)) {
        New-Item -ItemType Directory -Force $Root | Out-Null
        & py -3.11 -m venv $venv
        if ($LASTEXITCODE) { throw "could not make a Python 3.11 venv (is the 'py' launcher installed?)" }
    }
    & $py -m pip install --upgrade pip
    Step 'Installing chatterbox-tts'
    & $py -m pip install chatterbox-tts
    if ($LASTEXITCODE) { throw 'pip install chatterbox-tts failed' }
    # chatterbox pins a torch version; swap in the CUDA build of that same version
    $tv = (& $py -c "import torch; print(torch.__version__.split('+')[0])").Trim()
    Step "Switching torch $tv to its CUDA build"
    & $py -m pip install --force-reinstall --no-deps "torch==$tv" "torchaudio==$tv" --index-url https://download.pytorch.org/whl/cu124
    if ($LASTEXITCODE) { Write-Warning "no CUDA wheel for torch $tv on cu124; trying cu121"; & $py -m pip install --force-reinstall --no-deps "torch==$tv" "torchaudio==$tv" --index-url https://download.pytorch.org/whl/cu121 }
    & $py -c "import torch; print('CUDA:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else '')"
    Step 'Done'
    Write-Host "Now set this in config\settings.toml:" -ForegroundColor Green
    Write-Host "  [voice]`n  engine = `"chatterbox`"`n  chatterbox_python = '$py'"
    Write-Host "The model (~2 GB) downloads on the first dub."
    exit 0
}

# ---- zonos (WSL2) ---------------------------------------------------------------
$have = (wsl.exe -l -q 2>$null) -replace "`0", '' | Where-Object { $_.Trim() -eq $Distro }
if (-not $have) {
    Step "WSL2 with $Distro is not installed"
    Write-Host "Run this once in an ADMIN PowerShell, reboot if asked, open '$Distro' from the Start menu" -ForegroundColor Yellow
    Write-Host "and create your Linux user name and password. Then run this script again:"
    Write-Host "  wsl --install -d $Distro"
    exit 2
}

if ($Start) {
    Step "Starting ZONOS3 on http://127.0.0.1:1919 (first start compiles kernels and downloads ~9 GB: be patient)"
    Write-Host 'Keep this window open while dubbing. Ctrl+C stops it. It shares the GPU: dub when no film is rendering.'
    wsl.exe -d $Distro -- bash -lc 'cd ~/ZONOS3-Mini && servers/sgl/scripts/serve.sh'
    exit $LASTEXITCODE
}

Step "Installing ZONOS3-Mini inside WSL ($Distro)"
$linux = @'
set -euo pipefail
echo "-- GPU visible in WSL?"
nvidia-smi --query-gpu=name,memory.total --format=csv || { echo "No GPU in WSL: update the NVIDIA Windows driver"; exit 3; }
echo "-- base tools"
sudo apt-get update -y
sudo apt-get install -y git curl build-essential ffmpeg
if [ ! -x /usr/local/cuda-12.8/bin/nvcc ]; then
  echo "-- CUDA 12.8 toolkit for WSL (~4 GB; the Windows driver already provides the GPU)"
  curl -fsSLo /tmp/cuda-keyring.deb https://developer.download.nvidia.com/compute/cuda/repos/wsl-ubuntu/x86_64/cuda-keyring_1.1-1_all.deb
  sudo dpkg -i /tmp/cuda-keyring.deb
  sudo apt-get update -y
  sudo apt-get install -y cuda-toolkit-12-8
fi
if ! command -v uv >/dev/null; then
  echo "-- uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
if [ ! -d ~/ZONOS3-Mini ]; then
  git clone --recurse-submodules https://github.com/Zyphra/ZONOS3-Mini.git ~/ZONOS3-Mini
fi
cd ~/ZONOS3-Mini
git pull --ff-only || true
git submodule update --init --recursive
export CUDA_HOME=/usr/local/cuda-12.8
uv sync --locked --all-packages
echo "-- installed. Start it with: .\setup\08-voice.ps1 -Engine zonos -Start"
'@
$linux = $linux -replace "`r", ''
$linux | wsl.exe -d $Distro -- bash -s
if ($LASTEXITCODE) { throw "the WSL install stopped (exit $LASTEXITCODE); see the lines above" }
Step 'Done'
Write-Host 'Next: .\setup\08-voice.ps1 -Engine zonos -Start   (leave it running), then dub from the Studio.' -ForegroundColor Green
