"""Make an admin account (PRD, "Users": admins come from this script, never from sign-up).

Run from the repo root:
    api/.venv/Scripts/python.exe api/scripts/create_admin.py              uses ADMIN_EMAIL from .env
    api/.venv/Scripts/python.exe api/scripts/create_admin.py --email someone@example.com

It asks for the password twice and never prints it. If the account already exists, it becomes an admin
and gets the new password; its old sessions end. It connects as the owner (DATABASE_URL_ADMIN), because
the API role cannot change a user's role.
"""
import argparse
import getpass
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import accounts  # noqa: E402
from app.config import settings  # noqa: E402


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
    args = parser.parse_args()
    email = accounts.clean_email(args.email or "")
    if email is None:
        sys.exit("Give a valid --email or set ADMIN_EMAIL in .env.")
    password = read_password(args.password_stdin)
    with psycopg.connect(settings()["DATABASE_URL_ADMIN"]) as conn:
        outcome = set_password(conn, email, password, make_admin=True)
    print(f"Admin {email}: {outcome}. Sign in at /signin, then open /admin.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
