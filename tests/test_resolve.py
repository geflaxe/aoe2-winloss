"""Coverage for profile-source resolution (resolve.py).

Classification (``parse_source``) is pure and tested without network; the Steam
id64 -> Relic id step is exercised with an injected opener returning the recorded
personal-stat fixture (Hera), so still no network.
"""

import json

import pytest

from aoe2winloss import resolve
from support import load_personal_stat

STEAM64 = "76561198449406083"


class _Resp:
    def __init__(self, data):
        self._data = data

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    def __init__(self, payload):
        self._bytes = json.dumps(payload).encode("utf-8")

    def open(self, request, timeout=None):
        return _Resp(self._bytes)


# --- parse_source: pure classification ---------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("199325", ("relic", 199325)),
    ("  199325  ", ("relic", 199325)),
    ("https://www.aoe2companion.com/players/199325", ("relic", 199325)),
    ("https://data.aoe2companion.com/api/profiles/199325", ("relic", 199325)),
    (f"https://steamcommunity.com/profiles/{STEAM64}", ("steam", STEAM64)),
    (f"https://steamcommunity.com/profiles/{STEAM64}/", ("steam", STEAM64)),
    (STEAM64, ("steam", STEAM64)),  # raw 17-digit id64
])
def test_parse_source_recognised(text, expected):
    assert resolve.parse_source(text) == expected


@pytest.mark.parametrize("text", [
    "",
    "   ",
    "not a profile",
    "https://steamcommunity.com/id/hera",   # vanity -> needs the /profiles/ form
    "https://www.aoe2insights.com/user/199325/",  # number is not the Relic id
])
def test_parse_source_rejected(text):
    with pytest.raises(resolve.ResolveError):
        resolve.parse_source(text)


def test_vanity_and_insights_messages_are_specific():
    with pytest.raises(resolve.ResolveError, match="Steam"):
        resolve.parse_source("steamcommunity.com/id/hera")
    with pytest.raises(resolve.ResolveError, match="Relic ID shown on the page"):
        resolve.parse_source("aoe2insights.com/user/5/")


# --- resolve_profile_id: relic passthrough + steam via API -------------------

def test_resolve_relic_id_needs_no_network():
    assert resolve.resolve_profile_id("199325") == 199325


def test_resolve_companion_url_needs_no_network():
    assert resolve.resolve_profile_id("aoe2companion.com/players/199325") == 199325


def test_resolve_steam_maps_to_unique_profile():
    opener = FakeOpener(load_personal_stat())
    got = resolve.resolve_profile_id(
        f"https://steamcommunity.com/profiles/{STEAM64}", opener=opener)
    assert got == 199325


def test_resolve_steam_unlinked_raises():
    opener = FakeOpener({"result": {"code": 0}, "statGroups": []})
    with pytest.raises(resolve.ResolveError, match="Steam"):
        resolve.resolve_profile_id(STEAM64, opener=opener)
