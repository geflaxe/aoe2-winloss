"""Env-style config, kept deliberately small.

The template ``settings.example.env`` is the single source of default values. The
live config is ``settings.env`` (a plain, visible filename -- no leading dot, so it
is easy to create and edit on Windows). Every key must be present in it; there is
no in-code fallback. Not a JSON interface, so no schema is required here (unlike
/state).
"""

from __future__ import annotations

import os
import shutil
import threading
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_ENV = PACKAGE_ROOT / "settings.example.env"


def parse_env_text(text):
    """Parse ``KEY=VALUE`` lines.

    Tolerates CRLF, blank lines, full-line ``#`` comments and a leading ``export``.
    A value may be quoted ("..." or '...'); anything after the closing quote is
    ignored. An unquoted value may carry a trailing inline comment, which must be
    whitespace-separated (`` #``) so a literal ``#`` inside a value (e.g. a URL
    fragment) is preserved.
    """
    env = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export ") or line.startswith("export\t"):
            line = line[len("export"):].lstrip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value and value[0] in "\"'":
            quote = value[0]
            end = value.find(quote, 1)
            value = value[1:end] if end != -1 else value[1:]
        else:
            for sep in (" #", "\t#"):
                idx = value.find(sep)
                if idx != -1:
                    value = value[:idx]
            value = value.rstrip()
        env[key] = value
    return env


def load_env_file(path):
    """Load an env file into a dict, or {} if it does not exist."""
    p = Path(path)
    if not p.exists():
        return {}
    return parse_env_text(p.read_text(encoding="utf-8"))


def load_defaults():
    """Default values, read from the committed template ``settings.example.env``."""
    return load_env_file(EXAMPLE_ENV)


def parse_bool(value):
    """Parse a config string to a bool. Only explicit truthy words are True, so a
    legitimate 'false' is never mistaken for a default (see AGENTS boolean rule)."""
    return str(value).strip().lower() in ("true", "1", "yes", "on")


def parse_cutoff(value):
    """Parse SESSION_CUTOFF into an epoch-seconds int, or None for automatic mode.

    Blank -> None (automatic: the tool shows your most recent session). Accepts a bare
    epoch (all digits) or an ISO-8601 UTC timestamp (trailing ``Z`` optional). Anything
    unparseable also falls back to None rather than raising, so a hand-edited typo can
    never lock the tool -- it just reverts to automatic (per the migration rule).
    """
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    try:
        iso = text[:-1] if text.endswith("Z") else text
        moment = datetime.fromisoformat(iso)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return int(moment.timestamp())
    except ValueError:
        return None


def format_cutoff(epoch):
    """Render an epoch-seconds cutoff as an ISO-8601 UTC string (e.g. 2026-07-28T18:00:00Z)."""
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sync_env_file(path):
    """Keep the live config file in step with the template.

    - If ``path`` is missing, seed it from the template.
    - Otherwise append any keys the template has gained since (with the template's
      value), so an older ``settings.env`` stays complete when the example grows a key.

    Returns ``(created, added_keys)``: ``created`` is True when the file was newly
    seeded; ``added_keys`` lists keys appended to a pre-existing file.
    """
    p = Path(path)
    if not EXAMPLE_ENV.exists():
        raise FileNotFoundError(f"config template not found: {EXAMPLE_ENV}")
    if not p.exists():
        shutil.copyfile(EXAMPLE_ENV, p)
        return True, []
    defaults = load_defaults()
    existing = load_env_file(p)
    missing = [key for key in defaults if key not in existing]
    if missing:
        with p.open("a", encoding="utf-8") as handle:
            handle.write("\n# added automatically to match settings.example.env\n")
            for key in missing:
                handle.write(f"{key}={defaults[key]}\n")
    return False, missing


def _atomic_write(path, text):
    """Write ``text`` to ``path`` atomically (temp file + os.replace).

    Avoids leaving a half-written config if the process dies mid-write -- the live
    file is either the old content or the complete new content, never a fragment.
    """
    p = Path(path)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)  # atomic on the same filesystem


def update_env_values(path, updates):
    """Set ``KEY=value`` for each key in ``updates``, preserving comments and order.

    Rewrites the matching assignment lines in place and appends any keys not already
    present. Written atomically. Used by the setup page to store the profile id
    without disturbing the rest of the file.
    """
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    remaining = dict(updates)
    out = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key.startswith("export "):
                key = key[len("export "):].strip()
            if key in remaining:
                out.append(f"{key}={remaining.pop(key)}")
                continue
        out.append(line)
    for key, value in remaining.items():
        out.append(f"{key}={value}")
    text = "\n".join(out)
    if not text.endswith("\n"):
        text += "\n"
    _atomic_write(p, text)


def write_env_text(path, text):
    """Validate raw settings.env ``text`` then write it atomically.

    Builds a Config from the parsed text first, so an invalid edit (missing key,
    non-numeric port) raises before the file is touched -- the user can't lock
    themselves out through the raw editor.
    """
    build_config(parse_env_text(text))  # raises ValueError/KeyError on bad input
    _atomic_write(path, text)


@dataclass
class Config:
    profile_id: Optional[int]  # None = not configured yet (blank in the file)
    port: int
    poll_interval: int
    bind_host: str
    session_cutoff: Optional[int]  # epoch seconds; None = automatic (last session)
    session_gap_hours: float
    overlay_file: str
    check_updates: bool
    auto_update: bool

    @property
    def is_configured(self):
        """True once a real profile id has been set (blank id -> not configured)."""
        return self.profile_id is not None


def build_config(env):
    """Coerce an already-loaded env mapping into a Config.

    ``env`` is the parsed ``settings.env`` (seeded from the template), so every key
    is expected to be present -- a missing key raises KeyError, surfaced by the CLI.

    A *blank* ``AOE2_PROFILE_ID`` yields ``profile_id=None`` (not configured yet),
    which is a valid state that routes the user to the setup page. A *non-blank but
    non-numeric* id is a real error and raises ValueError.
    """
    raw_profile_id = str(env["AOE2_PROFILE_ID"]).strip()
    return Config(
        profile_id=int(raw_profile_id) if raw_profile_id else None,
        port=int(env["PORT"]),
        poll_interval=int(env["POLL_INTERVAL_SECONDS"]),
        bind_host=env["BIND_HOST"],
        session_cutoff=parse_cutoff(env["SESSION_CUTOFF"]),
        session_gap_hours=float(env["SESSION_GAP_HOURS"]),
        overlay_file=env["OVERLAY_FILE"],
        check_updates=parse_bool(env["CHECK_UPDATES"]),
        auto_update=parse_bool(env["AUTO_UPDATE"]),
    )


class ConfigStore:
    """Thread-safe holder of the current Config, shared by the poller and server.

    ``reload()`` re-reads the live config file and swaps in a fresh Config, so edits
    made through the web UI take effect without a restart (for the keys that can be
    applied live -- see the CLI's reload handling). ``env_path`` is the file it reads.
    """

    def __init__(self, cfg, env_path):
        self._lock = threading.Lock()
        self._cfg = cfg
        self.env_path = Path(env_path)

    def get(self):
        with self._lock:
            return self._cfg

    def reload(self):
        """Re-read the config file and swap in a new Config.

        Returns ``(new_cfg, changed_keys)``. Raises (ValueError/KeyError) on an
        invalid file, leaving the current config in place.
        """
        new = build_config(load_env_file(self.env_path))  # validate before swapping
        with self._lock:
            old = self._cfg
            self._cfg = new
        changed = [f.name for f in fields(Config)
                   if getattr(old, f.name) != getattr(new, f.name)]
        return new, changed
