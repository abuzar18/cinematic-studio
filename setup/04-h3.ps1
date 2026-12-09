<#
.SYNOPSIS
  Adds MiniMax H3 (3rd on the Nov 2026 blind-vote board, native stereo audio) for
  hero shots. Downloads the 5 files of the recommended Singularity tiers (~34 GB),
  checks each against Kinoloom's SHA-256, registers them, and turns H3 on for
  hero shots in config\settings.toml.
.DESCRIPTION
  LICENCE (MiniMax H3 Community License, Section I.5 and Exhibit A):
    - No use in the European Union, the United Kingdom, South Korea or the USA.
    - Commercial use and monetized videos are allowed elsewhere (separate deal
      needed above US$20M yearly revenue).
    - You must clearly disclose that published content is AI-generated.
  Read it: https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE

  Downloads resume if interrupted: just run the script again.
.EXAMPLE
  .\setup\04-h3.ps1
  .\setup\04-h3.ps1 -AcceptLicence     # you have read it and it allows your country
#>
[CmdletBinding()]
param(
    [string]$EngineRoot = 'E:\Kinoloom',
    [switch]$AcceptLicence
)
$ErrorActionPreference = 'Stop'

$files = @(
    @{ repo = 'koongrizzly/MiniMax_H3_int4_W4A8_ConvRot_Pruned'; src = 'text_encoders/qwen3vl_32b_minimax_h3-w4a8_convrot.safetensors'
       dst = 'models\text_encoders\qwen3vl_32b_minimax_h3-w4a8_convrot.safetensors'; size = 15697532972
       sha = '808e3b351e71e3dd2444e2cdd6accc701e5b40254ede13d481936e6332c7a0e2' },
    @{ repo = 'Comfy-Org/MiniMax-H3'; src = 'vae/minimax_h3_video_vae_fp16.safetensors'
       dst = 'models\vae\minimax_h3_video_vae_fp16.safetensors'; size = 5207808496
       sha = '7c1f131492e7eddacaac9069a61b81bdd39de5cc96561e677c5eab1cdce5e522' },
    @{ repo = 'Comfy-Org/MiniMax-H3'; src = 'vae/minimax_h3_audio_vae_fp32.safetensors'
       dst = 'models\vae\minimax_h3_audio_vae_fp32.safetensors'; size = 605254808
       sha = '8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48' },
    @{ repo = 'WarmBloodAban/Minimax-h3_Singularity'; src = 'Minimax-h3_Singularity_ref2va_v1.3_Pruned_w4a8.safetensors'
       dst = 'models\diffusion_models\Minimax-h3_Singularity_ref2va_v1.3_Pruned_w4a8.safetensors'; size = 11767930768
       sha = '2a319b6fafbd646c123ac12a28b1908c7468b148a8c03164172b2f72370264ec' },
    @{ repo = 'LBH-123-AI/Minimax_h3_latent_Upscaler'; src = 'minimax_h3_latent_upscaler_3d_conv_v1/minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors'
       dst = 'models\latent_upscale_models\minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors'; size = 690592992
       sha = '4f57821f5837f32f7142b67d815606dbd7550f194e5c769f7d6c3f83b146a5e6' }
)
$HeroTier = 'minimax_h3_singularity32'

# ---- licence gate ---------------------------------------------------------
if (-not $AcceptLicence) {
    Write-Host ''
    Write-Host 'MiniMax H3 Community License, in short:' -ForegroundColor Yellow
    Write-Host '  - NOT allowed in the EU, the UK, South Korea or the USA.'
    Write-Host '  - Monetized videos OK elsewhere; label published videos as AI-generated.'
    Write-Host '  - Full text: https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE'
    $a = Read-Host 'Have you read it, and does it allow use where you live? Type yes to continue'
    if ("$a".Trim() -notin 'yes', 'y') { Write-Host 'Stopped. Nothing downloaded. Run .\setup\04-h3.ps1 again any time.'; exit 1 }
}

