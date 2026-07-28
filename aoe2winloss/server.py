"""Local HTTP server: overlay + /state, plus the browser setup / config UI.

Serving the overlay from the same origin lets the page fetch 'state' with a
relative URL -- so there is no CORS and no port baked into the HTML. Binds to
localhost only; nothing is exposed to the network.

The setup/config pages add the first *write* surface. A localhost port is still
reachable by any web page the user visits, so those endpoints are guarded:
- a Host-header allowlist (loopback literal) defeats DNS rebinding, and
- an Origin / Sec-Fetch-Site check on writes defeats cross-site POSTs (CSRF).
See ../docs/design.adoc ("Browser configuration" + its threat model).
"""

from __future__ import annotations

import json
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__, api, config, core, resolve, selfupdate, update

# Bundled overlays and the web-UI pages (setup/config). Distinct dirs: overlays are
# stream graphics, webui pages are app control surfaces.
OVERLAY_DIR = Path(__file__).resolve().parent.parent / "overlay"
WEBUI_DIR = Path(__file__).resolve().parent.parent / "webui"

# Hostnames that count as "this machine" for the Host/Origin guards.
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}


def resolve_overlay_path(overlay_file):
    """Map the OVERLAY_FILE config value to a path (relative -> under ``overlay/``)."""
    p = Path(overlay_file)
    return p if p.is_absolute() else OVERLAY_DIR / p


def _hostname(host_header):
    """Extract the hostname from a Host header value, dropping any :port."""
    if not host_header:
        return ""
    # Bracketed IPv6 (e.g. [::1]:8777) keeps its brackets.
    if host_header.startswith("["):
        return host_header.split("]", 1)[0] + "]"
    head, sep, tail = host_header.rpartition(":")
    # Strip a trailing :port only for an IPv4/hostname (no colon left in the head).
    # A bare IPv6 literal like "::1" has colons in the head and no port -> keep it whole.
    if sep and tail.isdigit() and ":" not in head:
        return head
    return host_header


