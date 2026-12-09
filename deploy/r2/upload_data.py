"""Upload the API data files to R2 through the Crease data Worker (deploy/r2/worker.js). Standard library only.

    python deploy/r2/upload_data.py --worker https://<worker host> --version v4            upload, do not activate
    python deploy/r2/upload_data.py --worker https://<worker host> --version v4 --activate make it the CURRENT version
    python deploy/r2/upload_data.py --worker https://<worker host> --check                 compare CURRENT with this PC

The files are the same as `api/scripts/fetch_data.py manifest`: %LOCALAPPDATA%/crease/warehouse/crease.duckdb, the text
index rag_lean_f2/, the squads file (crease-data/phase2/out/collect_20261205) and auction/pool_v1_ref.json (the API copies; snapshot_warehouse.py makes the warehouse copy).
--warehouse PATH sends another crease.duckdb (the daily job: phase3/warehouse_vN/crease.duckdb, so the PC's own API
copy, the demo backup, does not change).
Each file is cut into chunks of at most 64 MB. A chunk that R2 already has is not sent again. R2 checks the SHA-256 of
each chunk; the Worker checks that every chunk exists and that the sizes add up before it keeps a version. After
--activate, the script reads the manifest back through the read route and compares it with this PC.

The token comes from the user variable CREASE_R2_WRITE_TOKEN (set by Pranav; never printed, never in a file).
Exit 0 = done, 1 = a step failed (nothing is activated after a failure).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CHUNK = 64 * 1024 * 1024
TRIES = 3


def local_files(warehouse: Path | None = None) -> list[tuple[str, Path]]:
    local = Path(os.environ["LOCALAPPDATA"]) / "crease"
    files = [("warehouse/crease.duckdb", warehouse or local / "warehouse" / "crease.duckdb")]
    index = local / "rag_lean_f2"
    files += [(f"rag_lean_f2/{p.relative_to(index).as_posix()}", p) for p in sorted(index.rglob("*")) if p.is_file()]
    files.append(("squads/squads_upcoming_mapped.csv", Path(os.environ.get("CREASE_DATA_DIR") or Path.home() / "Downloads" / "crease-data") / "phase2" / "out" / "collect_20261205" / "squads_upcoming_mapped.csv"))  # fantasy, player plan
    files.append(("auction/pool_v1_ref.json", local / "auction" / "pool_v1_ref.json"))  # last: see fetch_data.py
    return files


def call(method: str, url: str, token: str, body: bytes | None = None, ctype: str = "application/octet-stream"):
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError("the Worker address must use https")
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = ctype
        headers["Content-Length"] = str(len(body))
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == TRIES:
                return e.code, e.read()
        except OSError:
            if attempt == TRIES:
                raise
        time.sleep(2 * attempt)
    raise RuntimeError("unreachable")


def describe(path: Path) -> dict:
    whole, chunks = hashlib.sha256(), []
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            whole.update(block)
            chunks.append(hashlib.sha256(block).hexdigest())
    return {"size": path.stat().st_size, "sha256": whole.hexdigest(), "chunks": chunks}


def upload(worker: str, token: str, version: str, activate: bool, warehouse: Path | None = None) -> int:
    started, sent, skipped = time.monotonic(), 0, 0
    entries = []
    for name, path in local_files(warehouse):
        if not path.is_file():
            print(f"missing on this PC: {path}")
            return 1
        d = describe(path)
        entries.append({"path": name, **d})
        with open(path, "rb") as f:
            for sha in d["chunks"]:
                block = f.read(CHUNK)
                status, _ = call("HEAD", f"{worker}/chunks/{sha}", token)
                if status == 200:
                    skipped += len(block)
                    continue
                status, reply = call("PUT", f"{worker}/chunks/{sha}", token, block)
                if status != 201:
                    print(f"{name}: chunk upload failed (HTTP {status}): {reply.decode(errors='replace')[:200]}")
                    return 1
                sent += len(block)
        print(f"{name}: {d['size'] / 1e6:.1f} MB, {len(d['chunks'])} chunk(s)", flush=True)
    status, reply = call("PUT", f"{worker}/versions/{urllib.parse.quote(version)}", token,
                         json.dumps({"files": entries}).encode(), "application/json")
    if status != 201:
        print(f"version {version} refused (HTTP {status}): {reply.decode(errors='replace')[:300]}")
        return 1
    print(f"version {version}: {len(entries)} files; sent {sent / 1e6:.0f} MB, already there {skipped / 1e6:.0f} MB, "
          f"{time.monotonic() - started:.0f} s")
    if not activate:
        print("not activated (no --activate)")
        return 0
    status, reply = call("PUT", f"{worker}/current", token, version.encode(), "text/plain")
    if status != 200:
        print(f"activate failed (HTTP {status}): {reply.decode(errors='replace')[:200]}")
        return 1
    return check(worker, token, entries)


def check(worker: str, token: str, entries: list[dict] | None = None, warehouse: Path | None = None) -> int:
    status, reply = call("GET", f"{worker}/data/manifest.json", token)
    if status != 200:
        print(f"read check failed (HTTP {status})")
        return 1
    remote = json.loads(reply)
    if entries is None:
        entries = [{"path": n, "size": p.stat().st_size, "sha256": describe(p)["sha256"]} for n, p in local_files(warehouse)]
    want = {(e["path"], e["size"], e["sha256"]) for e in entries}
    got = {(f["path"], f["size"], f["sha256"]) for f in remote["files"]}
    if want != got:
        print(f"CURRENT ({remote.get('version')}) differs from this PC: {len(want - got)} local file(s) not in it, "
              f"{len(got - want)} remote file(s) not on this PC")
        return 1
    print(f"CURRENT = {remote.get('version')}: {len(got)} files, the same as this PC")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--worker", required=True, help="https address of the data Worker")
    ap.add_argument("--version", help="version name, for example v4")
    ap.add_argument("--activate", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--warehouse", type=Path, help="the crease.duckdb to send (default: the API copy on this PC); the "
                                                   "daily job sends phase3/warehouse_vN/crease.duckdb")
    a = ap.parse_args(argv)
    token = os.environ.get("CREASE_R2_WRITE_TOKEN", "").strip()
    if not token:
        print("CREASE_R2_WRITE_TOKEN is not set")
        return 1
    worker = a.worker.rstrip("/")
    if a.check:
        return check(worker, token, warehouse=a.warehouse)
    if not a.version:
        print("--version is needed")
        return 2
    return upload(worker, token, a.version, a.activate, a.warehouse)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
