"""Integration coverage for the HTTP wiring (server.py).

Starts a real ThreadingHTTPServer on an ephemeral port and exercises the routes
end to end: the overlay at ``/``, the JSON at ``/state``, and a 404. This covers
the request-handling layer that the pure-logic unit tests do not touch.
"""

import dataclasses
import json
import threading
import urllib.error
import urllib.request

import pytest

from aoe2winloss import api, config as cfgmod, selfupdate
from aoe2winloss.config import Config, ConfigStore
from aoe2winloss.runtime import Runtime
from aoe2winloss.server import make_server
from aoe2winloss.state import SessionState
from support import PLACEHOLDER_PROFILE_ID as PROFILE, load_matches


class _Log:
    def info(self, *a):
        pass

    def error(self, *a):
        pass


def _runtime(overlay_path, polled=True):
    cfg = Config(
        profile_id=PROFILE, port=0, poll_interval=60, bind_host="127.0.0.1",
        session_cutoff=0, session_gap_hours=5, overlay_file=str(overlay_path),
        check_updates=False, auto_update=False,
    )
    state = SessionState(cfg.profile_id, cfg.session_cutoff, cfg.session_gap_hours * 3600)
    if polled:
        state.apply_poll(load_matches())
    return Runtime(ConfigStore(cfg, "unused.env"), state, _Log())


def _serve(runtime):
    srv = make_server("127.0.0.1", 0, runtime)  # port 0 -> OS picks a free port
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, thread


@pytest.fixture
def server(tmp_path):
    overlay = tmp_path / "overlay.html"
    overlay.write_text("<!doctype html><title>t</title>OVERLAY", encoding="utf-8")
    srv, thread = _serve(_runtime(overlay))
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
    runtime = _runtime(tmp_path / "gone.html", polled=False)  # overlay never created
    srv, thread = _serve(runtime)
    host, port = srv.server_address
    try:
        with pytest.raises(urllib.error.HTTPError) as excinfo:
            _get(f"http://{host}:{port}/")
        assert excinfo.value.code == 500
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


# --- setup / config UI + security -----------------------------------------------

def _req(method, url, headers=None, data=None):
    """Issue a request, returning (status, body_bytes); HTTP errors are captured."""
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


@pytest.fixture
def wserver(tmp_path):
    """A running server whose live config file is a real temp settings.env."""
    env = tmp_path / "settings.env"
    cfgmod.sync_env_file(env)  # seeded from template -> blank profile (unconfigured)
    cfg = dataclasses.replace(
        cfgmod.build_config(cfgmod.load_env_file(env)),
        port=0, bind_host="127.0.0.1", check_updates=False,
    )
    runtime = Runtime(ConfigStore(cfg, env),
                      SessionState(cfg.profile_id, cfg.session_cutoff,
                                   cfg.session_gap_hours * 3600), _Log())
    srv, thread = _serve(runtime)
    host, port = srv.server_address
    try:
        yield {"base": f"http://{host}:{port}", "env": env, "runtime": runtime}
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def test_setup_and_config_pages_served(wserver):
    status, body = _req("GET", wserver["base"] + "/setup")
    assert status == 200 and b"profile id" in body
    status, body = _req("GET", wserver["base"] + "/config")
    assert status == 200 and b"settings.env" in body


def test_dashboard_page_served(wserver):
    status, body = _req("GET", wserver["base"] + "/dash")
    assert status == 200 and b"/overlay" in body  # promotes the /overlay URL in its guide


def test_dashboard_rejects_non_loopback_host(wserver):
    status, _ = _req("GET", wserver["base"] + "/dash", headers={"Host": "evil.example"})
    assert status == 403


def test_get_settings_raw_returns_file_text(wserver):
    status, body = _req("GET", wserver["base"] + "/api/settings-raw")
    assert status == 200
    assert "AOE2_PROFILE_ID" in json.loads(body)["text"]