def make_handler(runtime):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"aoe2-winloss/{__version__}"

        # --- response helpers -------------------------------------------------
        def _send(self, code, body, content_type):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code, obj):
            self._send(code, json.dumps(obj).encode("utf-8"),
                       "application/json; charset=utf-8")

        # --- security guards --------------------------------------------------
        def _host_ok(self):
            """Reject requests whose Host isn't a loopback literal (DNS-rebinding guard)."""
            return _hostname(self.headers.get("Host", "")) in LOOPBACK_HOSTS

        def _csrf_ok(self):
            """Reject cross-site writes. Prefer Sec-Fetch-Site; fall back to Origin.

            A browser driven by a malicious page sends Sec-Fetch-Site: cross-site
            (or an Origin on a foreign host) on a POST; non-browser clients (curl,
            tests) send neither and are allowed -- they already run locally.
            """
            site = self.headers.get("Sec-Fetch-Site")
            if site is not None:
                return site in ("same-origin", "same-site", "none")
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            return (urlparse(origin).hostname or "") in LOOPBACK_HOSTS

        def _deny(self):
            self._send(403, b"forbidden", "text/plain; charset=utf-8")

        def _read_json_body(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b""
            if not raw:
                return {}
            try:
                return json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return None

        def _serve_page(self, filename):
            try:
                html = (WEBUI_DIR / filename).read_bytes()
            except OSError:
                self._send(500, b"page missing", "text/plain; charset=utf-8")
                return
            self._send(200, html, "text/html; charset=utf-8")

        # --- routing ----------------------------------------------------------
        def do_GET(self):
            path = self.path.split("?", 1)[0].rstrip("/")
            if path in ("", "/overlay", "/index.html"):
                overlay_path = resolve_overlay_path(runtime.store.get().overlay_file)
                try:
                    html = overlay_path.read_bytes()
                except OSError:
                    self._send(500, b"overlay file missing", "text/plain; charset=utf-8")
                    return
                self._send(200, html, "text/html; charset=utf-8")
            elif path == "/state":
                self._send(200, json.dumps(runtime.state.snapshot()).encode("utf-8"),
                           "application/json; charset=utf-8")
            elif path in ("/dash", "/setup", "/config", "/session", "/api/settings-raw",
                          "/api/avatar", "/api/session", "/api/matches", "/api/update"):
                # Config surface: loopback-only (do not reveal or serve to a rebind).
                if not self._host_ok():
                    return self._deny()
                if path == "/dash":
                    self._serve_page("dashboard.html")
                elif path == "/setup":
                    self._serve_page("setup.html")
                elif path == "/config":
                    self._serve_page("config.html")
                elif path == "/session":
                    self._serve_page("session.html")
                elif path == "/api/avatar":
                    self._get_avatar()
                elif path == "/api/session":
                    self._send_json(200, self._session_payload())
                elif path == "/api/matches":
                    self._get_matches()
                elif path == "/api/update":
                    self._get_update()
                else:
                    self._get_settings_raw()
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

        def do_POST(self):
            path = self.path.split("?", 1)[0].rstrip("/")
            writers = {
                "/api/lookup": self._post_lookup,
                "/api/setup": self._post_setup,
                "/api/settings-raw": self._post_settings_raw,
                "/api/session/reset": self._post_session_reset,
                "/api/session/recover": self._post_session_recover,
                "/api/session/cutoff": self._post_session_cutoff,
                "/api/update/apply": self._post_update_apply,
                "/api/update/auto": self._post_update_auto,
            }
            if path not in writers:
                return self._send(404, b"not found", "text/plain; charset=utf-8")
            if not self._host_ok() or not self._csrf_ok():
                return self._deny()
            body = self._read_json_body()
            if body is None:
                return self._send_json(400, {"error": "invalid JSON body"})
            writers[path](body)

        # --- endpoint handlers ------------------------------------------------
        def _post_lookup(self, body):
            # Accept a free-form paste (id / Steam URL or id64 / aoe2companion link);
            # fall back to the legacy numeric ``profile_id`` field. resolve turns it
            # into a single Relic id, then the alias lookup confirms the account.
            raw = body.get("query")
            if raw is None:
                raw = str(body.get("profile_id", ""))
            try:
                pid = resolve.resolve_profile_id(raw)
                alias, steam_id = api.account_for(pid)
            except resolve.ResolveError as exc:
                return self._send_json(400, {"error": str(exc)})
            except api.ApiError as exc:
                return self._send_json(502, {"error": f"lookup failed: {exc}"})
            if alias is None:
                return self._send_json(404, {"error": "no player found for that id"})
            payload = {"profile_id": pid, "alias": alias}
            if steam_id:  # lets the page request the avatar via /api/avatar
                payload["steam_id"] = steam_id
            self._send_json(200, payload)

        def _get_avatar(self):
            """Proxy a Steam avatar image so the setup page stays same-origin.

            The webui pages make no third-party requests (see docs/design.adoc); the
            server does the outbound fetch instead. Best-effort: any failure is a plain
            non-200 and the page simply omits the picture.
            """
            steam_id = (parse_qs(urlparse(self.path).query).get("steam_id") or [""])[0]
            if not (steam_id.isdigit() and len(steam_id) == 17):
                return self._send(400, b"bad steam id", "text/plain; charset=utf-8")
            try:
                image, content_type = api.fetch_steam_avatar(steam_id)
            except api.ApiError:
                return self._send(502, b"avatar unavailable", "text/plain; charset=utf-8")
            if image is None:
                return self._send(404, b"no avatar", "text/plain; charset=utf-8")
            self._send(200, image, content_type)

        def _post_setup(self, body):
            pid = str(body.get("profile_id", "")).strip()
            if not pid.isdigit():
                return self._send_json(400, {"error": "profile id must be a number"})
            config.update_env_values(runtime.store.env_path, {"AOE2_PROFILE_ID": pid})
            try:
                _, _, restart_keys = runtime.reload()
            except (ValueError, KeyError) as exc:
                return self._send_json(400, {"error": f"config invalid after save: {exc}"})
            self._send_json(200, {"ok": True, "profile_id": int(pid),
                                  "restart_keys": restart_keys})

        def _get_settings_raw(self):
            path = Path(runtime.store.env_path)
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            self._send_json(200, {"text": text})

        def _post_settings_raw(self, body):
            text = body.get("text")
            if not isinstance(text, str):
                return self._send_json(400, {"error": "missing 'text'"})
            try:
                config.write_env_text(runtime.store.env_path, text)
            except (ValueError, KeyError) as exc:
                return self._send_json(400, {"error": f"invalid config: {exc}"})
            _, _, restart_keys = runtime.reload()
            self._send_json(200, {"ok": True, "restart_keys": restart_keys})

        # --- session controls -------------------------------------------------
        def _session_payload(self):
            """Current session: mode (auto vs frozen cutoff), the gap, and live stats."""
            cfg = runtime.store.get()
            snap = runtime.state.snapshot()
            auto = cfg.session_cutoff is None
            return {
                "auto": auto,
                "cutoff": None if auto else config.format_cutoff(cfg.session_cutoff),
                "gap_hours": cfg.session_gap_hours,
                "wins": snap["wins"], "losses": snap["losses"],
                "winRate": snap["winRate"], "streak": snap["streak"],
                "eloDelta": snap["eloDelta"], "currentRating": snap["currentRating"],
                "session_started": snap["session_started"],
                "api_ok": snap["api_ok"], "profile_id": snap["profile_id"],
            }

        def _get_matches(self):
            """Recent ranked matches (proxied) for the timeline: time, outcome, rating."""
            cfg = runtime.store.get()
            if not cfg.is_configured:
                return self._send_json(200, {"matches": [], "gap_hours": cfg.session_gap_hours,
                                             "cutoff": None})
            try:
                raw = api.fetch_recent_matches(cfg.profile_id)
            except api.ApiError as exc:
                return self._send_json(502, {"error": f"could not load matches: {exc}"})
            out = []
            for match in core.ranked_results(raw, cfg.profile_id):
                member = core.member_for(match, cfg.profile_id)
                out.append({
                    "id": core.match_id(match),
                    "completiontime": match.get("completiontime"),
                    "outcome": core.classify(member),        # 'win' / 'loss'
                    "rating": member.get("newrating"),
                    "delta": core.elo_delta(member),
                })
            out.sort(key=lambda row: row["completiontime"] or 0)
            self._send_json(200, {
                "matches": out, "gap_hours": cfg.session_gap_hours,
                "cutoff": self._session_payload()["cutoff"],
            })

        def _write_cutoff(self, value_str):
            """Persist SESSION_CUTOFF (''=auto) and apply it live, then echo the session."""
            config.update_env_values(runtime.store.env_path, {"SESSION_CUTOFF": value_str})
            try:
                runtime.reload()
            except (ValueError, KeyError) as exc:
                return self._send_json(400, {"error": f"config invalid after save: {exc}"})
            self._send_json(200, self._session_payload())

        def _post_session_reset(self, body):
            # Start fresh: freeze the cutoff at now -> a new session begins here.
            self._write_cutoff(config.format_cutoff(int(time.time())))

        def _post_session_recover(self, body):
            # Recover: back to automatic (blank) -> show the last detected session again.
            self._write_cutoff("")

        def _post_session_cutoff(self, body):
            # Manual pick (timeline): a cutoff (ISO or epoch), or null/empty for automatic.
            value = body.get("cutoff")
            if value in (None, ""):
                return self._write_cutoff("")
            epoch = config.parse_cutoff(str(value))
            if epoch is None:
                return self._send_json(400, {"error": "invalid cutoff"})
            self._write_cutoff(config.format_cutoff(epoch))

        # --- update controls --------------------------------------------------
        def _get_update(self):
            """Report update status for the /config page (see schema/update.schema.json).

            ``?force=1`` bypasses the check cache -- the page's "Check now" button uses it.
            """
            cfg = runtime.store.get()
            force = bool(parse_qs(urlparse(self.path).query).get("force"))
            info, err = selfupdate.check(__version__, force=force)
            channel = (info or {}).get("html_url") \
                or f"https://github.com/{update.GITHUB_REPO}/releases"
            self._send_json(200, {
                "current": __version__,
                "latest": info["tag"] if info else None,
                "available": bool(info),
                "bundled": selfupdate.is_bundled(),
                "auto_update": cfg.auto_update,
                "channel_url": channel,
                "error": err,
            })

        def _post_update_apply(self, body):
            # Download + verify a newer bundle, then hand off to the detached updater and
            # shut down so it can overwrite the (now unlocked) files and relaunch.
            if not selfupdate.is_bundled():
                return self._send_json(400, {
                    "error": "not a bundled install -- update via git, or download the "
                             "latest zip from the Releases page"})
            info, err = selfupdate.check(__version__, force=True)
            if not info:
                if err:
                    return self._send_json(502, {"error": f"could not check for updates: {err}"})
                return self._send_json(409, {"error": "already up to date"})
            try:
                staging = Path(tempfile.mkdtemp(prefix="aoe2wl-dl-"))
                zip_path = staging / Path(info["asset_url"]).name
                selfupdate.download(info["asset_url"], zip_path, info.get("size"))
                selfupdate.verify(zip_path, info["tag"], info.get("sha256"))
                selfupdate.stage_and_spawn(zip_path, info["tag"], runtime.log)
            except Exception as exc:  # noqa: BLE001 -- surface any failure, keep running
                return self._send_json(502, {"error": f"update failed: {exc}"})
            runtime.updating.set()  # -> CLI exits with RESTART_EXIT_CODE (launcher closes)
            self._send_json(200, {"ok": True, "applying": True, "tag": info["tag"]})
            selfupdate.schedule_restart(self.server)  # exit so the updater can proceed

        def _post_update_auto(self, body):
            # Toggle AUTO_UPDATE (apply-on-startup) and apply it live.
            enabled = bool(body.get("enabled"))
            config.update_env_values(runtime.store.env_path,
                                     {"AUTO_UPDATE": "true" if enabled else "false"})
            try:
                runtime.reload()
            except (ValueError, KeyError) as exc:
                return self._send_json(400, {"error": f"config invalid after save: {exc}"})
            self._send_json(200, {"ok": True, "auto_update": enabled})

        def log_message(self, *args):
            # Silence the default per-request stderr access log; the poller logs instead.
            pass

    return Handler


def make_server(bind_host, port, runtime):
    """Create (but do not start) a ThreadingHTTPServer bound to ``runtime``."""
    return ThreadingHTTPServer((bind_host, port), make_handler(runtime))
