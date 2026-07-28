from aoe2winloss.state import SessionState
from support import PLACEHOLDER_PROFILE_ID as PROFILE, load_matches

GAP = 5 * 3600


def test_snapshot_stats_after_poll():
    state = SessionState(PROFILE, cutoff=0, gap_seconds=GAP)  # cutoff 0 -> count all ranked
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
    snap = SessionState(PROFILE, cutoff=None, gap_seconds=GAP).snapshot()
    assert snap["wins"] == 0 and snap["losses"] == 0
    assert snap["winRate"] is None       # undefined with zero games
    assert snap["streak"] == 0
    assert snap["currentRating"] is None
    assert snap["api_ok"] is False
    assert snap["session_started"] is None


def test_reconfigure_recounts_from_last_poll_instantly():
    # After a poll, moving the cutoff re-counts immediately (no new poll needed).
    state = SessionState(PROFILE, cutoff=0, gap_seconds=GAP)
    state.apply_poll(load_matches())
    assert state.snapshot()["wins"] == 2
    # Freeze the cutoff past every fixture match -> the session empties at once.
    state.reconfigure(PROFILE, cutoff=9_999_999_999, gap_seconds=GAP)
    snap = state.snapshot()
    assert snap["wins"] == 0 and snap["losses"] == 0
    assert snap["api_ok"] is True  # reconfigure did not touch poll status
