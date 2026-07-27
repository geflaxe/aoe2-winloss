"""CLI wiring: load config, start the HTTP server + a background poll loop, log.

Human-readable console logs are the baseline. See the extensionless ``aoe2-winloss``
entry for the spec-cli-tools conformance banner.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

from . import __version__, api, update
from .config import build_config, load_env_file, sync_env_file
from .server import OVERLAY_DIR, make_server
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


def poll_loop(cfg, state, log, stop_event):
    """Continue-on-error loop: poll, fold results, sleep; never crash on a bad poll."""
    while not stop_event.is_set():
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
        stop_event.wait(cfg.poll_interval)


def run(cfg, log):
    state = SessionState(cfg.profile_id, cfg.session_baseline)
    overlay_path = Path(cfg.overlay_file)
    if not overlay_path.is_absolute():
        overlay_path = OVERLAY_DIR / overlay_path
    server = make_server(cfg.bind_host, cfg.port, state, overlay_path)
    stop_event = threading.Event()
    poller = threading.Thread(
        target=poll_loop, args=(cfg, state, log, stop_event), daemon=True
    )
    poller.start()
    if cfg.check_updates:
        threading.Thread(
            target=update.check_for_update, args=(__version__, log), daemon=True
        ).start()
    log.info(
        f"serving overlay '{overlay_path.name}' at http://{cfg.bind_host}:{cfg.port}/ "
        f"(profile {cfg.profile_id}, poll {cfg.poll_interval}s, baseline '{cfg.session_baseline}')"
    )
    log.info("add a Browser source in OBS/Streamlabs pointing at that URL. Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down.")
    finally:
        stop_event.set()
        server.shutdown()
        server.server_close()
    return 0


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
        log.info(f"created {args.env} from template -- edit it to set your AoE2 profile id")
    elif added:
        log.info(f"added new config keys to {args.env}: {', '.join(added)}")
    try:
        cfg = build_config(load_env_file(args.env))
    except (ValueError, KeyError) as exc:
        log.error(f"bad config in {args.env}: {exc}")
        return 2
    try:
        return run(cfg, log)
    except OSError as exc:
        log.error(f"could not start server on {cfg.bind_host}:{cfg.port}: {exc}")
        return 1
