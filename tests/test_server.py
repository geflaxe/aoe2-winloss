"""Integration coverage for the HTTP wiring (server.py).

Starts a real ThreadingHTTPServer on an ephemeral port and exercises the routes
end to end: the overlay at ``/``, the JSON at ``/state``, and a 404. This covers
the request-handling layer that the pure-logic unit tests do not touch.
"""

import json
import threading
import urllib.error
import urllib.request

import pytest

from aoe2winloss.server import make_server
from aoe2winloss.state import SessionState
from support import PLACEHOLDER_PROFILE_ID as PROFILE, load_matches


@pytest.fixture
def server(tmp_path):
    overlay = tmp_path / "overlay.html"
    overlay.write_text("<!doctype html><title>t</title>OVERLAY", encoding="utf-8")
    state = SessionState(PROFILE, "last:10")
    state.apply_poll(load_matches())
    srv = make_server("127.0.0.1", 0, state, overlay)  # port 0 -> OS picks a free port
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    host, port = srv.server_address
    try:
        yield f"http://{host}:{port}"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _get(url):
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.status, response.headers, response.read()


def test_root_serves_overlay_html(server):
    status, headers, body = _get(server + "/")
    assert status == 200
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert headers["Cache-Control"] == "no-store"
    assert b"OVERLAY" in body


def test_state_serves_json_snapshot(server):
    status, headers, body = _get(server + "/state")
    assert status == 200
    assert headers["Content-Type"] == "application/json; charset=utf-8"
    snap = json.loads(body)
    # The wiring hands through the reduced session stats from the polled fixture.
    assert snap["wins"] == 2 and snap["losses"] == 2
    assert snap["profile_id"] == PROFILE
    assert snap["api_ok"] is True


def test_unknown_path_is_404(server):
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _get(server + "/nope")
    assert excinfo.value.code == 404


def test_overlay_alias_paths_serve_the_same_html(server):
    for path in ("/overlay", "/index.html"):
        status, _, body = _get(server + path)
        assert status == 200 and b"OVERLAY" in body


def test_missing_overlay_file_returns_500(tmp_path):
    missing = tmp_path / "gone.html"  # never created
    state = SessionState(PROFILE, "now")
    srv = make_server("127.0.0.1", 0, state, missing)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    host, port = srv.server_address
    try:
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _get(f"http://{host}:{port}/")
        assert excinfo.value.code == 500
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)
