"""Local HTTP server: serves the overlay page and the /state JSON payload.

Serving the overlay from the same origin lets the page fetch 'state' with a
relative URL -- so there is no CORS and no port baked into the HTML. Binds to
localhost only; nothing is exposed to the network.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__

# Default location for bundled overlays; the served file is chosen via config.
OVERLAY_DIR = Path(__file__).resolve().parent.parent / "overlay"


def resolve_overlay_path(overlay_file):
    """Map the OVERLAY_FILE config value to a path (relative -> under ``overlay/``)."""
    p = Path(overlay_file)
    return p if p.is_absolute() else OVERLAY_DIR / p


def make_handler(runtime):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"aoe2-winloss/{__version__}"

        def _send(self, code, body, content_type):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0].rstrip("/")
            if path in ("", "/overlay", "/index.html"):
                # Resolve per request from the live config, so both editing the served
                # file and switching OVERLAY_FILE take effect with no restart.
                overlay_path = resolve_overlay_path(runtime.store.get().overlay_file)
                try:
                    html = overlay_path.read_bytes()
                except OSError:
                    self._send(500, b"overlay file missing", "text/plain; charset=utf-8")
                    return
                self._send(200, html, "text/html; charset=utf-8")
            elif path == "/state":
                body = json.dumps(runtime.state.snapshot()).encode("utf-8")
                self._send(200, body, "application/json; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

        def log_message(self, *args):
            # Silence the default per-request stderr access log; the poller logs instead.
            pass

    return Handler


def make_server(bind_host, port, runtime):
    """Create (but do not start) a ThreadingHTTPServer bound to ``runtime``."""
    return ThreadingHTTPServer((bind_host, port), make_handler(runtime))
