# Crease API to Azure Container Apps (Azure for Students). Run in PowerShell from any folder:
#   powershell -ExecutionPolicy Bypass -File "deploy\gcr\deploy_azure.ps1"
# It builds the image on this PC (Docker), pushes it to the registry, creates or updates the app, and tests /api/health.
# Log: deploy\gcr\deploy_log.txt (no secrets are printed). Secrets are added later in the Azure portal.
$ErrorActionPreference = "Continue"
$log  = Join-Path $PSScriptRoot "deploy_log.txt"
$ctx  = Join-Path $env:LOCALAPPDATA "crease\cloudrun_build"
$acr  = "caf2485937b4acr"; $rg = "crease-rg"; $envName = "crease-api-env"; $app = "crease-api"; $loc = "canadacentral"
$img  = "$acr.azurecr.io/crease-api:v3.4"   # v3.4: sign-up checks the email domain and the password. v3.3: admin Data health counts the warehouse. v3.2: stat pages read the DuckDB warehouse. v3.1: quota lines. Roll back: set an older tag here and run again
"" | Set-Content $log
function Log($m) { $line = "$(Get-Date -Format 'HH:mm:ss') $m"; Write-Host $line; Add-Content $log $line }
function Run($label, [scriptblock]$b) {
  Log "== $label"
  & $b 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $log -Append | Out-Host
  if ($LASTEXITCODE -ne 0) { Log "FAILED: $label (exit $LASTEXITCODE)"; exit 1 }
  Log "OK: $label"
}
if (-not (Test-Path (Join-Path $ctx "Dockerfile"))) { Log "FAILED: build folder missing; run deploy\gcr\make_context.ps1 first"; exit 1 }
# Copy the current api code into the build folder (the data stays as it is). /MIR keeps it in step with the repo.
robocopy (Join-Path $PSScriptRoot "..\..\api") "$ctx\api" /MIR /XD .venv tests __pycache__ .pytest_cache /XF *.pyc /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) { Log "FAILED: copy api code (robocopy $LASTEXITCODE)"; exit 1 }
Log "OK: api code copied to the build folder"
Run "subscription" { az account set --subscription "Azure for Students" }
Log "== docker engine"
$ok = $false
for ($i = 0; $i -lt 24; $i++) { docker info --format "{{.ServerVersion}}" *> $null; if ($LASTEXITCODE -eq 0) { $ok = $true; break }
  if ($i -eq 0) { $dd = "C:\Program Files\Docker\Docker\Docker Desktop.exe"; if (Test-Path $dd) { Start-Process $dd; Log "started Docker Desktop, waiting" } }
  Start-Sleep 5 }
if (-not $ok) { Log "FAILED: docker engine not running (open Docker Desktop and run again)"; exit 1 }
Log "OK: docker engine"
Run "docker build" { docker build --progress=plain -t $img $ctx }
Run "registry login" { az acr login --name $acr }
Run "docker push" { docker push $img }
az containerapp env show --name $envName --resource-group $rg --query name -o tsv *> $null
if ($LASTEXITCODE -ne 0) { Run "create environment" { az containerapp env create --name $envName --resource-group $rg --location $loc } }
else { Log "OK: environment exists" }
Run "registry admin login on (express environments cannot use a managed identity)" { az acr update --name $acr --admin-enabled true -o none }
$idType = az containerapp show --name $app --resource-group $rg --query identity.type -o tsv 2>$null
if ($LASTEXITCODE -eq 0 -and $idType -match "SystemAssigned") { Run "delete the broken app from the first try (it has a managed identity)" { az containerapp delete --name $app --resource-group $rg --yes } }
az containerapp show --name $app --resource-group $rg --query name -o tsv *> $null
if ($LASTEXITCODE -ne 0) {
  $cred = az acr credential show --name $acr --query "{u:username,p:passwords[0].value}" -o json | ConvertFrom-Json   # read from Azure; never printed
  Run "create app" { az containerapp create --registry-username $cred.u --registry-password $cred.p --name $app --resource-group $rg --environment $envName --image $img --registry-server "$acr.azurecr.io" --target-port 8080 --ingress external --cpu 1 --memory 2Gi --min-replicas 1 --max-replicas 1 --query properties.configuration.ingress.fqdn -o tsv }
} else {
  Run "update app" { az containerapp update --name $app --resource-group $rg --image $img --cpu 1 --memory 2Gi --min-replicas 1 --max-replicas 1 --query properties.configuration.ingress.fqdn -o tsv }
}
$fqdn = az containerapp show --name $app --resource-group $rg --query properties.configuration.ingress.fqdn -o tsv
Log "ADDRESS: https://$fqdn"
Log "== health check (waits up to 3 min for the first start)"
for ($i = 0; $i -lt 18; $i++) {
  try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 15 "https://$fqdn/api/health"; Log "HEALTH: HTTP $($r.StatusCode) $($r.Content)"; break }
  catch { Start-Sleep 10 } }
try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 15 "https://$fqdn/api/about" | Out-Null; Log "ORIGIN GATE: FAIL (an /api call without the secret was allowed)" }
catch { Log "ORIGIN GATE: $($_.Exception.Response.StatusCode.value__) (403 is correct)" }
Log "DONE"

exit 0
