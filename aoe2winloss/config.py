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
from dataclasses import dataclass
from pathlib import Path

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
    """Default values, read from the committed template ``dot.env.example``."""
    return load_env_file(EXAMPLE_ENV)


def parse_bool(value):
    """Parse a config string to a bool. Only explicit truthy words are True, so a
    legitimate 'false' is never mistaken for a default (see AGENTS boolean rule)."""
    return str(value).strip().lower() in ("true", "1", "yes", "on")


def sync_env_file(path):
    """Keep the live config file in step with the template.

    - If ``path`` is missing, seed it from the template.
    - Otherwise append any keys the template has gained since (with the template's
      value), so an older ``.env`` stays complete when the example grows a key.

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
            handle.write("\n# added automatically to match dot.env.example\n")
            for key in missing:
                handle.write(f"{key}={defaults[key]}\n")
    return False, missing


@dataclass
class Config:
    profile_id: int
    port: int
    poll_interval: int
    bind_host: str
    session_baseline: str
    overlay_file: str
    check_updates: bool


def build_config(env):
    """Coerce an already-loaded env mapping into a Config.

    ``env`` is the parsed ``.env`` (seeded from the template), so every key is
    expected to be present -- a missing key raises KeyError, surfaced by the CLI.
    """
    return Config(
        profile_id=int(env["AOE2_PROFILE_ID"]),
        port=int(env["PORT"]),
        poll_interval=int(env["POLL_INTERVAL_SECONDS"]),
        bind_host=env["BIND_HOST"],
        session_baseline=env["SESSION_BASELINE"],
        overlay_file=env["OVERLAY_FILE"],
        check_updates=parse_bool(env["CHECK_UPDATES"]),
    )
