"""Local access, isolation and limits."""
import http.server
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from nodelab import __version__, api, server
from nodelab.__main__ import running

ROOT = Path(__file__).parent.parent

HOME = ("127.0.0.1", 5000)
AWAY = ("203.0.113.7", 5000)


def client(where=HOME, name="127.0.0.1:8000", session=None):
    return TestClient(api.app, client=where, base_url="http://" + name, headers={server.SESSION: session or secrets.token_hex(16)})


PRIVATE = ["/", "/app.js", "/data/map.json", "/api/defaults", "/api/site?lat=60&lon=15", "/api/run/x/export.zip", "/finns-inte"]


def test_local_mode_only_answers_this_computer():
    assert client().get("/").status_code == 200
    assert {client(AWAY).get(p).status_code for p in PRIVATE} == {403}
    # A forwarded header must not make a remote caller look local.
    assert client(AWAY).get("/", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403


def test_a_web_site_that_points_its_name_at_this_computer_is_refused():
    for name in ("evil.example", "evil.example:8000", "127.0.0.1.evil.example"):
        assert {client(name=name).get(p).status_code for p in PRIVATE} == {403}
    assert client(name="localhost:8000").get("/").status_code == 200


def test_program_starts_only_on_this_computer_and_only_once():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cmd, env = [sys.executable, "-m", "nodelab", "--no-browser"], {**os.environ, "PORT": str(port), "PYTHONIOENCODING": "utf-8"}
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL)
    try:
        end = time.time() + 60
        while True:
            try:
                with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/defaults", headers={server.SESSION: "0" * 32}), timeout=5) as r:
                    assert r.status == 200
                break
            except OSError:
                assert p.poll() is None and time.time() < end
                time.sleep(.2)
        second = subprocess.run(cmd, env=env, capture_output=True, timeout=60)
        assert second.returncode == 0 and "är redan igång" in second.stdout.decode()
    finally:
        p.terminate()
        p.wait(20)


def test_browsers_cannot_read_each_others_runs_or_data():
    a, b = client(), client()
    data = a.post("/api/day/sample").json()["id"]
    q = dict(data_id=data, config=dict(solar_area_m2=0))
    run = a.post("/api/day/run", json=q).json()["id"]
    assert a.get(f"/api/run/{run}/export.zip").status_code == 200
    assert b.get(f"/api/run/{run}/export.zip").status_code == 404
    assert b.get(f"/api/run/{run}/day/0").status_code == 404
    assert b.post("/api/day/run", json=q).status_code == 404


@pytest.mark.parametrize("bad", [None, "", "../../x", "A" * 32, "0" * 31, "0" * 33])
def test_api_needs_a_session_header_and_nothing_sets_a_cookie(bad):
    c = client()
    del c.headers[server.SESSION]
    h = {} if bad is None else {server.SESSION: bad}
    old = {"Cookie": "nodelab_session=" + "0" * 32}
    for p in ("/api/defaults", "/api/run/x/export.zip"):
        assert c.get(p, headers={**h, **old}).status_code == 403
    assert c.post("/api/day/sample", headers={**h, **old}).status_code == 403
    r = c.get("/")
    assert r.status_code == 200 and r.headers["x-content-type-options"] == "nosniff"
    assert "set-cookie" not in r.headers and "set-cookie" not in client().get("/api/defaults").headers


def test_another_web_page_is_not_allowed_to_send_the_header():
    r = client().options("/api/day/sample", headers={"Origin": "http://127.0.0.1:9000", "Access-Control-Request-Method": "POST",
                                                   "Access-Control-Request-Headers": server.SESSION})
    assert not r.is_success and not [k for k in r.headers if k.startswith("access-control")]


def test_store_keeps_few_runs_per_session_and_a_hard_total():
    s = server.Store(2, 3)
    a = [s.add("a", i) for i in range(3)]
    assert s.get("a", a[0]) is None and s.get("a", a[2]) == 2
    b = [s.add("b", i) for i in range(2)]
    assert len(s.items) == 3 and s.get("a", a[1]) is None and s.get("b", b[1]) == 1
    assert s.get("b", a[2]) is None


def test_full_queue_answers_busy_instead_of_growing():
    j = server.Jobs(waiting=1, patience=.2)
    inside, leave = threading.Event(), threading.Event()

    def hold():
        with j.run():
            inside.set()
            leave.wait(5)
    t = threading.Thread(target=hold)
    t.start()
    inside.wait(5)
    with pytest.raises(HTTPException) as e:
        with j.run():
            pass
    assert e.value.status_code == 503
    leave.set()
    t.join()
    with j.run():
        pass


def test_failed_run_frees_the_queue():
    for _ in range(8):
        assert client().post("/api/day/run", json=dict(data_id="saknas", config={})).status_code == 404


def test_fetch_rate_limit():
    t = [0.0]
    r = server.Rate(2, lambda: t[0])
    r.check(), r.check()
    with pytest.raises(HTTPException) as e:
        r.check()
    assert e.value.status_code == 429
    t[0] = 61
    r.check()


def test_an_updated_program_is_never_mixed_with_old_page_files():
    c = client()
    for p in ("/", "/app.js", "/stage.js", "/style.css", "/data/map.json"):
        r = c.get(p)
        assert r.headers["cache-control"] == "no-cache" and r.headers["etag"], p
        assert c.get(p, headers={"If-None-Match": r.headers["etag"]}).status_code == 304      # unchanged files are not sent again
    assert c.get("/api/defaults").headers["cache-control"] == "no-store"


def busy_port(body, status=200):
    """Another program that answers on a port of its own."""
    class Other(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


@pytest.mark.parametrize("body,status", [(b"<html>something else", 200), (b'{"nodelab": "0.4.0"}', 200), (b"[]", 200), (b"", 403)])
def test_start_never_opens_an_older_nodelab_or_another_program(body, status, tmp_path):
    s = busy_port(body, status)
    try:
        r = subprocess.run([sys.executable, str(ROOT / "start.py"), "--no-browser"], cwd=tmp_path, capture_output=True, timeout=60,
                           env={**os.environ, "PORT": str(s.server_port), "PYTHONIOENCODING": "utf-8"})
        assert r.returncode == 1 and "äldre version" in r.stderr.decode() and "Traceback" not in r.stderr.decode()
    finally:
        s.shutdown()


def test_start_file_works_from_any_folder_and_frees_the_port(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "PORT": str(port), "PYTHONIOENCODING": "utf-8"}
    for _ in range(2):          # a second start after a stop works too
        p = subprocess.Popen([sys.executable, str(ROOT / "start.py"), "--no-browser"], cwd=tmp_path, env=env, stdout=subprocess.DEVNULL)
        try:
            end = time.time() + 60
            while running(port) != __version__:
                assert p.poll() is None and time.time() < end
                time.sleep(.2)
        finally:
            p.terminate()
            p.wait(20)
        assert running(port) is None


def test_start_with_the_wrong_python_explains_what_to_do(tmp_path):
    (tmp_path / "start.py").write_text((ROOT / "start.py").read_text(encoding="utf-8"), encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(tmp_path / "start.py")], capture_output=True, timeout=60, env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    text = r.stderr.decode(errors="replace")        # the isolated mode ignores the encoding settings
    assert r.returncode == 1 and "saknas i den Python" in text and "Select Interpreter" in text and "Traceback" not in text
