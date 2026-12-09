<#
.SYNOPSIS
  Adds a 720p version of LTX-2.5 "Quality 5 s" to the engine: same model, same
  steps and sound, rendered at 1280x704 instead of 1920x1088.
.DESCRIPTION
  2.3x fewer pixels in the slow 1080p refine stage, so it fits far better in
  32 GB RAM. Writes one entry ("ltx25_s6_cq_720") into Kinoloom's user model
  registry, tool\video_models_user.json, which exists for exactly this. A
  backup of that file is kept next to it. Safe to run again.
  Restart the engine (close start.bat, start it again) afterwards so it loads
  the new entry. config\settings.toml then uses it via video_family.
.EXAMPLE
  .\setup\06-ltx-720p.ps1
#>
[CmdletBinding()]
param([string]$EngineRoot = 'E:\Kinoloom')
$ErrorActionPreference = 'Stop'
$reg = Join-Path $EngineRoot 'tool\video_models_user.json'
if (-not (Test-Path $reg)) { throw "not found: $reg" }
Copy-Item $reg "$reg.bak-kino" -Force

$py = @'
import json, sys
path = sys.argv[1]
doc = json.load(open(path, encoding="utf-8"))
models = doc.setdefault("models", {})
src = models.get("ltx25_s6_cq")
if src is None:
    sys.exit("ltx25_s6_cq not in the registry; is this Kinoloom?")
e = json.loads(json.dumps(src))
e["id"] = "ltx25_s6_cq_720"
e["display_name"] = "LTX 2.5 - QUALITY 5s at 720p (1280x704, same steps and audio)"
e["catalog"] = {"group": "ltx25", "label": "Quality 5 s - 720p",
                "detail": "1280x704 - faster, lighter on RAM", "rank": 11}
e.setdefault("defaults", {}).update({"width": 1280, "height": 704})
rl = e.setdefault("resolution_limits", {})
rl["native"] = ["1280x704"]
e["note"] = "Added by cinematic-videos setup\\06-ltx-720p.ps1: ltx25_s6_cq at 1280x704 for 32 GB RAM."
models["ltx25_s6_cq_720"] = e
json.dump(doc, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=True)
print("ltx25_s6_cq_720 written")
'@
$tmp = Join-Path $env:TEMP 'kino_add_720.py'
[IO.File]::WriteAllText($tmp, $py, (New-Object Text.UTF8Encoding $false))
python -I $tmp $reg
if ($LASTEXITCODE) { Copy-Item "$reg.bak-kino" $reg -Force; throw 'failed; registry restored from backup' }
Remove-Item $tmp -Force
Write-Host 'Done. Restart the engine (close start.bat, start it again) to load it.' -ForegroundColor Green
