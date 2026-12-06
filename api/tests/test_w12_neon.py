"""db/w12_neon.py (plan v3 W-12): the target check, and the three steps on the LOCAL database, rolled back."""
import sys
from pathlib import Path

import psycopg
import pytest

from app.config import settings

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "db"))
import w12_neon  # noqa: E402

V2 = "postgresql://owner:x@ep-branch.example.neon.tech/neondb"
MAIN = "postgresql://owner:x@ep-main.example.neon.tech/neondb"
APP_V2 = "postgresql://crease_api:y@ep-branch.example.neon.tech/neondb"


def test_target_check_picks_the_right_database():
    env = {"DATABASE_URL_ADMIN_V2": V2, "DATABASE_URL_ADMIN": MAIN, "DATABASE_URL_APP": APP_V2}
    assert w12_neon.target(env, "migrate") == V2
    assert w12_neon.target(env, "drop") == V2
    assert w12_neon.target(env, "revoke") == MAIN


@pytest.mark.parametrize("env, step", [
    ({"DATABASE_URL_ADMIN_V2": MAIN, "DATABASE_URL_ADMIN": MAIN, "DATABASE_URL_APP": APP_V2}, "drop"),  # v2 key on main
    ({"DATABASE_URL_ADMIN_V2": MAIN, "DATABASE_URL_ADMIN": MAIN, "DATABASE_URL_APP": APP_V2}, "migrate"),
    ({"DATABASE_URL_ADMIN_V2": V2, "DATABASE_URL_ADMIN": V2, "DATABASE_URL_APP": APP_V2}, "revoke"),  # main key on v2
    ({"DATABASE_URL_ADMIN_V2": V2, "DATABASE_URL_ADMIN": MAIN, "DATABASE_URL_APP": MAIN}, "drop"),  # app still on main
    ({"DATABASE_URL_ADMIN": MAIN, "DATABASE_URL_APP": APP_V2}, "drop"),  # no branch owner URL
    ({"DATABASE_URL_ADMIN_V2": V2, "DATABASE_URL_APP": APP_V2}, "drop"),  # no main URL: cannot check
])
def test_target_check_refuses(env, step, capsys):
    with pytest.raises(SystemExit) as e:
        w12_neon.target(env, step)
    assert "ep-" not in str(e.value) and "owner:x" not in str(e.value)  # never a URL in the message


@pytest.fixture
def owner():
    url = settings().get("DATABASE_URL_ADMIN") or ""
    if not url or "127.0.0.1" not in url:
        pytest.skip("local database only")
    conn = psycopg.connect(url)
    conn.execute("SELECT 1")  # outer transaction: every step below is rolled back
    try:
        yield conn
    finally:
        conn.rollback()
        conn.close()


def test_steps_on_the_local_database(owner, capsys):
    w12_neon.step_migrate(owner, execute=False)
    assert "invite_codes: yes" in capsys.readouterr().out
    w12_neon.step_drop(owner, execute=False)
    assert "views that use it: 0" in capsys.readouterr().out
    w12_neon.step_revoke(owner, execute=False)
    assert "ask_reader can SELECT commentary: yes" in capsys.readouterr().out
    w12_neon.step_revoke(owner, execute=True)
    out = capsys.readouterr().out
    assert "after: ask_reader can SELECT commentary: no" in out and "after: crease_app can SELECT commentary: no" in out
    w12_neon.step_drop(owner, execute=True)
    assert "commentary on crease-v2: gone" in capsys.readouterr().out
    w12_neon.step_drop(owner, execute=False)
    assert "not there" in capsys.readouterr().out
