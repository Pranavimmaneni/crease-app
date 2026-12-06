"""create_admin.py --target: main uses DATABASE_URL_ADMIN; crease-v2 uses DATABASE_URL_ADMIN_V2 only after the W-12
host check. No connection is made here, and no URL is printed."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from create_admin import connection_url  # noqa: E402

MAIN = "postgresql://owner:secret-main@ep-main.example.neon.tech/crease"
V2 = "postgresql://owner:secret-v2@ep-branch.example.neon.tech/crease"
APP = "postgresql://crease_api:secret-app@ep-branch.example.neon.tech/crease"


def test_main_uses_admin_url():
    assert connection_url({"DATABASE_URL_ADMIN": MAIN}, "main") == MAIN


def test_main_missing_url_stops():
    with pytest.raises(SystemExit):
        connection_url({}, "main")


def test_crease_v2_uses_branch_owner_after_check(capsys):
    env = {"DATABASE_URL_ADMIN": MAIN, "DATABASE_URL_ADMIN_V2": V2, "DATABASE_URL_APP": APP}
    assert connection_url(env, "crease-v2") == V2
    out = capsys.readouterr().out
    assert "secret" not in out and "neon.tech" not in out


@pytest.mark.parametrize("env", [
    {"DATABASE_URL_ADMIN": MAIN, "DATABASE_URL_APP": APP},                         # no V2 URL
    {"DATABASE_URL_ADMIN": MAIN, "DATABASE_URL_ADMIN_V2": MAIN, "DATABASE_URL_APP": APP},  # V2 points to main
    {"DATABASE_URL_ADMIN": MAIN, "DATABASE_URL_ADMIN_V2": V2, "DATABASE_URL_APP": MAIN},  # app on main: cannot tell
    {"DATABASE_URL_ADMIN_V2": V2, "DATABASE_URL_APP": APP},                         # no main URL for the check
])
def test_crease_v2_refused(env, capsys):
    with pytest.raises(SystemExit) as e:
        connection_url(env, "crease-v2")
    assert "secret" not in str(e.value) and "neon.tech" not in str(e.value)
    assert "secret" not in capsys.readouterr().out
