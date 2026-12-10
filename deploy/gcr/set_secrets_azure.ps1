# Asks Pranav for the 5 secrets (hidden input), puts them in Azure as Container App secrets,
# and links them to env vars. Secrets are never written to a file, the log or the screen.
$ErrorActionPreference = "Continue"   # Stop makes any az warning on stderr fatal in PowerShell 5.1
$rg = "crease-rg"; $app = "crease-api"
$url = "https://crease-api.grayrock-2b4900cd.canadacentral.azurecontainerapps.io"
$log = Join-Path $PSScriptRoot "secrets_log.txt"
function Redact($t) { $t = "$t"; foreach ($x in $script:plain) { if ($x) { $t = $t.Replace($x, "***") } }; $t }
function Log($m) { $l = "$(Get-Date -Format HH:mm:ss) $m"; Write-Host $l; Add-Content -Path $log -Value $l -Encoding utf8 }
Set-Content -Path $log -Value "" -Encoding utf8

# Call the CLI's own python directly: az.cmd breaks on '&' in Neon URLs.
$azcmd = (Get-Command az).Source
$py = Join-Path (Split-Path (Split-Path $azcmd)) "python.exe"
if (-not (Test-Path $py)) { Log "FAILED: cannot find the Azure CLI python at $py"; exit 1 }

$names = [ordered]@{
  "DATABASE_URL_APP"  = "database-url-app"
  "DATABASE_URL_ASK"  = "database-url-ask"
  "ANTHROPIC_API_KEY" = "anthropic-api-key"
  "ORIGIN_SECRET"     = "origin-secret"
  "VISITOR_SALT"      = "visitor-salt"
}
$pairs = @(); $refs = @(); $plain = @()
foreach ($k in $names.Keys) {
  $s = Read-Host -AsSecureString "Paste $k (hidden), then Enter"
  $v = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)).Trim()
  if (-not $v) { Log "FAILED: $k is empty"; exit 1 }
  if ($k -like "DATABASE_URL*" -and $v -notmatch '^postgres(ql)?://') { Log "FAILED: $k does not start with postgresql://"; exit 1 }
  if ($k -like "DATABASE_URL*" -and $v -match '-pooler\.') { Log "WARNING: $k is a pooler URL. The plan says direct (non-pooler)." }
  $plain += $v; $pairs += "$($names[$k])=$v"; $refs += "$k=secretref:$($names[$k])"
  Log "OK: got $k ($($v.Length) characters)"
}

Log "== set secrets"
$out = & $py -IBm azure.cli containerapp secret set --name $app --resource-group $rg --secrets @pairs -o none 2>&1
$code = $LASTEXITCODE
$out | ForEach-Object { Log (Redact $_) }
if ($code -ne 0) { Log "FAILED: set secrets (exit $code)"; exit 1 }
Log "OK: set secrets"
$pairs = $null

Log "== link env vars (makes a new revision)"
$out = & $py -IBm azure.cli containerapp update --name $app --resource-group $rg --set-env-vars @refs -o none 2>&1
$code = $LASTEXITCODE
$out | ForEach-Object { Log (Redact $_) }
if ($code -ne 0) { Log "FAILED: link env vars (exit $code)"; exit 1 }
Log "OK: link env vars"

$plain = $null
Log "== wait for the new revision"
for ($i = 0; $i -lt 36; $i++) {
  Start-Sleep 5
  try { $r = Invoke-WebRequest "$url/api/ready" -UseBasicParsing -TimeoutSec 10; Log "READY: HTTP $($r.StatusCode) $($r.Content)"; break }
  catch { $c = $_.Exception.Response.StatusCode.value__; if ($c) { Log "READY: HTTP $c (try $i)" } }
}
try { $h = Invoke-WebRequest "$url/api/health" -UseBasicParsing -TimeoutSec 10; Log "HEALTH: HTTP $($h.StatusCode) $($h.Content)" } catch { Log "HEALTH: failed" }
Log "DONE"

exit 0
