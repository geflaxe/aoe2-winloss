"""Turn a pasted 'profile source' into the one Relic profile id the API needs.

A streamer rarely has the bare Relic id (the integer ``aoe2winloss.api`` is keyed
on); they have a name, a Steam login, or a tracker-page URL. The setup page takes a
free-form string and this module classifies it and resolves it to a single profile,
or raises :class:`ResolveError` with a message meant for the user.

Which sources resolve (and why some cannot) is recorded in
``docs/design.adoc`` -> "Profile identification & sources"; the live probe
``scripts/check_profile_sources.py`` keeps that record honest. Scope here is the
sources that give a *unique* answer with a simple parse:

- a bare Relic id;
- a Steam id64, raw or in a ``steamcommunity.com/profiles/<id64>`` URL (mapped to a
  unique profile via the official API);
- an ``aoe2companion.com/players/<id>`` (or ``/api/profiles/<id>``) URL, whose number
  *is* the Relic id.

Steam *vanity* URLs and aoe2insights links are deliberately out of scope and return a
helpful message pointing at a path that works. Classification is pure (no network);
only the Steam-id64 -> Relic-id step calls the API (``opener`` injectable for tests).
"""

from __future__ import annotations

import re

from . import api

# A Steam individual account id64 is 17 digits; a Relic profile id is a far smaller
# integer, so digit length cleanly disambiguates the two.
_STEAM_PROFILES_URL = re.compile(r"steamcommunity\.com/profiles/(\d{17})", re.I)
_STEAM_VANITY_URL = re.compile(r"steamcommunity\.com/id/[^/?#\s]+", re.I)
_COMPANION_URL = re.compile(r"aoe2companion\.com/(?:players|api/profiles)/(\d+)", re.I)
_INSIGHTS_URL = re.compile(r"aoe2insights\.com/user/\d+", re.I)
_STEAM_ID64 = re.compile(r"\d{17}\Z")
_RELIC_ID = re.compile(r"\d{1,16}\Z")


class ResolveError(Exception):
    """A pasted source could not be turned into a Relic id. Message is user-facing."""


def parse_source(text):
    """Classify a pasted string without touching the network.

    Returns ``("relic", id_int)`` or ``("steam", id64_str)``. Raises
    :class:`ResolveError` (with guidance) for sources we do not auto-resolve. Order
    matters: URL hosts are matched before bare numbers, and a 17-digit Steam id64
    before a shorter Relic id.
    """
    s = (text or "").strip()
    if not s:
        raise ResolveError(
            "Enter a profile id, a Steam profile URL, or an aoe2companion link."
        )
    # URLs first -- a URL carries digits that are not a bare id.
    m = _STEAM_PROFILES_URL.search(s)
    if m:
        return ("steam", m.group(1))
    if _STEAM_VANITY_URL.search(s):
        raise ResolveError(
            "That is a Steam custom URL. Open the profile in Steam, switch to the "
            "steamcommunity.com/profiles/<number> address and paste that "
            "(or paste your Relic id)."
        )
    m = _COMPANION_URL.search(s)
    if m:
        return ("relic", int(m.group(1)))
    if _INSIGHTS_URL.search(s):
        raise ResolveError(
            "An aoe2insights link can't be used directly -- the number in it is not "
            "your Relic id. Open the page and paste the Relic ID shown on the page."
        )
    # Bare numbers: 17 digits -> Steam id64; shorter -> Relic id.
    if _STEAM_ID64.match(s):
        return ("steam", s)
    if _RELIC_ID.match(s):
        return ("relic", int(s))
    raise ResolveError(
        "Could not read that. Paste your Relic profile id, a Steam profile URL, or an "
        "aoe2companion link."
    )


def resolve_profile_id(text, opener=None):
    """Resolve a pasted source to a Relic profile id (int).

    Raises :class:`ResolveError` (user-facing) when it cannot; ``api.ApiError``
    propagates on a transport failure. Confirming the id belongs to the right account
    (the alias name-lookup) stays with the caller -- this returns the id only.
    """
    kind, value = parse_source(text)
    if kind == "relic":
        return value
    pid = api.profile_id_for_steam(value, opener=opener)
    if pid is None:
        raise ResolveError("No AoE2 profile is linked to that Steam account.")
    return pid