# PowerShell 5.1's Measure-Object can't sum hashtable keys, so add them up by hand
[int64]$need = 0
foreach ($f in $files) { if (-not (Test-Path (Join-Path $EngineRoot $f.dst))) { $need += [int64]$f.size } }
$drive = (Split-Path -Qualifier $EngineRoot).TrimEnd(':')
$free = (Get-PSDrive $drive).Free
if ($need -and $free -lt $need + 10GB) { throw ("need {0:N0} GB free on ${drive}:, have {1:N0} GB" -f (($need + 10GB) / 1GB), ($free / 1GB)) }

# ---- download + verify ----------------------------------------------------
$i = 0
foreach ($f in $files) {
    $i++
    $dst = Join-Path $EngineRoot $f.dst
    $part = "$dst.part"
    $name = Split-Path $dst -Leaf
    New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null
    if ((Test-Path $dst) -and (Get-Item $dst).Length -eq $f.size) {
        Write-Host "[$i/5] $name already there" -ForegroundColor Green
        continue
    }
    $url = "https://huggingface.co/$($f.repo)/resolve/main/$($f.src)"
    Write-Host ("[{0}/5] {1}  ({2:N1} GB)" -f $i, $name, ($f.size / 1GB)) -ForegroundColor Cyan
    # -C - resumes a partial file; retries cover dropped connections.
    # With HF_TOKEN set, Hugging Face gives authenticated (faster, less throttled) downloads.
    $auth = @()
    if ($env:HF_TOKEN) { $auth = @('-H', "Authorization: Bearer $($env:HF_TOKEN)") }
    & curl.exe -fL -C - --retry 10 --retry-delay 15 --retry-all-errors --connect-timeout 30 --progress-bar @auth -o $part $url
    if ($LASTEXITCODE) { throw "download of $name failed (curl $LASTEXITCODE). Run the script again to resume." }
    if ((Get-Item $part).Length -ne $f.size) { throw "$name has the wrong size. Delete $part and run again." }
    Write-Host '      checking SHA-256 (a minute or two)...'
    $hash = (Get-FileHash $part -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne $f.sha) { Remove-Item $part -Force; throw "$name failed the SHA-256 check and was deleted. Run again." }
    Move-Item $part $dst -Force
    Write-Host '      ok' -ForegroundColor Green
}

# ---- register with the engine -----------------------------------------------
$enginePy = "$EngineRoot\tool\.venv\Scripts\python.exe"
if (Test-Path $enginePy) {
    Push-Location $EngineRoot
    try {
        & $enginePy install\install_components.py --components h3 --yes
        if ($LASTEXITCODE) { Write-Host 'The engine reported a problem with the H3 part (see above). Run again.' -ForegroundColor Yellow }
    } finally { Pop-Location }
} else {
    Write-Host 'Engine not installed yet: run .\setup.ps1 first; it registers H3 at the end.' -ForegroundColor Yellow
}

# ---- turn H3 on for hero shots ----------------------------------------------
$repo = Split-Path $PSScriptRoot -Parent
$toml = Join-Path $repo 'config\settings.toml'
if (-not (Test-Path $toml)) { Copy-Item (Join-Path $repo 'config\settings.example.toml') $toml }
$text = Get-Content $toml -Raw
$new = [regex]::Replace($text, '(?m)^hero\s*=\s*"[^"]*"', "hero = `"$HeroTier`"")
if ($new -ne $text) {
    [IO.File]::WriteAllText($toml, $new, (New-Object Text.UTF8Encoding $false))
    Write-Host "Hero shots now render on MiniMax H3 ($HeroTier). Other shots stay on LTX-2.5." -ForegroundColor Green
} elseif ($text -match "hero\s*=\s*`"$HeroTier`"") {
    Write-Host 'Hero shots already set to H3.'
} else {
    Write-Host "Add this under [film.video_models] in config\settings.toml:  hero = `"$HeroTier`"" -ForegroundColor Yellow
}
exit 0
