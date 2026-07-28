#!/usr/bin/env python3
"""Re-runnable probe: can we still turn each 'profile source' into a Relic id?

Background
----------
The tool needs exactly one datum -- the *Relic profile id* (the integer the
worldsedgelink API is keyed on; see ``aoe2winloss/api.py``). A streamer rarely
has that number to hand; they have a name, a Steam login, or a tracker page URL.
The planned "profile selection by URL/name" feature (see docs/TODO.adoc) must
reduce whatever they paste to that id.

This script is the regression check behind that feature: for each known source it
tries to extract/resolve the Relic id and compares the outcome to what we
*documented* in docs/design.adoc (section "Profile identification & sources").
It flags when reality diverges -- e.g. a tracker changes its URL scheme, the API
drops a lookup mode, or aoe2insights stops blocking scrapers. It is NOT a unit
test (it hits the live network); run it by hand:

    python3 scripts/check_profile_sources.py

Everything is checked against one public profile: the pro player *Hera*
(Relic id 199325), the same account the recorded test fixtures use. Stdlib only.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass

# --- ground truth (public profile: Hera) -------------------------------------
EXPECTED_RELIC = 199325
EXPECTED_STEAM64 = "76561198449406083"
EXPECTED_ALIAS = "VIT | Hera"  # aliases are NOT unique -- see the 'alias' source

# Same endpoint aoe2winloss/api.py uses. A Steam id64 is passed as a "name" of the
# form /steam/<id64>; the API maps it to exactly one profile.
PERSONAL_STAT = "https://aoe-api.worldsedgelink.com/community/leaderboard/getPersonalStat"
USER_AGENT = "aoe2-winloss/check-profile-sources (+local dev probe)"
TIMEOUT = 20

# Documented outcome for each source (what design.adoc records today).
RESOLVES = "RESOLVES"    # yields the one correct Relic id
AMBIGUOUS = "AMBIGUOUS"  # yields several candidates; correct one is among them
UNSAFE = "UNSAFE"        # URL carries a number that is NOT the Relic id
BLOCKED = "BLOCKED"      # page cannot be fetched server-side (bot protection)


def _get(url):
    """GET a URL, returning (status_code, body_bytes). Never raises for HTTP errors."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _personal_stat(param, value):
    """Query getPersonalStat by a single param (profile_ids / aliases / profile_names).

    Returns the list of member dicts across all statGroups.
    """
    query = urllib.parse.urlencode({"title": "age2", param: value})
    status, body = _get(f"{PERSONAL_STAT}?{query}")
    payload = json.loads(body.decode("utf-8"))
    return [m for g in payload.get("statGroups", []) for m in (g.get("members") or [])]


# --- per-source resolvers -----------------------------------------------------
# Each returns (outcome, detail) where outcome is one of the constants above and
# detail is a short human string (usually the resolved id or a candidate count).

def src_relic_literal():
    """A bare Relic id typed as-is -- the trivial baseline (offline)."""
    m = re.fullmatch(r"\s*(\d+)\s*", "199325")
    rid = int(m.group(1)) if m else None
    return (RESOLVES if rid == EXPECTED_RELIC else "CHANGED", f"id={rid}")


def src_aoe2companion_url():
    """aoe2companion web URL embeds the Relic id directly: /players/<relic_id>."""
    url = "https://www.aoe2companion.com/players/199325"
    m = re.search(r"/players/(\d+)", url)
    rid = int(m.group(1)) if m else None
    status, _ = _get(url)
    ok = rid == EXPECTED_RELIC and status == 200
    return (RESOLVES if ok else "CHANGED", f"id={rid}, page HTTP {status}")


def src_aoe2companion_api():
    """aoe2companion JSON API confirms the id (and exposes the steam mapping)."""
    status, body = _get("https://data.aoe2companion.com/api/profiles/199325")
    data = json.loads(body.decode("utf-8")) if status == 200 else {}
    rid = data.get("profileId")
    return (RESOLVES if rid == EXPECTED_RELIC else "CHANGED",
            f"profileId={rid}, steamId={data.get('steamId')}")


def src_steam_profiles_url():
    """Steam /profiles/<id64> URL: id64 is in the URL, API maps it to the Relic id."""
    url = f"https://steamcommunity.com/profiles/{EXPECTED_STEAM64}"
    m = re.search(r"/profiles/(\d{17})", url)
    id64 = m.group(1) if m else None
    members = _personal_stat("profile_names", f'["/steam/{id64}"]') if id64 else []
    rid = members[0].get("profile_id") if len(members) == 1 else None
    return (RESOLVES if rid == EXPECTED_RELIC else "CHANGED", f"id64={id64} -> id={rid}")


