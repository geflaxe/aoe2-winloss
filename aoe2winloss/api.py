"""The only module that touches the network: fetch recent match history.

Uses the official World's Edge / Relic community endpoint (no auth). Default TLS
verification is kept -- it MUST NOT be weakened.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

from . import __version__

API_BASE = "https://aoe-api.worldsedgelink.com/community/leaderboard/getRecentMatchHistory"
PERSONAL_STAT_BASE = "https://aoe-api.worldsedgelink.com/community/leaderboard/getPersonalStat"
USER_AGENT = f"aoe2-winloss/{__version__} (+local twitch overlay)"


class ApiError(Exception):
    """Raised when the request fails or the API reports an error."""


def _leaderboard_url(base, profile_id):
    """Build a leaderboard endpoint URL for a single profile id (shared query shape)."""
    query = urllib.parse.urlencode({"title": "age2", "profile_ids": f"[{int(profile_id)}]"})
    return f"{base}?{query}"


def build_url(profile_id, base=API_BASE):
    """Build the getRecentMatchHistory URL for a single profile id."""
    return _leaderboard_url(base, profile_id)


def _get_json(url, timeout, opener):
    """GET ``url`` and return the decoded JSON payload, or raise ApiError."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    try:
        with open_fn(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # transport, decode, etc. -- surface as ApiError
        raise ApiError(f"request failed: {exc}") from exc


def fetch_recent_matches(profile_id, timeout=20, base=API_BASE, opener=None):
    """Return the ``matchHistoryStats`` list for ``profile_id``.

    ``opener`` (a urllib OpenerDirector) is injectable for tests. Raises ApiError
    on transport failure or a non-success API result code.
    """
    payload = _get_json(build_url(profile_id, base), timeout, opener)
    result = payload.get("result") or {}
    if result.get("code") != 0:
        raise ApiError(f"API returned non-success result: {result}")
    return payload.get("matchHistoryStats", []) or []


def fetch_personal_stat(profile_id, timeout=15, base=PERSONAL_STAT_BASE, opener=None):
    """Return the ``statGroups`` list for ``profile_id`` (used for name lookup).

    ``opener`` is injectable for tests. Raises ApiError on transport failure or a
    non-success API result code.
    """
    payload = _get_json(_leaderboard_url(base, profile_id), timeout, opener)
    result = payload.get("result") or {}
    if result.get("code") != 0:
        raise ApiError(f"API returned non-success result: {result}")
    return payload.get("statGroups", []) or []


def alias_for(profile_id, timeout=15, base=PERSONAL_STAT_BASE, opener=None):
    """Return the player's display alias for ``profile_id``, or None if not found.

    Prefers the member entry whose ``profile_id`` matches; falls back to the first
    member present. Used by the setup page to confirm the id belongs to the right
    account before saving.
    """
    profile_id = int(profile_id)
    stat_groups = fetch_personal_stat(profile_id, timeout=timeout, base=base, opener=opener)
    members = [m for group in stat_groups for m in (group.get("members") or [])]
    for member in members:
        if member.get("profile_id") == profile_id:
            return member.get("alias")
    return members[0].get("alias") if members else None
