"""CLI wiring: load config, start the HTTP server + a background poll loop, log.

Human-readable console logs are the baseline. See the extensionless ``aoe2-winloss``
entry for the spec-cli-tools conformance banner.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import __version__, api, selfupdate, update
from .config import ConfigStore, build_config, format_cutoff, load_env_file, sync_env_file
from .runtime import Runtime
from .server import make_server
from .state import SessionState

DEFAULT_ENV = Path(__file__).resolve().parent.parent / "settings.env"


class Logger:
    def __init__(self, quiet):
        self.quiet = quiet

    @staticmethod
    def _stamp():
        return time.strftime("%Y-%m-%d %H:%M:%S")

    def info(self, message):
        if not self.quiet:
            print(f"[{self._stamp()}] {message}", flush=True)

    def error(self, message):
        # Errors surface even under --quiet.
        print(f"[{self._stamp()}] ERROR: {message}", file=sys.stderr, flush=True)


def poll_loop(runtime):
    """Continue-on-error loop: poll, fold results, sleep; never crash on a bad poll.

    Reads the profile id / interval from the live config each pass, so a config
    change applies without a restart. While unconfigured (no profile id) it idles
    until the setup page provides one (which pokes the loop awake).
    """
    store, state, log = runtime.store, runtime.state, runtime.log
    stop, poke = runtime.stop_event, runtime.poke_event
    warned_unconfigured = False
    while not stop.is_set():
        cfg = store.get()
        if cfg.is_configured:
            warned_unconfigured = False
            try:
                matches = api.fetch_recent_matches(cfg.profile_id)
                state.apply_poll(matches)
                snap = state.snapshot()
                log.info(
                    f"poll ok: W {snap['wins']} - L {snap['losses']} "
                    f"- ELO {snap['eloDelta']:+d} ({len(matches)} matches seen)"
                )
            except Exception as exc:  # noqa: BLE001 -- resilience is the point here
                state.mark_poll_failed()
                log.error(f"poll failed (will retry): {exc}")
        elif not warned_unconfigured:
            log.info("no profile id set yet -- open the setup page to configure it.")
            warned_unconfigured = True
        # Sleep out the interval, but wake early when poked (config change / shutdown).
        poke.wait(cfg.poll_interval)
        poke.clear()


def _maybe_auto_update(log):
    """If AUTO_UPDATE is on and this is a bundled install, apply a newer release and exit.

    Fail-safe: any problem (offline, verify fails, not bundled) is logged and returns
    False, so the app just starts normally on the current version. On success it stages
    the detached updater and returns True -- the caller exits so the updater can relaunch.
    """
    if not selfupdate.is_bundled():
        return False
    try:
        info, err = selfupdate.check(__version__, force=True)
        if err and not info:
            log.info(f"update check skipped: {err}")
            return False
        if not info:
            return False
        log.info(f"update {info['tag']} available -- installing, then restarting…")
        tmp_zip = Path(tempfile.mkdtemp(prefix="aoe2wl-dl-")) / Path(info["asset_url"]).name
        selfupdate.download(info["asset_url"], tmp_zip, info.get("size"))
        selfupdate.verify(tmp_zip, info["tag"], info.get("sha256"))
        selfupdate.stage_and_spawn(tmp_zip, info["tag"], log)
        return True
    except Exception as exc:  # noqa: BLE001 -- never let auto-update block startup
        log.error(f"auto-update skipped: {exc}")
        return False


def _open_browser(url, log):
    """Best-effort: open the setup page in the user's browser. Never fatal."""
    try:
        import webbrowser
        if webbrowser.open(url):
            log.info("opened the setup page in your browser.")
    except Exception:  # noqa: BLE001 -- the URL is already logged; opening is a nicety
        pass


def run(runtime, log, open_browser):
    cfg = runtime.store.get()
    server = make_server(cfg.bind_host, cfg.port, runtime)
    threading.Thread(target=poll_loop, args=(runtime,), daemon=True).start()
    if cfg.check_updates:
        threading.Thread(
            target=update.check_for_update, args=(__version__, log), daemon=True
        ).start()
    base_url = f"http://{cfg.bind_host}:{cfg.port}/"
    if cfg.is_configured:
        session = ("auto (last session)" if cfg.session_cutoff is None
                   else f"since {format_cutoff(cfg.session_cutoff)}")
        dash_url = base_url + "dash"
        log.info(
            f"serving overlay '{cfg.overlay_file}' at {base_url}overlay "
            f"(profile {cfg.profile_id}, poll {cfg.poll_interval}s, session {session})"
        )
        log.info(f"open the dashboard to manage it and add it to OBS/Streamlabs: {dash_url}")
        log.info("Ctrl+C to stop.")
        if open_browser:
            _open_browser(dash_url, log)
    else:
        setup_url = base_url + "setup"
        log.info(f"not configured yet -- open {setup_url} to enter your AoE2 profile id.")
        if open_browser:
            _open_browser(setup_url, log)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down.")
    finally:
        runtime.stop_event.set()
        runtime.poke_event.set()  # wake the poller so it exits promptly
        server.shutdown()
        server.server_close()
    # A self-update (the /config "Update now" button) shuts the server down to restart on
    # the new version: signal that with a distinct exit code so the launcher closes rather
    # than pausing while the staged updater relaunches.
    return selfupdate.RESTART_EXIT_CODE if runtime.updating.is_set() else 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="aoe2-winloss",
        description="Local session win/loss counter overlay for AoE2 Twitch streams.",
    )
    parser.add_argument(
        "--version", action="version", version=f"aoe2-winloss {__version__}"
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true",
        help="Suppress informational output (errors are still shown).",
    )
    parser.add_argument(
        "--no-browser", action="store_true",
        help="Do not auto-open the setup page in a browser on first run.",
    )
    parser.add_argument(
        "--env", default=str(DEFAULT_ENV),
        help="Path to the settings.env config file (default: alongside the tool).",
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    log = Logger(args.quiet)
    try:
        created, added = sync_env_file(args.env)
    except OSError as exc:
        log.error(f"could not prepare config {args.env}: {exc}")
        return 2
    if created:
        log.info(f"created {args.env} from template.")
    elif added:
        log.info(f"added new config keys to {args.env}: {', '.join(added)}")
    try:
        cfg = build_config(load_env_file(args.env))
    except (ValueError, KeyError) as exc:
        log.error(f"bad config in {args.env}: {exc}")
        return 2
    if cfg.auto_update and _maybe_auto_update(log):
        # The staged updater will overwrite the install and relaunch; exit with the
        # restart code so the launcher closes its window instead of pausing.
        return selfupdate.RESTART_EXIT_CODE
    store = ConfigStore(cfg, args.env)
    state = SessionState(cfg.profile_id, cfg.session_cutoff, cfg.session_gap_hours * 3600)
    runtime = Runtime(store, state, log)
    # Open the browser on startup so users never memorise the URL: the dashboard when
    # configured, the setup page on first run. --no-browser suppresses it.
    open_browser = not args.no_browser
    try:
        return run(runtime, log, open_browser)
    except OSError as exc:
        log.error(f"could not start server on {cfg.bind_host}:{cfg.port}: {exc}")
        return 1