def src_steam_vanity_page():
    """Steam /id/<vanity> URL: no id64 in the URL, but the page embeds it.

    Demonstrates 'parse from the site' for Steam -- the profile HTML carries
    "steamid":"<id64>" (in g_rgProfileData), which the API then maps to the Relic id.
    """
    status, body = _get(f"https://steamcommunity.com/profiles/{EXPECTED_STEAM64}")
    html = body.decode("utf-8", "replace")
    m = re.search(r'"steamid":"(\d{17})"', html)
    id64 = m.group(1) if m else None
    members = _personal_stat("profile_names", f'["/steam/{id64}"]') if id64 else []
    rid = members[0].get("profile_id") if len(members) == 1 else None
    ok = status == 200 and rid == EXPECTED_RELIC
    return (RESOLVES if ok else "CHANGED", f"parsed id64={id64} -> id={rid}")


def src_official_api_steam():
    """Official API, Steam id64 -> exactly one profile (the clean, unique resolver)."""
    members = _personal_stat("profile_names", f'["/steam/{EXPECTED_STEAM64}"]')
    rid = members[0].get("profile_id") if len(members) == 1 else None
    return (RESOLVES if rid == EXPECTED_RELIC else "CHANGED",
            f"{len(members)} member(s) -> id={rid}")


def src_official_api_alias():
    """Official API, alias -> MANY candidates. Correct id must be among them.

    Aliases are not unique (name + clan tag are reused), so this can only feed a
    'pick from a list, then confirm' flow -- never an automatic single answer.
    """
    members = _personal_stat("aliases", f'["{EXPECTED_ALIAS}"]')
    ids = [m.get("profile_id") for m in members]
    present = EXPECTED_RELIC in ids
    outcome = AMBIGUOUS if (present and len(ids) > 1) else \
        (RESOLVES if present else "CHANGED")
    return (outcome, f"{len(ids)} candidate(s), target present={present}")


def src_aoe2insights_url():
    """aoe2insights /user/<N>/: N is aoe2insights' OWN id, NOT the Relic id.

    And the page is Cloudflare-protected, so we cannot scrape the Relic id off it
    server-side either. Documented as UNSAFE (URL number) + BLOCKED (page). We
    verify it is *still* blocked; if that ever changes we can revisit scraping.
    """
    status, _ = _get("https://www.aoe2insights.com/user/199325/")
    detail = f"page HTTP {status} (expect 403/blocked); URL number != Relic id"
    return (BLOCKED if status in (403, 429, 503) else "CHANGED", detail)


@dataclass
class Source:
    key: str
    documented: str          # expected outcome constant
    resolver: object         # callable -> (outcome, detail)
    note: str


SOURCES = [
    Source("relic-id-literal", RESOLVES, src_relic_literal,
           "bare Relic id, typed as-is"),
    Source("aoe2companion-url", RESOLVES, src_aoe2companion_url,
           "aoe2companion.com/players/<relic_id>"),
    Source("aoe2companion-api", RESOLVES, src_aoe2companion_api,
           "data.aoe2companion.com/api/profiles/<relic_id>"),
    Source("steam-profiles-url", RESOLVES, src_steam_profiles_url,
           "steamcommunity.com/profiles/<id64> -> API"),
    Source("steam-vanity-page", RESOLVES, src_steam_vanity_page,
           "steam page parse -> id64 -> API"),
    Source("official-api-steam", RESOLVES, src_official_api_steam,
           "getPersonalStat profile_names=[/steam/<id64>]"),
    Source("official-api-alias", AMBIGUOUS, src_official_api_alias,
           "getPersonalStat aliases=[name] (not unique)"),
    Source("aoe2insights-url", BLOCKED, src_aoe2insights_url,
           "aoe2insights.com/user/<N>/ (N != Relic id; bot-blocked)"),
]


def main():
    print(f"Profile-source probe -- target: Hera (Relic id {EXPECTED_RELIC})\n")
    regressions = 0
    errors = 0
    for s in SOURCES:
        try:
            outcome, detail = s.resolver()
        except Exception as exc:  # network off, JSON shape change, etc.
            outcome, detail, errors = "ERROR", f"{type(exc).__name__}: {exc}", errors + 1
        matches = outcome == s.documented
        if not matches and outcome != "ERROR":
            regressions += 1
        flag = "ok " if matches else ("?? " if outcome == "ERROR" else "!! ")
        print(f"  [{flag}] {s.key:<20} documented={s.documented:<9} got={outcome:<9} {detail}")
        print(f"          {s.note}")
    print()
    if errors:
        print(f"{errors} source(s) could not be checked (network? see above).")
    if regressions:
        print(f"REGRESSION: {regressions} source(s) diverged from docs/design.adoc.")
        return 1
    if errors:
        return 2  # inconclusive -- some checks did not run
    print("All sources match what docs/design.adoc records.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
