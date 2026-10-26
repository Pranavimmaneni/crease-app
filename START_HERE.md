# Start here

## 1. One-time setup (about 15 minutes)
1. Open a terminal in this folder (`Downloads\crease-app`).
2. Run `git init`.
3. Copy `.env.example` to `.env`. Fill in the Neon owner string (direct host) now. Add the others when a milestone asks.
4. Start Claude Code in this folder: `claude`.

## 2. Paste this as your first message to Claude Code

```
Read CLAUDE.md, docs/PRD.md and docs/design.md, and look at the images in docs/mockups/.
Then do milestone M1 only:
1. Scaffold the repo layout from CLAUDE.md, with .gitignore, README.md and empty api/ and web/ apps.
2. Write db/views.sql with the 6 materialized views from the PRD, plus their indexes and GRANT SELECT to ask_reader.
   Also seed the bowling-group map and show it to me.
3. Write db/schema_additions.sql and db/roles.sql (PRD "Schema additions"), and db/checks.sql with the 13 checks in docs/checks.csv.
4. Before you touch Neon, verify the views on the Parquet files in ../crease-data/master/parquet with DuckDB.
   Show me every test fixture from docs/PRD.md next to your result.
5. Give me the exact commands to load Neon, in order. Wait for my OK before you run them. Then report the database size.
Stop after M1 and report: what works, what failed, and the next step.
```

## 3. After each milestone
- Check the report. Say "go M2", "go M3" and so on.
- Claude Code stops before schema changes, paid services, deploys and deletes.

## What you need to have ready
| Item | When | Where to get it |
| --- | --- | --- |
| Neon connection string (owner role) | M1 | neon.tech → project → Connection details |
| Gemini API key | M4 | aistudio.google.com → Get API key |
| Render account | M6 | render.com |
| Vercel account | M6 | vercel.com |
| GitHub repo (private is fine) | M6 | github.com → New repository |
