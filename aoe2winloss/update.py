"""Optional update check: on startup, see whether a newer GitHub release exists.

Notify-only -- it never downloads or modifies anything. Non-blocking and
fail-silent: it must never delay startup or crash the tool. Gated by the
CHECK_UPDATES config and intended to run in a background daemon thread.
"""

from __future__ import annotations

import json
import urllib.request

# The published repository this build checks against.
GITHUB_REPO = "geflaxe/aoe2-winloss"

RELEASES_API = "https://api.github.com/repos/{repo}/releases/latest"
USER_AGENT = "aoe2-winloss-updatecheck"


def _version_tuple(text):
    """Parse 'v1.2.3' / '1.2.3' into a semver (major, minor, patch) tuple for comparison.

    Stops at the first non-numeric component, so pre-release suffixes are ignored
    rather than mis-compared. The result is normalised to three components (missing
    ones default to 0), so '2.0' and '2.0.0' compare equal instead of the shorter
    tuple sorting as "less" -- versions are semver everywhere.
    """
    text = (text or "").strip().lstrip("vV")
    parts = []
    for chunk in text.split("."):
        digits = ""
        for ch in chunk:
            if ch.isdigit():
                digits += ch
            else:
                break
        if digits == "":
            break
        parts.append(int(digits))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def latest_release(repo=GITHUB_REPO, timeout=6):
    """Return (tag, html_url) for the latest release, or None if unavailable."""
    url = RELEASES_API.format(repo=repo)
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    tag = data.get("tag_name")
    if not tag:
        return None
    return tag, data.get("html_url") or f"https://github.com/{repo}/releases"


def check_for_update(current_version, log, repo=GITHUB_REPO, timeout=6):
    """Log a notice if a release newer than ``current_version`` is available.

    Fail-silent: any error (offline, 404, parse) is swallowed so the running tool
    is never affected.
    """
    try:
        result = latest_release(repo=repo, timeout=timeout)
        if result is None:
            return
        tag, url = result
        if _version_tuple(tag) > _version_tuple(current_version):
            log.info(f"update available: {tag} (you have {current_version}) -- {url}")
    except Exception:
        # Never let an update check disturb the tool.
        pass
