# Crease live site: API on Azure Container Apps, web on Vercel (10 Dec 2026)

Browser → Vercel (web/, free Hobby) → `web/api/origin-proxy.js` adds `x-origin-secret` + `x-real-ip` →
Azure Container App `crease-api` (Azure for Students, canadacentral, express environment `crease-api-env`,
1 CPU, 2 GiB, 1 replica min and max) → Neon `crease-v2` (app tables) + data v3 inside the image (DuckDB + text index).

Since image v3.2 (10 Dec) the stat pages read the DuckDB warehouse too (`api/app/stats/duck.py`); Neon holds only the app tables that the app uses. To go back: `PAGES_BACKEND=postgres` on the app, or image v3.1.

API address: https://crease-api.grayrock-2b4900cd.canadacentral.azurecontainerapps.io
Without the origin secret every /api path gives 403; /api/health and /api/ready stay open.

## Files (this folder)
| File | What it does |
|---|---|
| Dockerfile | python:3.12-slim, api + data v3 at /srv/crease, uvicorn on 8080, env for the image (no secrets) |
| make_context.ps1 | makes `%LOCALAPPDATA%\crease\cloudrun_build` (data v3 with SHA-256 check, text index, api) |
| deploy_azure.ps1 | copies the api code to the build folder, docker build + push, creates or updates the app, health check |
| set_secrets_azure.ps1 | asks for the 5 secrets with hidden input, adds them as app secrets, waits for /api/ready |
| finish_azure.ps1 | tests (quota lines) → deploy_azure (image v3.1) → set_secrets_azure, in one command |
| host_tests.ps1 | GET-only tests of the live site after Vercel (`-Site https://<project>.vercel.app`) |

Azure for Students limits: no ACR Tasks (build on this PC with Docker Desktop), only 1 Container Apps environment,
allowed regions westus, northcentralus, norwayeast, canadacentral, belgiumcentral. Express environments do not allow a
managed identity: the app pulls from the registry with the registry admin user (password kept as an app secret).

## Order
1. `powershell -ExecutionPolicy Bypass -File "deploy\gcr\finish_azure.ps1"` (Pranav types the 5 secrets:
   DATABASE_URL_APP and DATABASE_URL_ASK = crease-v2 direct, not pooler; ANTHROPIC_API_KEY; ORIGIN_SECRET; VISITOR_SALT).
2. Vercel: Add New → Project → import GitHub `Pranavimmaneni/crease-app` → Root Directory `web` → Environment
   Variables (Production): `CREASE_API_ORIGIN` = the API address above (no path), `ORIGIN_SECRET` = the same value
   as on Azure → Deploy. Branch master (451cce9 has web/api/origin-proxy.js and web/vercel.json).
3. `powershell -ExecutionPolicy Bypass -File "deploy\gcr\host_tests.ps1" -Site https://<project>.vercel.app`
4. Admin page (live site, signed in as admin): quotas for role user Ask 5, game plan 1, auction assistant 1;
   daily cap $10; switches on: agent_gameplan_analyst, agent_auction_assistant.
5. Full demo run; then the live link on Canvas ("0 - Working Application Link") and on the last slide.

## Notes
- RUNCACHE_DIR and FANTASY_CACHE_DIR are in /tmp: saved plans stay while the replica runs, not after a restart.
  Saved Ask answers are in Postgres (ask_cache) and stay.
- Data updates: the data is inside the image. A new data version = make_context + deploy_azure (new tag).
  Plan B after the demo: Azure Files share for data, then the daily W-50 job can update it without a rebuild.
- Cost: 1 CPU / 2 GiB always on, at most about $2.6 a day (consumption rates, less when idle) of the $100 student credit. Scale to 0 after the course:
  `az containerapp update -n crease-api -g crease-rg --min-replicas 0`.
