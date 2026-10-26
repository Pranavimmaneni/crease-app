# Crease

Men's T20 cricket stats as a mobile-first web app (PWA), with a plain-English "Ask" box.
Rutgers class project, Fall 2026. Owner: Pranav Immaneni.

What to build: `docs/PRD.md`. Look and layout: `docs/design.md` and `docs/mockups/`. Database: `db/schema.sql` and `docs/DATA_DICTIONARY.md`.

## Folders
| Folder | What it holds |
| --- | --- |
| `api/` | FastAPI app (Python 3.12) |
| `web/` | React + Vite + TypeScript app |
| `db/` | Schema, roles, views, checks and the loader |
| `eval/` | Ask eval questions (M4) |
| `docs/` | PRD, design, data dictionary, mockups |

The data is not in this repo. It sits next to it in `../crease-data/master/` (`csv/` and `parquet/`).

## Set up (Windows, Git Bash)
1. Copy `.env.example` to `.env` and fill in the Neon strings (direct host, not `-pooler`).
2. Python: `uv venv --python 3.12 api/.venv` then `uv pip install --python api/.venv/Scripts/python.exe -r api/requirements-dev.txt`.
3. Web: `cd web && npm install`.

## Commands
| Task | Command |
| --- | --- |
| Check the views on the Parquet files (no Postgres) | `api/.venv/Scripts/python.exe db/verify_duckdb.py` |
| Load the database (all steps) | `api/.venv/Scripts/python.exe db/load.py` |
| Rebuild the views and re-run checks | `api/.venv/Scripts/python.exe db/load.py views checks report` |
| API | `cd api && .venv/Scripts/python.exe -m uvicorn app.main:app --reload` |
| API tests | `cd api && .venv/Scripts/python.exe -m pytest` |
| Web | `cd web && npm run dev` |

`db/load.py` runs `schema.sql`, `schema_additions.sql`, `roles.sql`, the CSV load (`load.sql`), `views.sql` and `checks.sql` in that order. Then it checks the test fixtures, the login roles and the database size. It stops without changes if the schema or data is already there.