def test_post_setup_writes_profile_and_reloads(wserver):
    status, body = _req("POST", wserver["base"] + "/api/setup", data={"profile_id": "199325"})
    assert status == 200 and json.loads(body)["ok"] is True
    assert "AOE2_PROFILE_ID=199325" in wserver["env"].read_text(encoding="utf-8")
    assert wserver["runtime"].store.get().profile_id == 199325  # applied live


def test_post_setup_rejects_non_numeric(wserver):
    status, _ = _req("POST", wserver["base"] + "/api/setup", data={"profile_id": "abc"})
    assert status == 400


def test_post_lookup_returns_alias(monkeypatch, wserver):
    # Legacy field: a numeric profile_id still works (no network on the relic path).
    monkeypatch.setattr(api, "account_for", lambda pid, **kw: ("VIT | Hera", None))
    status, body = _req("POST", wserver["base"] + "/api/lookup", data={"profile_id": "199325"})
    assert status == 200 and json.loads(body)["alias"] == "VIT | Hera"


def test_post_lookup_accepts_free_form_query(monkeypatch, wserver):
    monkeypatch.setattr(api, "account_for", lambda pid, **kw: ("VIT | Hera", None))
    status, body = _req("POST", wserver["base"] + "/api/lookup", data={"query": "199325"})
    assert status == 200
    payload = json.loads(body)
    assert payload["alias"] == "VIT | Hera" and payload["profile_id"] == 199325


def test_post_lookup_resolves_steam_and_returns_steam_id(monkeypatch, wserver):
    # Steam id64 -> unique Relic id; the response carries steam_id for the avatar.
    monkeypatch.setattr(api, "profile_id_for_steam", lambda id64, **kw: 199325)
    monkeypatch.setattr(api, "account_for", lambda pid, **kw: ("VIT | Hera", "76561198449406083"))
    status, body = _req("POST", wserver["base"] + "/api/lookup",
                        data={"query": "https://steamcommunity.com/profiles/76561198449406083"})
    payload = json.loads(body)
    assert status == 200 and payload["profile_id"] == 199325
    assert payload["steam_id"] == "76561198449406083"


def test_post_lookup_rejects_unparseable_with_guidance(wserver):
    # An aoe2insights link is not auto-resolvable -> 400 with a helpful message.
    status, body = _req("POST", wserver["base"] + "/api/lookup",
                        data={"query": "https://www.aoe2insights.com/user/199325/"})
    assert status == 400 and b"Relic ID shown on the page" in body


def test_get_avatar_proxies_image(monkeypatch, wserver):
    monkeypatch.setattr(api, "fetch_steam_avatar", lambda id64, **kw: (b"IMG", "image/jpeg"))
    status, body = _req("GET", wserver["base"] + "/api/avatar?steam_id=76561198449406083")
    assert status == 200 and body == b"IMG"


def test_get_avatar_rejects_bad_steam_id(wserver):
    status, _ = _req("GET", wserver["base"] + "/api/avatar?steam_id=abc")
    assert status == 400


def test_get_avatar_404_when_no_avatar(monkeypatch, wserver):
    monkeypatch.setattr(api, "fetch_steam_avatar", lambda id64, **kw: (None, None))
    status, _ = _req("GET", wserver["base"] + "/api/avatar?steam_id=76561198449406083")
    assert status == 404


def test_avatar_rejects_non_loopback_host(wserver):
    status, _ = _req("GET", wserver["base"] + "/api/avatar?steam_id=76561198449406083",
                     headers={"Host": "evil.example"})
    assert status == 403


# --- session controls -----------------------------------------------------------

def test_session_page_served(wserver):
    status, body = _req("GET", wserver["base"] + "/session")
    assert status == 200 and b"Session" in body


def test_get_session_reports_auto_by_default(wserver):
    status, body = _req("GET", wserver["base"] + "/api/session")
    payload = json.loads(body)
    assert status == 200
    assert payload["auto"] is True and payload["cutoff"] is None
    assert payload["gap_hours"] == 5 and payload["wins"] == 0


def test_get_matches_empty_when_unconfigured(wserver):
    status, body = _req("GET", wserver["base"] + "/api/matches")
    assert status == 200 and json.loads(body)["matches"] == []


