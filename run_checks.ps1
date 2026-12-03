# One command for all safe checks: no model call, no live database, no secrets read by the tests.
# The database addresses point to nowhere for this run (an environment variable wins over .env), because some tests
# write to the live database (test_ask_api.py) or open a transaction there. Those files are left out on purpose.
# Usage (repo root): powershell -ExecutionPolicy Bypass -File run_checks.ps1
$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
foreach ($n in 'DATABASE_URL_APP','DATABASE_URL_ASK','DATABASE_URL_ADMIN','ASK_DATABASE_URL','WAREHOUSE_URL') { Set-Item "env:$n" 'host=127.0.0.1 port=9 dbname=none user=none connect_timeout=1' }
$env:MODEL_PROVIDER = 'OFF'; $env:GEMINI_API_KEY = ' '; $env:ANTHROPIC_API_KEY = ' '
Remove-Item env:TEST_MODEL_PROVIDER, env:RUN_LIVE -ErrorAction SilentlyContinue
$failed = @()
Push-Location "$root\api"
& .venv\Scripts\python.exe -m pytest -q -p no:cacheprovider `
  tests/test_sqlguard.py tests/test_sqlcheck.py tests/test_stats_tools.py tests/test_stats_agent.py `
  tests/test_llm_adapter.py tests/test_gate_30.py tests/test_run_gate.py tests/test_lean_index.py `
  tests/test_templates_v2.py tests/test_text_agent.py tests/test_gameplan.py tests/test_auction.py `
  tests/test_auction_backtest.py `
  --deselect tests/test_gameplan.py::test_gameplan_endpoint_needs_sign_in `
  --deselect tests/test_gameplan.py::test_gameplan_endpoint_streams_inputs_then_a_checked_plan `
  --deselect tests/test_gameplan.py::test_gameplan_without_a_model_streams_the_rules_plan_and_keeps_the_quota `
  --deselect tests/test_auction.py::test_state_endpoint_hides_unreviewed_plans
if ($LASTEXITCODE) { $failed += 'api tests' }
Pop-Location
npm --prefix "$root\web" run test:engine
if ($LASTEXITCODE) { $failed += 'engine tests' }
npm --prefix "$root\web" run build
if ($LASTEXITCODE) { $failed += 'web build' }
if ($failed) { "FAILED: $($failed -join ', ')"; exit 1 }
'ALL CHECKS PASSED (live-database tests not run)'
