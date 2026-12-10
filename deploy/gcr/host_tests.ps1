# Host tests for the live site (GET only, $0, no sign-in). Run after Vercel is deployed:
#   powershell -ExecutionPolicy Bypass -File "deploy\gcr\host_tests.ps1" -Site https://<your-project>.vercel.app
# Log: host_tests_log.txt. Every line is PASS or FAIL; the last line counts them.
param([Parameter(Mandatory = $true)][string]$Site)
$Site = $Site.TrimEnd("/")
$api = "https://crease-api.grayrock-2b4900cd.canadacentral.azurecontainerapps.io"
$log = Join-Path $PSScriptRoot "host_tests_log.txt"
Set-Content -Path $log -Value "" -Encoding utf8
$pass = 0; $fail = 0
function Check($name, $url, $want, $hdr = @{}) {
  $t0 = Get-Date
  try { $r = Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 60 -Headers $hdr; $code = [int]$r.StatusCode; $len = $r.RawContentLength }
  catch { $code = [int]$_.Exception.Response.StatusCode.value__; $len = 0 }
  $ms = [int]((Get-Date) - $t0).TotalMilliseconds
  $ok = ($code -eq $want)
  if ($ok) { $script:pass++ } else { $script:fail++ }
  $l = "{0} {1,-34} HTTP {2} (want {3}) {4} ms {5} bytes" -f ($(if ($ok) { "PASS" } else { "FAIL" })), $name, $code, $want, $ms, $len
  Write-Host $l; Add-Content -Path $log -Value $l -Encoding utf8
}
Check "web: home page"            "$Site/"                  200
Check "web: deep link (SPA)"      "$Site/auction"           200
Check "web: manifest"             "$Site/manifest.webmanifest" 200
Check "proxy: /api/health"        "$Site/api/health"        200
Check "proxy: /api/ready (DB+data)" "$Site/api/ready"       200
Check "proxy: /api/home"          "$Site/api/home"          200
Check "proxy: /api/about"         "$Site/api/about"         200
Check "proxy: /api/fixtures"      "$Site/api/fixtures"      200
Check "proxy: /api/venues"        "$Site/api/venues"        200
Check "proxy: /api/auth/me"       "$Site/api/auth/me"       200
Check "proxy: forged secret dropped" "$Site/api/about"      200 @{ "x-origin-secret" = "wrong" }
Check "azure direct: gate 403"    "$api/api/about"          403
Check "azure direct: health open" "$api/api/health"         200
$l = "RESULT: $pass PASS, $fail FAIL"; Write-Host $l; Add-Content -Path $log -Value $l -Encoding utf8
if ($fail -gt 0) { exit 1 } else { exit 0 }
