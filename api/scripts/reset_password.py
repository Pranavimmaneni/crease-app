"""Reset a user's password (PRD F8: no self-service reset in Phase 1; an admin does it).

Run from the repo root:
    api/.venv/Scripts/python.exe api/scripts/reset_password.py someone@example.com

It asks for the new password twice, keeps the user's role, and ends their sessions.
"""
import argparse
import sys

import psycopg

from create_admin import accounts, read_password, set_password, settings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("email")
    parser.add_argument("--password-stdin", action="store_true", help="read the password from one line of stdin")
    args = parser.parse_args()
    email = accounts.clean_email(args.email)
    if email is None:
        sys.exit("Give a valid email.")
    password = read_password(args.password_stdin)
    with psycopg.connect(settings()["DATABASE_URL_ADMIN"]) as conn:
        outcome = set_password(conn, email, password, make_admin=False)
    if outcome == "missing":
        sys.exit(f"No account for {email}. Nothing changed.")
    print(f"Password reset for {email}. Their old sessions have ended.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
