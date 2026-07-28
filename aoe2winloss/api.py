"""The only module that touches the network: fetch recent match history.

Uses the official World's Edge / Relic community endpoint (no auth). Default TLS
verification is kept -- it MUST NOT be weakened.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

from . import __version__

API_BASE = "https://aoe-api.worldsedgelink.com/community/leaderboard/getRecentMatchHistory"
PERSONAL_STAT_BASE = "https://aoe-api.worldsedgelink.com/community/leaderboard/getPersonalStat"
# Public Steam profile XML (no API key); carries the avatar image URLs.
STEAM_PROFILE_XML = "https://steamcommunity.com/profiles/{id64}?xml=1"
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


def _get(url, timeout, opener):
    """GET ``url``, returning ``(body_bytes, content_type)``, or raise ApiError."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    try:
        with open_fn(request, timeout=timeout) as response:
            ctype = response.headers.get("Content-Type", "") if hasattr(response, "headers") else ""
            return response.read(), ctype
    except Exception as exc:  # transport, decode, etc. -- surface as ApiError
        raise ApiError(f"request failed: {exc}") from exc


def _get_json(url, timeout, opener):
    """GET ``url`` and return the decoded JSON payload, or raise ApiError."""
    body, _ = _get(url, timeout, opener)
    try:
        return json.loads(body.decode("utf-8"))
    except Exception as exc:  # decode/parse -- surface as ApiError
        raise ApiError(f"bad JSON response: {exc}") from exc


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


def _stat_groups_by(param, value, timeout, base, opener):
    """GET getPersonalStat filtered by a single query param, return its ``statGroups``.

    ``param`` is the API's lookup field (``profile_ids`` or ``profile_names``) and
    ``value`` its already-encoded list literal, e.g. ``[199325]`` or
    ``["/steam/765..."]``. Raises ApiError on transport failure or a non-success code.
    """
    query = urllib.parse.urlencode({"title": "age2", param: value})
    payload = _get_json(f"{base}?{query}", timeout, opener)
    result = payload.get("result") or {}
    if result.get("code") != 0:
        raise ApiError(f"API returned non-success result: {result}")
    return payload.get("statGroups", []) or []


def _members(stat_groups):
    """Flatten the members across all stat groups into a single list."""
    return [m for group in stat_groups for m in (group.get("members") or [])]


def fetch_personal_stat(profile_id, timeout=15, base=PERSONAL_STAT_BASE, opener=None):
    """Return the ``statGroups`` list for ``profile_id`` (used for name lookup).

    ``opener`` is injectable for tests. Raises ApiError on transport failure or a
    non-success API result code.
    """
    return _stat_groups_by("profile_ids", f"[{int(profile_id)}]", timeout, base, opener)


def profile_id_for_steam(steam_id64, timeout=15, base=PERSONAL_STAT_BASE, opener=None):
    """Return the Relic profile id linked to a Steam id64, or None if none is.

    A Steam id64 maps to *exactly one* AoE2 profile, so this is a unique resolver
    (unlike an alias, which is shared -- see ``resolve``). The API keys a Steam id on a
    ``profile_names`` entry of the form ``/steam/<id64>``.
    """
    groups = _stat_groups_by(
        "profile_names", f'["/steam/{steam_id64}"]', timeout, base, opener
    )
    members = _members(groups)
    return members[0].get("profile_id") if members else None


def _steam_id64_from_name(name):
    """Extract the 17-digit Steam id64 from a member ``name`` like ``/steam/765...``.

    Returns None when the name is absent or not that shape (the API can carry other
    identity forms). getPersonalStat exposes the Steam link here -- there is no
    dedicated field -- which is what lets us fetch a Steam avatar for any profile.
    """
    if not name:
        return None
    tail = str(name).rsplit("/", 1)[-1]
    return tail if tail.isdigit() and len(tail) == 17 else None


def account_for(profile_id, timeout=15, base=PERSONAL_STAT_BASE, opener=None):
    """Return ``(alias, steam_id64)`` for ``profile_id``; either may be None.

    Prefers the member whose ``profile_id`` matches; falls back to the first member.
    Used by the setup page to confirm the account by name and to offer its avatar.
    """
    profile_id = int(profile_id)
    members = _members(fetch_personal_stat(profile_id, timeout=timeout, base=base, opener=opener))
    if not members:
        return (None, None)
    member = next((m for m in members if m.get("profile_id") == profile_id), members[0])
    return (member.get("alias"), _steam_id64_from_name(member.get("name")))


def alias_for(profile_id, timeout=15, base=PERSONAL_STAT_BASE, opener=None):
    """Return the player's display alias for ``profile_id``, or None if not found."""
    return account_for(profile_id, timeout=timeout, base=base, opener=opener)[0]


def steam_avatar_url(steam_id64, timeout=15, opener=None):
    """Return the URL of a Steam account's avatar image (184px), or None.

    Reads the *public* profile XML (``?xml=1``) -- no API key. Returns None for a
    malformed id or when the XML carries no avatar. Raises ApiError on transport
    failure (callers treat the avatar as best-effort and swallow it).
    """
    id64 = str(steam_id64)
    if not (id64.isdigit() and len(id64) == 17):
        return None
    body, _ = _get(STEAM_PROFILE_XML.format(id64=id64), timeout, opener)
    match = re.search(rb"<avatarFull>\s*<!\[CDATA\[(.*?)\]\]>", body, re.S)
    return match.group(1).decode("utf-8").strip() if match else None


def fetch_steam_avatar(steam_id64, timeout=15, opener=None):
    """Return ``(image_bytes, content_type)`` for a Steam avatar, or ``(None, None)``.

    Two hops (profile XML -> avatar image), both to Steam's public CDN. Best-effort:
    a missing avatar yields ``(None, None)``; only a transport error raises ApiError.

    The second-hop URL is not attacker-controlled: it is read from Steam's own profile
    XML (``<avatarFull>``), and this proxy is loopback-gated (see ``server._get_avatar``),
    so it is not a usable open-proxy/SSRF pivot.
    """
    url = steam_avatar_url(steam_id64, timeout=timeout, opener=opener)
    if not url:
        return (None, None)
    body, ctype = _get(url, timeout, opener)
    return (body, ctype or "image/jpeg")
