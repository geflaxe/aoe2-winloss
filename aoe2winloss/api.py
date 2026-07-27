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
USER_AGENT = f"aoe2-winloss/{__version__} (+local twitch overlay)"


class ApiError(Exception):
    """Raised when the match-history request fails or the API reports an error."""


def build_url(profile_id, base=API_BASE):
    """Build the getRecentMatchHistory URL for a single profile id."""
    query = urllib.parse.urlencode({"title": "age2", "profile_ids": f"[{int(profile_id)}]"})
    return f"{base}?{query}"


def fetch_recent_matches(profile_id, timeout=20, base=API_BASE, opener=None):
    """Return the ``matchHistoryStats`` list for ``profile_id``.

    ``opener`` (a urllib OpenerDirector) is injectable for tests. Raises ApiError
    on transport failure or a non-success API result code.
    """
    url = build_url(profile_id, base)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    try:
        with open_fn(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # transport, decode, etc. -- surface as ApiError
        raise ApiError(f"request failed: {exc}") from exc

    result = payload.get("result") or {}
    if result.get("code") != 0:
        raise ApiError(f"API returned non-success result: {result}")
    return payload.get("matchHistoryStats", []) or []