def test_session_reset_then_recover(wserver):
    # Reset freezes the cutoff (auto -> a concrete time), persisted to the env file.
    status, body = _req("POST", wserver["base"] + "/api/session/reset")
    payload = json.loads(body)
    assert status == 200 and payload["auto"] is False and payload["cutoff"]
    assert wserver["runtime"].store.get().session_cutoff is not None
    assert "SESSION_CUTOFF=2" in wserver["env"].read_text(encoding="utf-8")
    # Recover returns to automatic (blank cutoff).
    status, body = _req("POST", wserver["base"] + "/api/session/recover")
    assert status == 200 and json.loads(body)["auto"] is True
    assert wserver["runtime"].store.get().session_cutoff is None


def test_session_cutoff_manual_and_invalid(wserver):
    status, body = _req("POST", wserver["base"] + "/api/session/cutoff",
                        data={"cutoff": "2026-07-28T18:00:00Z"})
    payload = json.loads(body)
    assert status == 200 and payload["cutoff"] == "2026-07-28T18:00:00Z"
    assert wserver["runtime"].store.get().session_cutoff == 1785261600
    # Null cutoff -> back to automatic.
    status, body = _req("POST", wserver["base"] + "/api/session/cutoff", data={"cutoff": None})
    assert status == 200 and json.loads(body)["auto"] is True
    # A garbage cutoff is rejected.
    status, _ = _req("POST", wserver["base"] + "/api/session/cutoff", data={"cutoff": "nonsense"})
    assert status == 400


def test_session_write_rejects_non_loopback_host(wserver):
    status, _ = _req("POST", wserver["base"] + "/api/session/reset",
                     headers={"Host": "evil.example"})
    assert status == 403


def test_post_settings_raw_valid_and_invalid(wserver):
    good = wserver["env"].read_text(encoding="utf-8").replace(
        "AOE2_PROFILE_ID=", "AOE2_PROFILE_ID=199325")
    status, _ = _req("POST", wserver["base"] + "/api/settings-raw", data={"text": good})
    assert status == 200
    assert wserver["runtime"].store.get().profile_id == 199325
    # An invalid edit (non-numeric port) is rejected and not written.
    status, body = _req("POST", wserver["base"] + "/api/settings-raw",
                        data={"text": "AOE2_PROFILE_ID=1\nPORT=nope\n"})
    assert status == 400 and b"invalid config" in body


def test_write_endpoint_rejects_non_loopback_host(wserver):
    # DNS-rebinding guard: a foreign Host is refused even though we connect to 127.0.0.1.
    status, _ = _req("POST", wserver["base"] + "/api/setup",
                     headers={"Host": "evil.example"}, data={"profile_id": "199325"})
    assert status == 403


def test_write_endpoint_rejects_cross_site(wserver):
    # CSRF guard: a cross-site fetch (as a browser would label it) is refused.
    status, _ = _req("POST", wserver["base"] + "/api/setup",
                     headers={"Sec-Fetch-Site": "cross-site"}, data={"profile_id": "199325"})
    assert status == 403


def test_config_page_rejects_non_loopback_host(wserver):
    status, _ = _req("GET", wserver["base"] + "/config", headers={"Host": "evil.example"})
    assert status == 403


# --- update endpoints -----------------------------------------------------------

def test_get_update_reports_status(monkeypatch, wserver):
    monkeypatch.setattr(selfupdate, "check", lambda current, **kw: (None, None))
    monkeypatch.setattr(selfupdate, "is_bundled", lambda: False)
    status, body = _req("GET", wserver["base"] + "/api/update")
    assert status == 200
    payload = json.loads(body)
    assert set(payload) == {"current", "latest", "available", "bundled",
                            "auto_update", "channel_url", "error"}
    assert payload["available"] is False and payload["bundled"] is False
    assert payload["current"] and payload["auto_update"] is False


