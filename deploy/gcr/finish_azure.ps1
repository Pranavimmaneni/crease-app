# One command for the rest of the Azure part. Run in PowerShell from the crease-app folder:
#   powershell -ExecutionPolicy Bypass -File "deploy\gcr\finish_azure.ps1"
# 1. Tests for the quota lines (local test database only) (plan chat 5, rate limits). If a test fails, it stops: the live v3 API stays as it is.
# 2. Builds and pushes image v3.1 and updates the app (deploy_azure.ps1; settings and secrets stay).
# 3. Asks for the 5 secrets with hidden input (set_secrets_azure.ps1) and waits for /api/ready.
# Logs: finish_log.txt, deploy_log.txt, secrets_log.txt. No secret goes into a log.
$ErrorActionPreference = "Continue"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$log = Join-Path $PSScriptRoot "finish_log.txt"
function Log($m) { $l = "$(Get-Date -Format HH:mm:ss) $m"; Write-Host $l; Add-Content -Path $log -Value $l -Encoding utf8 }
Set-Content -Path $log -Value "" -Encoding utf8

Log "== 1. tests (quota lines) on the LOCAL test database only (local_env.py; never Neon)"
for ($i = 0; $i -lt 24; $i++) { docker info *> $null; if ($LASTEXITCODE -eq 0) { break }
  if ($i -eq 0) { $dd = "C:\Program Files\Docker\Docker\Docker Desktop.exe"; if (Test-Path $dd) { Start-Process $dd; Log "started Docker Desktop, waiting" } }
  Start-Sleep 5 }
docker start crease-local-pg *> $null
if ($LASTEXITCODE -ne 0) { Log "FAILED: local test database (docker container crease-local-pg) did not start. Open Docker Desktop and run again."; exit 1 }
Start-Sleep 4
Push-Location $root
& .\api\.venv\Scripts\python.exe api\scripts\local_env.py test tests/test_accounts.py tests/test_auction_chat.py 2>&1 |
  ForEach-Object { "$_" } | Tee-Object -FilePath $log -Append | Out-Host
$t = $LASTEXITCODE; Pop-Location
if ($t -ne 0) { Log "FAILED: tests (exit $t). Nothing deployed; the live API is still v3."; exit 1 }
Log "OK: tests"

Log "== 2. image v3.1 and app update"
& powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "deploy_azure.ps1")
if ($LASTEXITCODE -ne 0) { Log "FAILED: deploy (see deploy_log.txt)"; exit 1 }
Log "OK: deploy"

Log "== 3. secrets (hidden input)"
& powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "set_secrets_azure.ps1")
if ($LASTEXITCODE -ne 0) { Log "FAILED: secrets (see secrets_log.txt)"; exit 1 }
Log "OK: secrets"
Log "DONE"
