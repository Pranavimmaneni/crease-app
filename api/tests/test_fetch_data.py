"""The download step at server start, against a small local web server. No internet."""
import hashlib
import http.server
import json
import threading

import pytest

from scripts import fetch_data as F

TOKEN = "local-test-token"


@pytest.fixture
def bucket(tmp_path):
    files = {"warehouse/a.duckdb": b"a" * 3000, "auction/pool.json": b"{}"}
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            name = self.path.lstrip("/")
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                self.send_error(403)
                return
            body = json.dumps(manifest).encode() if name == "manifest.json" else files.get(name)
            if body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    manifest = {"files": [{"path": k, "size": len(v), "sha256": hashlib.sha256(v).hexdigest()} for k, v in files.items()]}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", manifest, files, seen, tmp_path / "out"
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(F.time, "sleep", lambda s: None)


def test_downloads_once_and_then_keeps_the_files(bucket):
    url, _, files, seen, out = bucket
    assert F.fetch(url, TOKEN, out) == 0
    assert all((out / k).read_bytes() == v for k, v in files.items())
    assert (out / "auction/pool.json").stat().st_mtime >= (out / "warehouse/a.duckdb").stat().st_mtime
    seen.clear()
    assert F.fetch(url, TOKEN, out) == 0 and seen == ["/manifest.json"]


def test_a_changed_local_file_is_replaced(bucket):
    url, _, files, _, out = bucket
    F.fetch(url, TOKEN, out)
    (out / "warehouse/a.duckdb").write_bytes(b"b" * 3000)
    assert F.fetch(url, TOKEN, out) == 0 and (out / "warehouse/a.duckdb").read_bytes() == files["warehouse/a.duckdb"]


@pytest.mark.parametrize("key,value", [("sha256", "0" * 64), ("size", 2999), ("size", 3001)])
def test_a_bad_file_stops_the_start_and_leaves_nothing(bucket, key, value):
    url, manifest, _, _, out = bucket
    manifest["files"][0][key] = value
    assert F.fetch(url, TOKEN, out) == 1
    assert not (out / "warehouse/a.duckdb").exists() and not list(out.rglob("*.part"))


@pytest.mark.parametrize("name", ["../x", "C:/x", "C:x", "/etc/x", ".", "..\\x", "a\\..\\..\\x", "//server/share/x"])
def test_the_manifest_cannot_write_outside_the_folder(bucket, name):
    url, manifest, _, _, out = bucket
    manifest["files"][0]["path"] = name
    with pytest.raises(ValueError):
        F.fetch(url, TOKEN, out)


def test_wrong_token_plain_http_and_no_address(bucket, monkeypatch, capsys):
    url, _, _, _, out = bucket
    monkeypatch.setenv("CREASE_FILES_DIR", str(out))
    monkeypatch.setenv("CREASE_DATA_URL", url)
    monkeypatch.setenv("CREASE_DATA_TOKEN", "wrong-secret")
    assert F.main([]) == 1
    monkeypatch.setenv("CREASE_DATA_URL", "http://example.com/x")
    assert F.main([]) == 1
    assert "wrong-secret" not in capsys.readouterr().out
    monkeypatch.setenv("CREASE_DATA_URL", "")
    assert F.main([]) == 0
