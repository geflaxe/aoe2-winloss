from aoe2winloss.state import SessionState
from support import PLACEHOLDER_PROFILE_ID as PROFILE, load_matches


def test_snapshot_stats_after_poll():
    state = SessionState(PROFILE, "last:10")  # counts all ranked matches in the fixture
    state.apply_poll(load_matches())
    snap = state.snapshot()
    assert snap["wins"] == 2
    assert snap["losses"] == 2
    assert snap["eloDelta"] == -12
    assert snap["winRate"] == 50
    assert snap["streak"] == -1
    assert snap["currentRating"] == 2091
    assert snap["api_ok"] is True


def test_snapshot_before_any_poll_has_nulls():
    snap = SessionState(PROFILE, "now").snapshot()
    assert snap["wins"] == 0 and snap["losses"] == 0
    assert snap["winRate"] is None       # undefined with zero games
    assert snap["streak"] == 0
    assert snap["currentRating"] is None
    assert snap["api_ok"] is False
