# Deploy

Production (10 Dec 2026): Vercel (web, `web/`) -> `/api/*` -> Vercel function `web/api/origin-proxy.js`
-> Azure Container Apps `crease-api` (API, `api/`) -> Neon Postgres branch `crease-v2` (app tables).
The DuckDB warehouse and the text index are inside the API image.

- Build and deploy the API image, set its secrets, run the host tests: see `deploy/gcr/README.md`.
- Web: Vercel builds the `web/` folder of the `master` branch on each push.
- Only requests with the origin secret reach `/api`. A direct call to the API host gets 403;
  `/api/health` and `/api/ready` stay open.
- Roll back: Azure: activate the previous revision. Vercel: Deployments -> the previous one -> Promote.
