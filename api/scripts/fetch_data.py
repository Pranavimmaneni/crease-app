"""Get the data files when the server starts (Render has no copy of them). Standard library only.

    python scripts/fetch_data.py                    download what is missing or different, then exit 0
    python scripts/fetch_data.py manifest OUT.json  (on our computer) write the list of files with their SHA-256

Variables: CREASE_DATA_URL (a PRIVATE folder: the text index holds private text), CREASE_DATA_TOKEN (read only),
CREASE_FILES_DIR (where the files go). When CREASE_DATA_URL is empty, nothing happens.
Every file must match its size and SHA-256 in manifest.json. One bad file: exit 1, and the new version does not start.
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PureWindowsPath

LOCAL_HOSTS = ("localhost", "127.0.0.1", "host.docker.internal")
BLOCK = 1 << 20
TRIES = 3


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Never send the token to another host, and never follow a redirect to plain http."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is None:
            return None
        _check_url(newurl)
        if urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            new.remove_header("Authorization")
        return new


def _check_url(url: str) -> None:
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname in LOCAL_HOSTS):
        raise ValueError("the data address must use https")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(BLOCK):
            h.update(block)
    return h.hexdigest()


def _open(url: str, token: str):
    _check_url(url)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    return urllib.request.build_opener(_SafeRedirect).open(req, timeout=60)


def target(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    # The same rules on Linux (Render, CI) and Windows: no absolute path, no drive ("C:/x", "C:x"), no backslash
    # (the manifest command writes "/" only).
    win = PureWindowsPath(name)
    if (Path(name).is_absolute() or win.is_absolute() or win.drive or "\\" in name
            or not path.is_relative_to(root.resolve()) or path == root.resolve()):
        raise ValueError(f"bad path in the manifest: {name}")
    return path


def _download(url: str, token: str, part: Path, size: int) -> str:
    h, got = hashlib.sha256(), 0
    with _open(url, token) as r, open(part, "wb") as f:
        while block := r.read(BLOCK):
            got += len(block)
            if got > size:
                raise ValueError("the file is larger than the manifest says")
            f.write(block)
            h.update(block)
    if got != size:
        raise ValueError("the file is not complete")
    return h.hexdigest()


def fetch(base: str, token: str, root: Path) -> int:
    started = time.monotonic()
    base = base.rstrip("/") + "/"
    with _open(base + "manifest.json", token) as r:
        files = json.loads(r.read(1 << 20))["files"]
    loaded = 0
    for f in files:
        path = target(root, f["path"])
        if path.exists() and path.stat().st_size == f["size"] and sha256(path) == f["sha256"]:
            os.utime(path)  # keeps the order of the manifest: the auction pool is newer than the warehouse
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        for attempt in range(1, TRIES + 1):
            try:
                if _download(base + urllib.parse.quote(f["path"]), token, part, f["size"]) != f["sha256"]:
                    raise ValueError("the SHA-256 is wrong")
                break
            except (OSError, ValueError) as error:
                part.unlink(missing_ok=True)
                kind = f"HTTP {error.code}" if isinstance(error, urllib.error.HTTPError) else \
                    str(error) if isinstance(error, ValueError) else type(error).__name__
                print(f"{f['path']}: try {attempt} of {TRIES} failed ({kind})", flush=True)
                if attempt == TRIES:
                    return 1
                time.sleep(attempt)
        os.replace(part, path)
        loaded += f["size"]
    print(f"data ready: {len(files)} files, {loaded / 1e6:.0f} MB downloaded, {time.monotonic() - started:.1f} s",
          flush=True)
    return 0


def make_manifest(out: Path) -> int:
    """The files that the server needs, from this computer's copies. The auction pool comes last (see fetch)."""
    local = Path(os.environ["LOCALAPPDATA"]) / "crease"
    sources = [("warehouse/crease.duckdb", local / "warehouse" / "crease.duckdb")]
    index = local / "rag_lean_f2"
    sources += [(f"rag_lean_f2/{p.relative_to(index).as_posix()}", p) for p in sorted(index.rglob("*")) if p.is_file()]
    sources.append(("squads/squads_upcoming_mapped.csv", Path(os.environ.get("CREASE_DATA_DIR") or Path.home() / "Downloads" / "crease-data") / "phase2" / "out" / "collect_20261205" / "squads_upcoming_mapped.csv"))  # fantasy, player plan
    sources.append(("auction/pool_v1_ref.json", local / "auction" / "pool_v1_ref.json"))
    files = [{"path": name, "size": p.stat().st_size, "sha256": sha256(p)} for name, p in sources]
    out.write_text(json.dumps({"files": files}, indent=1), encoding="utf-8")
    print(f"{len(files)} files, {sum(f['size'] for f in files) / 1e6:.0f} MB")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["manifest"] and len(argv) == 2:
        return make_manifest(Path(argv[1]))
    if argv:
        print(__doc__)
        return 2
    base = os.environ.get("CREASE_DATA_URL", "").strip()
    if not base:
        print("CREASE_DATA_URL is empty: no data download")
        return 0
    try:
        return fetch(base, os.environ.get("CREASE_DATA_TOKEN", ""), Path(os.environ["CREASE_FILES_DIR"]))
    except KeyError as error:
        print(f"missing: {error.args[0]}")
    except urllib.error.HTTPError as error:
        print(f"the data list could not load: HTTP {error.code}")
    except (OSError, ValueError) as error:
        print(f"the data list could not load: {error if isinstance(error, ValueError) else type(error).__name__}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