def test_get_update_force_bypasses_cache(monkeypatch, wserver):
    seen = {}

    def fake_check(current, **kw):
        seen["force"] = kw.get("force")
        return (None, None)

    monkeypatch.setattr(selfupdate, "check", fake_check)
    monkeypatch.setattr(selfupdate, "is_bundled", lambda: False)
    _req("GET", wserver["base"] + "/api/update?force=1")
    assert seen["force"] is True
    _req("GET", wserver["base"] + "/api/update")
    assert seen["force"] is False


def test_get_update_shows_available(monkeypatch, wserver):
    info = {"tag": "v9.9.9", "asset_url": "http://x/win.zip", "size": 1,
            "sha256": None, "html_url": "http://x/rel"}
    monkeypatch.setattr(selfupdate, "check", lambda current, **kw: (info, None))
    monkeypatch.setattr(selfupdate, "is_bundled", lambda: True)
    status, body = _req("GET", wserver["base"] + "/api/update")
    payload = json.loads(body)
    assert status == 200 and payload["available"] is True
    assert payload["latest"] == "v9.9.9" and payload["bundled"] is True


def test_update_apply_rejects_non_bundled(monkeypatch, wserver):
    monkeypatch.setattr(selfupdate, "is_bundled", lambda: False)
    status, _ = _req("POST", wserver["base"] + "/api/update/apply", data={})
    assert status == 400


def test_update_apply_happy_path(monkeypatch, wserver):
    info = {"tag": "v9.9.9", "asset_url": "http://x/win.zip", "size": 1, "sha256": None}
    spawned = {}
    monkeypatch.setattr(selfupdate, "is_bundled", lambda: True)
    monkeypatch.setattr(selfupdate, "check", lambda current, **kw: (info, None))
    monkeypatch.setattr(selfupdate, "download", lambda url, dest, *a, **k: dest)
    monkeypatch.setattr(selfupdate, "verify", lambda *a, **k: None)
    monkeypatch.setattr(selfupdate, "stage_and_spawn", lambda *a, **k: spawned.setdefault("args", a))
    monkeypatch.setattr(selfupdate, "schedule_restart", lambda server, **k: None)  # don't kill the test server
    status, body = _req("POST", wserver["base"] + "/api/update/apply", data={})
    assert status == 200 and json.loads(body)["applying"] is True
    assert "args" in spawned  # the detached updater was staged
    assert wserver["runtime"].updating.is_set()  # -> CLI exits with RESTART_EXIT_CODE


def test_update_apply_rejects_non_loopback_host(wserver):
    status, _ = _req("POST", wserver["base"] + "/api/update/apply",
                     headers={"Host": "evil.example"}, data={})
    assert status == 403


def test_update_apply_rejects_cross_site(wserver):
    status, _ = _req("POST", wserver["base"] + "/api/update/apply",
                     headers={"Sec-Fetch-Site": "cross-site"}, data={})
    assert status == 403


def test_update_auto_toggle_persists_and_applies(wserver):
    status, body = _req("POST", wserver["base"] + "/api/update/auto", data={"enabled": True})
    assert status == 200 and json.loads(body)["auto_update"] is True
    assert "AUTO_UPDATE=true" in wserver["env"].read_text(encoding="utf-8")
    assert wserver["runtime"].store.get().auto_update is True  # applied live


@pytest.mark.parametrize("header, expected", [
    ("127.0.0.1:8777", "127.0.0.1"),          # IPv4 host:port -> strip port
    ("127.0.0.1", "127.0.0.1"),               # bare IPv4
    ("localhost:8777", "localhost"),          # hostname:port
    ("[::1]:8777", "[::1]"),                  # bracketed IPv6 with port
    ("[::1]", "[::1]"),                        # bracketed IPv6, no port
    ("::1", "::1"),                            # bare IPv6 literal: keep whole, don't split on a colon
    ("", ""),
])
def test_hostname_parsing(header, expected):
    # Regression: a bare "::1" must not be truncated to "::" (which would fail the
    # loopback allowlist). Bracket-less IPv6 has no port, so no :port to strip.
    from aoe2winloss.server import _hostname
    assert _hostname(header) == expected
