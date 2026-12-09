# Deploy (9 Dec 2026)

Production: Vercel (web, `web/`) → `/api/*` → Vercel function `web/api/origin-proxy.js` → Render (API, `api/`)
→ Neon branch `crease-v2` (app database) + data files from R2 (Cloudflare Worker `deploy/r2/worker.js`).
Models: Sonnet 5.5, Haiku 5.5 router, Haiku ladder off, `LLM_REPLAY=off`. Branch: `master`.

## Data files (R2)

- Bucket `crease-data`; Worker `crease-data` with the R2 binding `DATA` and 2 secrets `READ_TOKEN`, `WRITE_TOKEN`.
- Upload from the PC: `python deploy/r2/upload_data.py --worker https://<worker> --version v4 --activate`
  (token: user variable `CREASE_R2_WRITE_TOKEN`). `--check` compares the CURRENT version with this PC.
- The API reads `CREASE_DATA_URL=https://<worker>/data/` with `CREASE_DATA_TOKEN` = the read token
  (`api/scripts/fetch_data.py`, SHA-256 per file). A named version stays at `https://<worker>/v/<name>/`.

## Render (service `crease-api`)

Standard 2 GB, disk 2 GB at `/var/data`. Start command and the full variable list: `render.yaml`.
Secrets (typed in the dashboard only): `DATABASE_URL_APP`, `DATABASE_URL_ASK` (crease-v2, direct hosts),
`VISITOR_SALT`, `ANTHROPIC_API_KEY`, `CREASE_DATA_URL`, `CREASE_DATA_TOKEN`, `ORIGIN_SECRET`.
Plain values in `render.yaml` include `ORIGIN_ONLY=on` (only requests with the origin secret reach `/api`; a
direct call to the Render host gets 403; `/api/health` and `/api/ready` stay open; the API docs are off) and
`SQUADS_MAPPED_CSV` (the squads file from R2, for fantasy and the player plan).
`DATA_VERSION` is not set (the version comes from the data file, so each daily version gets new cache keys).
Auto-deploy: "After CI Checks Pass" (from the end of the 9 Dec deploy).

## Vercel (project root `web/`, production branch `master`)

Variables: `CREASE_API_ORIGIN` (the Render address, no path) and `ORIGIN_SECRET` (same value as on Render).
`vercel.json` sends `/api/*` to the function, which adds `x-origin-secret` and Vercel's own `x-real-ip`.

## Daily data (W-50)

Task Scheduler task "Crease daily data (W-50)", 06:00: `crease-data/phase2/kit/22_daily_job.py`
(Cricsheet 2-day zip → add-only build vN+1 → R2 upload + activate → Render deploy hook → `collab/status/DATA.md`).
User variables: `CREASE_R2_WORKER`, `CREASE_R2_WRITE_TOKEN`, `CREASE_RENDER_DEPLOY_HOOK`.

## Roll back

Render: Events → the previous deploy → Rollback. Vercel: Deployments → the previous one → Promote.
Data: `PUT /current` with the previous version name (WRITE_TOKEN), then a Render restart.
