from aoe2winloss import core
from support import PLACEHOLDER_PROFILE_ID as PROFILE, load_matches

GAP = 5 * 3600  # 5h session separator, in seconds


def _ranked(mid, t, outcome, oldrating=1000, newrating=1000):
    return {"id": mid, "description": "AUTOMATCH", "completiontime": t,
            "matchhistorymember": [{"profile_id": PROFILE, "outcome": outcome,
                                    "oldrating": oldrating, "newrating": newrating}]}


def test_reduce_counts_only_ranked():
    r = core.reduce_session(load_matches(), cutoff=0, profile_id=PROFILE)
    assert r["wins"] == 2
    assert r["losses"] == 2
    # The four AUTOMATCH deltas (-21 +14 +10 -15); non-AUTOMATCH "The League" (+9) excluded.
    assert r["eloDelta"] == -12
    # Chronological ranked outcomes are L, W, W, L -> trailing single loss.
    assert r["streak"] == -1


def test_cutoff_after_everything_counts_nothing():
    # A cutoff later than every match -> the session is empty.
    r = core.reduce_session(load_matches(), cutoff=9_999_999_999, profile_id=PROFILE)
    assert r == {"wins": 0, "losses": 0, "eloDelta": 0, "streak": 0, "counted_ids": []}


def test_cutoff_is_strict_and_selects_the_newer_side():
    # Two ranked games; cutoff equal to the older one's time excludes it (strict >).
    matches = [_ranked(1, 100, 0), _ranked(2, 200, 1)]
    r = core.reduce_session(matches, cutoff=100, profile_id=PROFILE)
    assert r["wins"] == 1 and r["losses"] == 0
    assert set(r["counted_ids"]) == {2}


def test_dedupe_is_idempotent():
    matches = load_matches()
    r = core.reduce_session(matches + matches, cutoff=0, profile_id=PROFILE)
    assert r["wins"] == 2 and r["losses"] == 2 and r["eloDelta"] == -12


def test_unexpected_outcome_is_ignored():
    match = _ranked(1, 10, 8)  # outcome 8 is neither win (1) nor loss (0)
    r = core.reduce_session([match], cutoff=0, profile_id=PROFILE)
    assert r["wins"] == 0 and r["losses"] == 0 and r["counted_ids"] == []


def test_classify_and_elo_delta():
    win = {"outcome": 1, "oldrating": 1000, "newrating": 1012}
    loss = {"outcome": 0, "oldrating": 1000, "newrating": 985}
    assert core.classify(win) == "win"
    assert core.classify(loss) == "loss"
    assert core.classify({"outcome": None}) is None
    assert core.classify(None) is None
    assert core.elo_delta(win) == 12
    assert core.elo_delta({"outcome": 1, "oldrating": None, "newrating": 10}) == 0
    assert core.elo_delta(None) == 0


def test_current_rating_is_latest_ranked_newrating():
    # Latest ranked match by completiontime in the fixture ends at rating 2091.
    assert core.current_rating(load_matches(), PROFILE) == 2091
    assert core.current_rating([], PROFILE) is None


def test_current_rating_tie_broken_by_id_deterministically():
    # Two ranked matches share a completiontime; the higher id wins, regardless of
    # input order, so the result is deterministic rather than iteration-dependent.
    tied = [_ranked(1, 100, 1, newrating=1010), _ranked(2, 100, 1, newrating=1025)]
    assert core.current_rating(tied, PROFILE) == 1025
    assert core.current_rating(list(reversed(tied)), PROFILE) == 1025


def test_reduce_ignores_matches_without_an_id():
    # No id -> not de-dupable across polls, so it must not be counted.
    match = {"id": None, "description": "AUTOMATCH", "completiontime": 10,
             "matchhistorymember": [{"profile_id": PROFILE, "outcome": 1,
                                     "oldrating": 1000, "newrating": 1010}]}
    r = core.reduce_session([match], cutoff=0, profile_id=PROFILE)
    assert r["wins"] == 0 and r["losses"] == 0 and r["counted_ids"] == []


def test_session_streak_direction_and_length():
    # Chronological W, W, W -> +3 (order of input list should not matter).
    wins = [_ranked(3, 30, 1), _ranked(1, 10, 1), _ranked(2, 20, 1)]
    assert core.reduce_session(wins, 0, PROFILE)["streak"] == 3
    # Chronological W, W, L -> trailing single loss -> -1.
    mixed = [_ranked(1, 10, 1), _ranked(2, 20, 1), _ranked(3, 30, 0)]
    assert core.reduce_session(mixed, 0, PROFILE)["streak"] == -1
    # No games -> 0.
    assert core.reduce_session([], 0, PROFILE)["streak"] == 0


def test_last_session_cutoff_isolates_the_newest_cluster():
    # Cluster A (older) then a >5h gap then cluster B (newest). The cutoff should sit at
    # the older side of the gap, so only cluster B is strictly after it.
    matches = [
        _ranked(1, 1000, 1), _ranked(2, 1100, 0), _ranked(3, 1200, 1),   # cluster A
        _ranked(4, 1200 + GAP + 1, 1), _ranked(5, 1200 + GAP + 100, 0),  # cluster B
    ]
    cutoff = core.session_cutoff_last_session(matches, PROFILE, GAP)
    assert cutoff == 1200
    r = core.reduce_session(matches, cutoff, PROFILE)
    assert set(r["counted_ids"]) == {4, 5}


def test_last_session_cutoff_zero_when_one_cluster_or_empty():
    # No gap large enough -> one continuous session -> 0 (count everything).
    tight = [_ranked(1, 1000, 1), _ranked(2, 1000 + GAP - 1, 0)]
    assert core.session_cutoff_last_session(tight, PROFILE, GAP) == 0
    # No ranked games -> 0.
    assert core.session_cutoff_last_session([], PROFILE, GAP) == 0
