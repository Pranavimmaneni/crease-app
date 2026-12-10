# Make the Azure / Cloud Run build folder OUTSIDE git: %LOCALAPPDATA%\crease\cloudrun_build (deploy/gcr/README.md).
# Copies the API code (no .venv, tests or caches), data v3 (checked by SHA-256) and the lean text index. No secret.
# The Claude Code sessions run inside the Claude desktop app, so their %LOCALAPPDATA% files (text index, API copies)
# are in the app's private copy: %LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\crease. Both places are searched.
$ErrorActionPreference = "Stop"
$V3_SHA = "a03b1cc3259ab72c2efa1e57d5ed7c3a7e0047067f24c92215252460f9d5daa6"
$app   = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$data  = if ($env:CREASE_DATA_DIR) { $env:CREASE_DATA_DIR } else { Join-Path $HOME "Downloads\crease-data" }
$roots = @((Join-Path $env:LOCALAPPDATA "Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\crease"), (Join-Path $env:LOCALAPPDATA "crease"))
$rag = $null
foreach ($r in $roots) { foreach ($n in @("rag_lean_f2", "rag_lean")) { $p = Join-Path $r $n; if (-not $rag -and (Test-Path $p)) { $rag = $p } } }
if (-not $rag) { Write-Error "Text index not found. Looked for rag_lean_f2 and rag_lean under: $($roots -join '; ')" }
$wh = Join-Path $data "phase3\warehouse_v3\crease.duckdb"
$h = (Get-FileHash $wh -Algorithm SHA256).Hash.ToLower()
if ($h -ne $V3_SHA) { Write-Error "The warehouse is not data v3 (SHA-256 $h)." }
$out = Join-Path $env:LOCALAPPDATA "crease\cloudrun_build"
if (Test-Path $out) { Remove-Item $out -Recurse -Force }   # only this build folder (made by this script)
New-Item -ItemType Directory -Force -Path "$out\data\crease\warehouse","$out\data\crease\squads","$out\data\crease\auction" | Out-Null
Copy-Item (Join-Path $PSScriptRoot "Dockerfile") $out
Copy-Item (Join-Path $PSScriptRoot ".gcloudignore") $out
robocopy (Join-Path $app "api") "$out\api" /E /XD .venv tests __pycache__ .pytest_cache /XF *.pyc /NFL /NDL /NJH /NJS | Out-Null
Copy-Item $wh "$out\data\crease\warehouse\"
robocopy $rag "$out\data\crease\rag_lean_f2" /E /NFL /NDL /NJH /NJS | Out-Null
Copy-Item (Join-Path $data "phase2\out\collect_20261205\squads_upcoming_mapped.csv") "$out\data\crease\squads\"
$ragmb = [math]::Round(((Get-ChildItem "$out\data\crease\rag_lean_f2" -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 0)
$mb = [math]::Round(((Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 0)
Write-Host "Build folder: $out"
Write-Host "Text index from: $rag ($ragmb MB)"
Write-Host "Warehouse: data v3, SHA-256 checked"
Write-Host "Total size: $mb MB"
