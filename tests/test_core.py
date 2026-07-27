from aoe2winloss import core
from support import PLACEHOLDER_PROFILE_ID as PROFILE, load_matches


def test_reduce_counts_only_ranked():
    r = core.reduce_session(load_matches(), baseline_ids=set(), profile_id=PROFILE)
    assert r["wins"] == 2
    assert r["losses"] == 2
    # The four AUTOMATCH deltas (-21 +14 +10 -15); non-AUTOMATCH "The League" (+9) excluded.
    assert r["eloDelta"] == -12
    # Chronological ranked outcomes are L, W, W, L -> trailing single loss.
    assert r["streak"] == -1


def test_baseline_excludes_everything_seen():
    matches = load_matches()
    all_ids = {m["id"] for m in matches}
    r = core.reduce_session(matches, baseline_ids=all_ids, profile_id=PROFILE)
    assert r == {"wins": 0, "losses": 0, "eloDelta": 0, "streak": 0, "counted_ids": []}


def test_dedupe_is_idempotent():
    matches = load_matches()
    r = core.reduce_session(matches + matches, baseline_ids=set(), profile_id=PROFILE)
    assert r["wins"] == 2 and r["losses"] == 2 and r["eloDelta"] == -12


def test_unexpected_outcome_is_ignored():
    match = {
        "id": 1, "description": "AUTOMATCH", "completiontime": 10,
        "matchhistorymember": [
            {"profile_id": PROFILE, "outcome": 8, "oldrating": 100, "newrating": 110}
        ],
    }
    r = core.reduce_session([match], baseline_ids=set(), profile_id=PROFILE)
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


def test_parse_baseline_mode():
    assert core.parse_baseline_mode("now") == ("now", 0)
    assert core.parse_baseline_mode("") == ("now", 0)
    assert core.parse_baseline_mode(None) == ("now", 0)
    assert core.parse_baseline_mode("last:5") == ("last", 5)
    assert core.parse_baseline_mode("LAST:3") == ("last", 3)
    assert core.parse_baseline_mode("garbage") == ("now", 0)
    assert core.parse_baseline_mode("last:x") == ("last", 0)


def test_initial_baseline_now_counts_nothing():
    matches = load_matches()
    base = core.initial_baseline(matches, PROFILE, "now")
    assert base == {m["id"] for m in matches}
    r = core.reduce_session(matches, base, PROFILE)
    assert r["wins"] == 0 and r["losses"] == 0


def test_current_rating_is_latest_ranked_newrating():
    # Latest ranked match by completiontime in the fixture ends at rating 2091.
    assert core.current_rating(load_matches(), PROFILE) == 2091
    assert core.current_rating([], PROFILE) is None


def test_current_rating_tie_broken_by_id_deterministically():
    # Two ranked matches share a completiontime; the higher id wins, regardless of
    # input order, so the result is deterministic rather than iteration-dependent.
    def ranked(mid, newrating):
        return {"id": mid, "description": "AUTOMATCH", "completiontime": 100,
                "matchhistorymember": [{"profile_id": PROFILE, "outcome": 1,
                                        "oldrating": 1000, "newrating": newrating}]}
    tied = [ranked(1, 1010), ranked(2, 1025)]
    assert core.current_rating(tied, PROFILE) == 1025
    assert core.current_rating(list(reversed(tied)), PROFILE) == 1025


def test_reduce_ignores_matches_without_an_id():
    # No id -> not de-dupable across polls, so it must not be counted.
    match = {"id": None, "description": "AUTOMATCH", "completiontime": 10,
             "matchhistorymember": [{"profile_id": PROFILE, "outcome": 1,
                                     "oldrating": 1000, "newrating": 1010}]}
    r = core.reduce_session([match], baseline_ids=set(), profile_id=PROFILE)
    assert r["wins"] == 0 and r["losses"] == 0 and r["counted_ids"] == []


def test_session_streak_direction_and_length():
    def ranked(mid, t, outcome):
        return {"id": mid, "description": "AUTOMATCH", "completiontime": t,
                "matchhistorymember": [{"profile_id": PROFILE, "outcome": outcome,
                                        "oldrating": 1000, "newrating": 1000}]}
    # Chronological W, W, W -> +3 (order of input list should not matter).
    wins = [ranked(3, 30, 1), ranked(1, 10, 1), ranked(2, 20, 1)]
    assert core.reduce_session(wins, set(), PROFILE)["streak"] == 3
    # Chronological W, W, L -> trailing single loss -> -1.
    mixed = [ranked(1, 10, 1), ranked(2, 20, 1), ranked(3, 30, 0)]
    assert core.reduce_session(mixed, set(), PROFILE)["streak"] == -1
    # No games -> 0.
    assert core.reduce_session([], set(), PROFILE)["streak"] == 0


def test_initial_baseline_last_n_counts_exactly_n_ranked():
    # Synthetic, newest-first-by-completiontime ranked matches for a deterministic check.
    matches = [
        {"id": 10, "description": "AUTOMATCH", "completiontime": 100,
         "matchhistorymember": [{"profile_id": PROFILE, "outcome": 1, "oldrating": 1000, "newrating": 1010}]},
        {"id": 9, "description": "AUTOMATCH", "completiontime": 90,
         "matchhistorymember": [{"profile_id": PROFILE, "outcome": 0, "oldrating": 1010, "newrating": 1000}]},
        {"id": 8, "description": "AUTOMATCH", "completiontime": 80,
         "matchhistorymember": [{"profile_id": PROFILE, "outcome": 1, "oldrating": 1000, "newrating": 1008}]},
    ]
    base = core.initial_baseline(matches, PROFILE, "last:2")
    assert base == {8}  # the two newest ranked (10, 9) are counted; 8 is pre-session
    r = core.reduce_session(matches, base, PROFILE)
    assert r["wins"] == 1 and r["losses"] == 1
    assert set(r["counted_ids"]) == {10, 9}
