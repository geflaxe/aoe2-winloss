"""Optional update check: on startup, see whether a newer GitHub release exists.

Notify-only -- it never downloads or modifies anything. Non-blocking and
fail-silent: it must never delay startup or crash the tool. Gated by the
CHECK_UPDATES config and intended to run in a background daemon thread.
"""

from __future__ import annotations

import json
import re
import urllib.request

# The published repository this build checks against.
GITHUB_REPO = "geflaxe/aoe2-winloss"

RELEASES_API = "https://api.github.com/repos/{repo}/releases/latest"
USER_AGENT = "aoe2-winloss-updatecheck"

# The Windows no-install bundle asset (see packaging/build-windows-bundle.sh).
_WIN_ASSET_RE = re.compile(r"aoe2-winloss-win-v.*\.zip$", re.I)
_SUMS_NAMES = ("sha256sums", "sha256sums.txt")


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


def _release_json(repo=GITHUB_REPO, timeout=6, opener=None):
    """GET the latest-release JSON from GitHub. ``opener`` is injectable for tests."""
    url = RELEASES_API.format(repo=repo)
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    )
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    with open_fn(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def latest_release(repo=GITHUB_REPO, timeout=6):
    """Return (tag, html_url) for the latest release, or None if unavailable."""
    data = _release_json(repo, timeout)
    tag = data.get("tag_name")
    if not tag:
        return None
    return tag, data.get("html_url") or f"https://github.com/{repo}/releases"


def _find_win_asset(data):
    """Return the Windows-bundle release asset dict, or None."""
    for asset in data.get("assets") or []:
        if _WIN_ASSET_RE.search(asset.get("name") or ""):
            return asset
    return None


def _sha256_for(data, asset_name, timeout=6, opener=None):
    """Best-effort SHA-256 for ``asset_name`` from a SHA256SUMS release asset, or None.

    This is a *corruption* check only, not an authenticity control: an attacker who can
    replace the zip can edit the sums file too (see the "signed releases" TODO). Its value
    is catching a truncated/garbled download before we tear down and extract.
    """
    sums = next((a for a in (data.get("assets") or [])
                 if (a.get("name") or "").lower() in _SUMS_NAMES), None)
    if not sums or not sums.get("browser_download_url"):
        return None
    try:
        request = urllib.request.Request(
            sums["browser_download_url"], headers={"User-Agent": USER_AGENT})
        open_fn = opener.open if opener is not None else urllib.request.urlopen
        with open_fn(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
    except Exception:
        return None
    for line in body.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == asset_name:
            return parts[0].lower()
    return None


def available_update(current, repo=GITHUB_REPO, timeout=6, opener=None):
    """Return details of a newer release's Windows bundle, or None.

    ``None`` when the latest release is not newer than ``current`` or carries no Windows
    asset. Otherwise a dict: ``tag``, ``asset_url``, ``size`` (may be None), ``sha256``
    (may be None), ``html_url``. Raises on a network/parse failure (callers decide how to
    surface it).
    """
    data = _release_json(repo, timeout, opener)
    tag = data.get("tag_name")
    if not tag or _version_tuple(tag) <= _version_tuple(current):
        return None
    asset = _find_win_asset(data)
    if not asset or not asset.get("browser_download_url"):
        return None
    return {
        "tag": tag,
        "asset_url": asset["browser_download_url"],
        "size": asset.get("size"),
        "sha256": _sha256_for(data, asset.get("name") or "", timeout, opener),
        "html_url": data.get("html_url") or f"https://github.com/{repo}/releases",
    }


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
