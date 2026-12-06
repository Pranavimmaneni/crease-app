"""Make an admin account (PRD, "Users": admins come from this script, never from sign-up).

Run from the repo root:
    api/.venv/Scripts/python.exe api/scripts/create_admin.py              uses ADMIN_EMAIL from .env
    api/.venv/Scripts/python.exe api/scripts/create_admin.py --email someone@example.com
    api/.venv/Scripts/python.exe api/scripts/create_admin.py --target crease-v2 --email someone@example.com

It asks for the password twice and never prints it. If the account already exists, it becomes an admin
and gets the new password; its old sessions end. It connects as the owner (DATABASE_URL_ADMIN), because
the API role cannot change a user's role.

--target main (default): DATABASE_URL_ADMIN. --target crease-v2: DATABASE_URL_ADMIN_V2 (owner on the Neon branch
crease-v2), after the same host check as db/w12_neon.py: it must be the host of DATABASE_URL_APP and not the host of
DATABASE_URL_ADMIN. The check runs before the password is asked. No URL and no password is printed or written.
"""
import argparse
import getpass
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import accounts  # noqa: E402
from app.config import settings  # noqa: E402


def connection_url(env: dict, target: str) -> str:
    """The owner URL for the target. Exits with a message (never the URL) when it is missing or fails the check."""
    if target == "main":
        url = env.get("DATABASE_URL_ADMIN") or ""
        if not url:
            sys.exit("DATABASE_URL_ADMIN is not set in .env. Nothing changed.")
        return url
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "db"))
    import w12_neon  # the crease-v2 host check of W-12

    return w12_neon.target(env, "migrate")


def read_password(from_stdin: bool) -> str:
    if from_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("New password: ")
        if getpass.getpass("Same password again: ") != password:
            sys.exit("The two passwords are different. Nothing changed.")
    problem = accounts.password_problem(password)
    if problem:
        sys.exit(f"{problem} Nothing changed.")
    return password


def set_password(conn: psycopg.Connection, email: str, password: str, make_admin: bool) -> str:
    """Create or update the account. Returns 'created', 'updated' or 'missing'."""
    hashed = accounts.hash_password(password)
    with conn.transaction():
        row = conn.execute("SELECT user_id FROM users WHERE email = %(email)s", {"email": email}).fetchone()
        if row is None:
            if not make_admin:
                return "missing"
            conn.execute("INSERT INTO users (email, password_hash, role) VALUES (%(email)s, %(hash)s, 'admin')",
                         {"email": email, "hash": hashed})
            return "created"
        conn.execute(
            "UPDATE users SET password_hash = %(hash)s, role = CASE WHEN %(admin)s THEN 'admin' ELSE role END "
            "WHERE user_id = %(id)s",
            {"hash": hashed, "admin": make_admin, "id": row[0]},
        )
        conn.execute("DELETE FROM sessions WHERE user_id = %(id)s", {"id": row[0]})
        return "updated"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", default=settings().get("ADMIN_EMAIL"))
    parser.add_argument("--password-stdin", action="store_true", help="read the password from one line of stdin")
    parser.add_argument("--target", choices=["main", "crease-v2"], default="main",
                        help="database: main (DATABASE_URL_ADMIN) or the Neon branch crease-v2 (DATABASE_URL_ADMIN_V2)")
    args = parser.parse_args()
    email = accounts.clean_email(args.email or "")
    if email is None:
        sys.exit("Give a valid --email or set ADMIN_EMAIL in .env.")
    url = connection_url(settings(), args.target)
    password = read_password(args.password_stdin)
    with psycopg.connect(url) as conn:
        outcome = set_password(conn, email, password, make_admin=True)
    print(f"Admin {email} on {args.target}: {outcome}. Sign in at /signin, then open /admin.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
