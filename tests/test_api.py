"""Offline coverage for the API client using injected openers (no network)."""

import json

import pytest

from aoe2winloss import api
from support import PLACEHOLDER_PROFILE_ID as PROFILE, load_matches, load_personal_stat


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
    """Minimal stand-in for a urllib OpenerDirector returning a canned payload."""

    def __init__(self, payload):
        self._bytes = json.dumps(payload).encode("utf-8")

    def open(self, request, timeout=None):
        return _Resp(self._bytes)


class RawOpener:
    """Like FakeOpener but returns raw bytes verbatim (for non-JSON, e.g. Steam XML)."""

    def __init__(self, raw):
        self._bytes = raw

    def open(self, request, timeout=None):
        return _Resp(self._bytes)


def test_alias_for_reads_matching_member():
    opener = FakeOpener(load_personal_stat())
    assert api.alias_for(PROFILE, opener=opener) == "VIT | Hera"


def test_account_for_returns_alias_and_steam_id():
    alias, steam_id = api.account_for(PROFILE, opener=FakeOpener(load_personal_stat()))
    assert alias == "VIT | Hera" and steam_id == "76561198449406083"


def test_account_for_none_when_no_members():
    opener = FakeOpener({"result": {"code": 0}, "statGroups": []})
    assert api.account_for(PROFILE, opener=opener) == (None, None)


def test_steam_avatar_url_parses_profile_xml():
    xml = b"<profile><avatarFull><![CDATA[https://cdn/av_full.jpg]]></avatarFull></profile>"
    got = api.steam_avatar_url("76561198449406083", opener=RawOpener(xml))
    assert got == "https://cdn/av_full.jpg"


def test_steam_avatar_url_rejects_malformed_id():
    assert api.steam_avatar_url("not-an-id") is None


def test_alias_for_none_when_no_members():
    opener = FakeOpener({"result": {"code": 0}, "statGroups": []})
    assert api.alias_for(PROFILE, opener=opener) is None


def test_fetch_personal_stat_raises_on_error_code():
    opener = FakeOpener({"result": {"code": 1, "message": "PROFILE_NOT_FOUND"}})
    with pytest.raises(api.ApiError):
        api.fetch_personal_stat(PROFILE, opener=opener)


def test_fetch_recent_matches_parses_stats():
    payload = {"result": {"code": 0}, "matchHistoryStats": load_matches()}
    matches = api.fetch_recent_matches(PROFILE, opener=FakeOpener(payload))
    assert len(matches) == len(load_matches())


def test_fetch_recent_matches_raises_on_error_code():
    with pytest.raises(api.ApiError):
        api.fetch_recent_matches(PROFILE, opener=FakeOpener({"result": {"code": 2}}))
