"""Run a command with the local database, no model and no keys. Nothing here can reach Neon; only --record can
reach a paid model.

    api/.venv/Scripts/python.exe api/scripts/local_env.py serve        the API on port 8000
    api/.venv/Scripts/python.exe api/scripts/local_env.py serve --replay   the same, model turns from recordings only
                                     (LLM_REPLAY=replay: no model, $0; a missing recording is an error, never a model
                                     call; REPLAY_DELAY_S and LLM_REPLAY_DIR from the environment are kept)
    api/.venv/Scripts/python.exe api/scripts/local_env.py serve --replay --load   load test (W-37): recordings from
                                     scripts/make_replay_fixtures.py, REPLAY_DELAY_S=60, an empty run cache
    api/.venv/Scripts/python.exe api/scripts/local_env.py serve --record   PAID (8 Dec, Pranav's yes): the local
                                     database and the real Anthropic model; the key comes from .env (never printed);
                                     each model turn is also saved as a replay recording (LLM_REPLAY=record). The app's
                                     daily spend cap applies
    api/.venv/Scripts/python.exe api/scripts/local_env.py test [args]  all tests
Make the local database first: db/local_db.py.
"""
import os
import sys
from pathlib import Path

HOST = "127.0.0.1:5418/crease"
LOCAL = {
    "DATABASE_URL_APP": f"postgresql://crease_api@{HOST}",
    "DATABASE_URL_ASK": f"postgresql://crease_ask@{HOST}",
    "DATABASE_URL_ADMIN": f"postgresql://postgres@{HOST}",
    "ASK_DATABASE_URL": "", "WAREHOUSE_URL": "", "WAREHOUSE_BACKEND": "duckdb",
    "MODEL_PROVIDER": "OFF", "GEMINI_API_KEY": "", "ANTHROPIC_API_KEY": "", "VISITOR_SALT": "local-only",
    "EMAIL_DOMAIN_CHECK": "off",  # the local server and the e2e tests sign up with addresses at crease.test
}


def main() -> int:
    os.environ.update(LOCAL)  # an environment variable wins over .env, also when it is empty (app/config.py)
    for key in ("TEST_MODEL_PROVIDER", "RUN_LIVE"):
        os.environ.pop(key, None)
    f2 = Path(os.environ.get("LOCALAPPDATA", "")) / "crease" / "rag_lean_f2"
    if f2.exists():
        os.environ["RAG_INDEX_DIR"] = str(f2)
    api = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(api))
    os.chdir(api)
    if sys.argv[1:2] == ["serve"]:
        import uvicorn

        if "--replay" in sys.argv[2:]:
            os.environ["LLM_REPLAY"] = "replay"
        elif "--record" in sys.argv[2:]:  # the key from .env; the database URLs stay local (set above)
            for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
                os.environ.pop(key, None)
            os.environ["MODEL_PROVIDER"] = "ANTHROPIC"
            os.environ["LLM_REPLAY"] = "record"
        if "--load" in sys.argv[2:]:  # W-37: the fake-model load recordings, a 60 s wait per turn, a new run cache
            import tempfile

            os.environ["LLM_REPLAY"] = "replay"
            os.environ["LLM_REPLAY_DIR"] = str(Path(os.environ.get("LOCALAPPDATA", "")) / "crease" / "replay_load")
            os.environ.setdefault("REPLAY_DELAY_S", "60")
            os.environ["RUNCACHE_DIR"] = tempfile.mkdtemp(prefix="crease-runcache-load-")
        uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
        return 0
    if sys.argv[1:2] == ["test"]:
        import pytest
        return int(pytest.main(["-q", "-p", "no:cacheprovider", *sys.argv[2:]]))
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
