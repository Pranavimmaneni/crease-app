"""Smoke test a running Crease: the PRD fixtures, the PWA files, Ask, accounts and the security rules.

Run from the repo root against the live site (through the Vercel rewrite) or a local one:
    api/.venv/Scripts/python.exe api/scripts/smoke_test.py https://crease.vercel.app
    api/.venv/Scripts/python.exe api/scripts/smoke_test.py http://localhost:4173

It only reads, and asks one popular (template) question as a guest. No account is made.
Render's free plan sleeps: the first request can take about a minute.
"""
import json
import sys
import urllib.error
import urllib.request

IPL = "comp=IPL&from=2021&to=2024"


def call(base: str, path: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict | str, dict]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method="POST" if data else "GET",
                                     headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            text = response.read().decode()
            status, headers = response.status, response.headers
    except urllib.error.HTTPError as error:
        text, status, headers = error.read().decode(), error.code, error.headers
    head = {name.lower(): value for name, value in headers.items()}  # proxies change header case (Set-Cookie)
    try:
        return status, json.loads(text), head
    except json.JSONDecodeError:
        return status, text, head


def main() -> int:
    base = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:4173"
    ask = {"X-Requested-With": "crease"}
    checks = [
        ("API is up", lambda: call(base, "/api/health")[1] == {"status": "ok"}),
        ("Bumrah economy 7.05 from 961 balls", lambda: (
            lambda s: (s["economy"], s["balls"]) == (7.05, 961))(call(base, f"/api/players/1238/bowling?{IPL}")[1]["summary"])),
        ("Suryakumar 1,570 runs, 969 balls, SR 162.0, 72 sixes", lambda: (
            lambda s: (s["runs"], s["balls"], s["strike_rate"], s["sixes"]) == (1570, 969, 162.0, 72))(
            call(base, f"/api/players/669/batting?{IPL}")[1]["summary"])),
        ("Kohli 2,126 runs, 1,569 balls, SR 135.5", lambda: (
            lambda s: (s["runs"], s["balls"], s["strike_rate"]) == (2126, 1569, 135.5))(
            call(base, f"/api/players/3374/batting?{IPL}")[1]["summary"])),
        ("Wankhede 45 matches, chasing side won 27", lambda: (
            lambda h: (h["matches"], h["chase_wins"]) == (45, 27))(call(base, f"/api/venues/64?{IPL}")[1]["headline"])),
        ("Install manifest", lambda: call(base, "/manifest.webmanifest")[1]["display"] == "standalone"),
        ("Service worker file", lambda: call(base, "/sw.js")[0] == 200),
        ("A deep link opens the app", lambda: "<div id=\"root\">" in call(base, "/players/669")[1]),
        ("Guest Ask answers a popular question", lambda: (
            lambda b: (b["route"], b["status"]) == ("template", "ok"))(
            call(base, "/api/ask", {"question": "Chasing at Wankhede"}, ask)[1])),
        ("Ask POST without the CSRF header is refused", lambda: call(base, "/api/ask", {"question": "Chasing at Wankhede"})[0] == 403),
        ("A guest is not signed in", lambda: call(base, "/api/auth/me")[1] == {"user": None, "quota": None}),
        ("Admin needs sign-in", lambda: call(base, "/api/admin/health")[0] == 401),
        ("Cookies are HttpOnly, and Secure on https", lambda: (
            lambda c: "httponly" in c and ("secure" in c or not base.startswith("https")))(
            call(base, "/api/ask", {"question": "Chasing at Wankhede"}, ask)[2].get("set-cookie", "").lower())),
    ]
    failed = 0
    for name, check in checks:
        try:
            ok = check()
        except Exception as error:  # noqa: BLE001 - a smoke test reports every failure and goes on
            ok, name = False, f"{name} ({type(error).__name__}: {error})"
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"\n{len(checks) - failed} of {len(checks)} checks pass on {base}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
