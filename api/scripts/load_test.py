"""Load test (plan v3 W-37): 15 game plans at once + 50 page calls, on the LOCAL API in load mode. $0, no model.

    1. api/.venv/Scripts/python.exe api/scripts/make_replay_fixtures.py          (once: 15 fake-model recordings)
    2. api/.venv/Scripts/python.exe api/scripts/local_env.py serve --replay --load (the API; REPLAY_DELAY_S=60)
    3. api/.venv/Scripts/python.exe api/scripts/load_test.py

Pass: page calls p90 < 3 s; at most MAX_AT_ONCE["plan"] = 3 plans run, the others get 429 at once.
It makes 15 accounts load-NN@crease.test with a session each in the LOCAL database and removes them at the end
(also after an error). It refuses any API that is not 127.0.0.1 and any database that is not the local one.
"""
import json
import os
import secrets
import statistics
import sys
import threading
import time
from pathlib import Path

import httpx
import psycopg

API = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API))
sys.path.insert(0, str(API / "scripts"))

import local_env  # noqa: E402
from make_replay_fixtures import load_requests  # noqa: E402

BASE = "http://127.0.0.1:8000"
ADMIN_URL = local_env.LOCAL["DATABASE_URL_ADMIN"]
PATTERN = "load-%@crease.test"
N_PLANS, N_PAGES, PAGE_P90_MAX_S = 15, 50, 3.0
PAGES = ["/api/home", "/api/featured", "/api/players/669", "/api/players/669/batting", "/api/venues",
         "/api/matchups/669", "/api/search?q=kohli", "/api/fixtures", "/api/meta", "/api/players/669/bowling"]
HEADERS = {"X-Requested-With": "crease"}


def make_users(n: int) -> list[str]:
    from app import accounts

    tokens = []
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction():
        for i in range(n):
            email, token = f"load-{i:02d}@crease.test", secrets.token_urlsafe(32)
            conn.execute("INSERT INTO users (email, password_hash) VALUES (%(e)s, %(h)s) ON CONFLICT (email) DO NOTHING",
                         {"e": email, "h": accounts.hash_password(secrets.token_urlsafe(18))})
            conn.execute("INSERT INTO sessions (token_hash, user_id) SELECT %(h)s, user_id FROM users WHERE email = %(e)s",
                         {"h": accounts._token_hash(token), "e": email})
            tokens.append(token)
    return tokens


def cleanup() -> None:
    with psycopg.connect(ADMIN_URL) as conn, conn.transaction():
        ids = [r[0] for r in conn.execute("SELECT user_id FROM users WHERE email LIKE %(p)s", {"p": PATTERN})]
        if not ids:
            return
        mine = "SELECT query_id FROM query_log WHERE user_id = ANY(%(ids)s)"
        if conn.execute("SELECT to_regclass('app_agent_runs') IS NOT NULL").fetchone()[0]:
            conn.execute(f"DELETE FROM app_agent_runs WHERE query_id IN ({mine})", {"ids": ids})
        conn.execute(f"DELETE FROM nl_sql_examples WHERE source_query_id IN ({mine})", {"ids": ids})
        conn.execute("DELETE FROM query_log WHERE user_id = ANY(%(ids)s)", {"ids": ids})
        conn.execute("DELETE FROM users WHERE user_id = ANY(%(ids)s)", {"ids": ids})  # sessions cascade


def plan_call(token: str, body: dict, out: list, lock: threading.Lock) -> None:
    t0 = time.monotonic()
    rec = {"date": body["date"]}
    try:
        with httpx.Client(base_url=BASE, timeout=300, cookies={"crease_session": token}) as c, \
                c.stream("POST", "/api/gameplan", json=body, headers=HEADERS) as r:
            rec["status"] = r.status_code
            rec["first_s"] = round(time.monotonic() - t0, 2)
            stages = []
            for line in r.iter_lines():
                if line.strip():
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("stage"):
                        stages.append(e["stage"])
                        if e["stage"] == "plan":
                            rec["model_used"] = e.get("model_used")
                            rec["reason"] = e.get("reason")
            rec["stages"] = stages
    except httpx.HTTPError as error:
        rec["status"] = f"error {type(error).__name__}"
    rec["total_s"] = round(time.monotonic() - t0, 2)
    with lock:
        out.append(rec)


def page_call(path: str, out: list, lock: threading.Lock) -> None:
    t0 = time.monotonic()
    try:
        status = httpx.get(BASE + path, timeout=60).status_code
    except httpx.HTTPError as error:
        status = f"error {type(error).__name__}"
    with lock:
        out.append({"path": path, "status": status, "s": time.monotonic() - t0})


def p90(values: list[float]) -> float:
    return statistics.quantiles(values, n=10)[-1] if len(values) >= 2 else (values[0] if values else 0.0)


def main() -> int:
    health = httpx.get(BASE + "/api/health", timeout=10)
    if health.status_code != 200:
        sys.exit("The local API is not running on 127.0.0.1:8000 (step 2).")
    cleanup()
    tokens = make_users(N_PLANS)
    plans, pages, lock = [], [], threading.Lock()
    try:
        threads = [threading.Thread(target=plan_call, args=(tok, body, plans, lock))
                   for tok, body in zip(tokens, load_requests(N_PLANS))]
        started = time.monotonic()
        for t in threads:
            t.start()
        time.sleep(1.0)  # the plans hold their slots now
        page_threads = []
        for i in range(N_PAGES):  # 5 a second for 10 s, while 3 plans wait on the model
            th = threading.Thread(target=page_call, args=(PAGES[i % len(PAGES)], pages, lock))
            th.start()
            page_threads.append(th)
            time.sleep(0.2)
        for th in page_threads + threads:
            th.join()
        wall = time.monotonic() - started
    finally:
        cleanup()

    ok = [p for p in plans if p["status"] == 200]
    busy = [p for p in plans if p["status"] == 429]
    times = [p["s"] for p in pages if p["status"] == 200]
    bad_pages = [p for p in pages if p["status"] != 200]
    print(f"Plans: {len(plans)} sent at once; 200: {len(ok)}, 429: {len(busy)}, other: {len(plans) - len(ok) - len(busy)}")
    for p in sorted([p for p in plans if p["status"] != 429], key=lambda x: x["date"]):
        print(f"  {p['date']}: first byte {p['first_s']} s, total {p['total_s']} s, stages {p.get('stages')}, "
              f"model_used {p.get('model_used')}, reason {p.get('reason')}, status {p['status']}")
    print(f"  429 answered in at most {max((p['total_s'] for p in busy), default=0):.2f} s")
    print(f"Pages: {len(pages)} calls, {len(times)} with 200; p50 {statistics.median(times):.2f} s, "
          f"p90 {p90(times):.2f} s, max {max(times):.2f} s" if times else "Pages: none answered")
    for p in bad_pages[:5]:
        print(f"  {p['path']}: {p['status']}")
    print(f"Wall time {wall:.0f} s")
    passed = (times and p90(times) < PAGE_P90_MAX_S and not bad_pages and len(ok) <= 3 and len(ok) + len(busy) == N_PLANS
              and len(busy) >= N_PLANS - 3)
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
