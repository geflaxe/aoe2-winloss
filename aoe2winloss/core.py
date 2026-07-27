"""Pure match-history reduction logic. No I/O, no globals -- the testable heart.

Everything here operates on the plain dicts returned by the official API
(``matchHistoryStats``), so it can be unit-tested against recorded fixtures.
"""

from __future__ import annotations

# Matches played on the ranked ladder are tagged with this description; custom
# and unranked lobby games carry other values and are excluded (decision (b)).
RANKED_DESCRIPTION = "AUTOMATCH"


def match_id(match):
    """The match's stable numeric id (used for session de-duplication)."""
    return match.get("id")


def member_for(match, profile_id):
    """Return our player's ``matchhistorymember`` entry, or None if not present."""
    for member in match.get("matchhistorymember", []) or []:
        if member.get("profile_id") == profile_id:
            return member
    return None


def is_ranked(match):
    """True for ranked automatch games (see RANKED_DESCRIPTION)."""
    return match.get("description") == RANKED_DESCRIPTION


def classify(member):
    """Map a member's ``outcome`` to 'win' (1) / 'loss' (0) / None (anything else).

    Unexpected outcome values (draws, unreported, ...) are deliberately ignored
    rather than guessed at.
    """
    if member is None:
        return None
    outcome = member.get("outcome")
    if outcome == 1:
        return "win"
    if outcome == 0:
        return "loss"
    return None


def elo_delta(member):
    """Per-match rating change (newrating - oldrating), or 0 if either is absent."""
    if member is None:
        return 0
    old = member.get("oldrating")
    new = member.get("newrating")
    if old is None or new is None:
        return 0
    return new - old


def _completion(match):
    return match.get("completiontime") or 0


def ranked_results(matches, profile_id):
    """Ranked matches that have a win/loss result for our profile.

    Order is not guaranteed; callers that need "newest" must sort themselves.
    """
    out = []
    for match in matches:
        if not is_ranked(match):
            continue
        if classify(member_for(match, profile_id)) is None:
            continue
        out.append(match)
    return out


def _trailing_streak(chronological_outcomes):
    """Current streak from a chronological ('win'/'loss') list.

    Positive = consecutive wins, negative = consecutive losses, 0 = no games.
    """
    if not chronological_outcomes:
        return 0
    last = chronological_outcomes[-1]
    run = 0
    for outcome in reversed(chronological_outcomes):
        if outcome == last:
            run += 1
        else:
            break
    return run if last == "win" else -run


def reduce_session(matches, baseline_ids, profile_id):
    """Aggregate ranked matches not in ``baseline_ids`` into session stats.

    De-dupes by match id (idempotent across overlapping polls). Returns a dict:
    wins, losses, eloDelta, streak (current session streak, +win/-loss), counted_ids.
    """
    baseline = set(baseline_ids or ())
    seen = set()
    session = []  # per-match: (completiontime, outcome, delta, id)
    for match in matches:
        mid = match_id(match)
        # No id means we cannot de-dupe it across overlapping polls (nor exclude it
        # via a baseline), so it is unsafe to count -- skip it. Also stops an id-less
        # match from slipping past a 'now' baseline (which is keyed on ids).
        if mid is None:
            continue
        if mid in baseline or mid in seen:
            continue
        if not is_ranked(match):
            continue
        member = member_for(match, profile_id)
        result = classify(member)
        if result is None:
            continue
        seen.add(mid)
        session.append((_completion(match), result, elo_delta(member), mid))

    session.sort(key=lambda row: row[0])  # chronological, for a meaningful streak
    wins = sum(1 for row in session if row[1] == "win")
    losses = sum(1 for row in session if row[1] == "loss")
    delta = sum(row[2] for row in session)
    streak = _trailing_streak([row[1] for row in session])
    counted = [row[3] for row in session]
    return {
        "wins": wins,
        "losses": losses,
        "eloDelta": delta,
        "streak": streak,
        "counted_ids": counted,
    }


def current_rating(matches, profile_id):
    """Our rating after the most recent ranked match in ``matches`` (or None).

    Independent of the session baseline, so a current MMR can be shown even before
    any game has been played this session. Note: reflects whichever ladder we most
    recently played (1v1 vs team), so it can hop between ladders across sessions.
    """
    best_key = None  # (completiontime, id): id breaks completiontime ties deterministically
    rating = None
    for match in matches:
        if not is_ranked(match):
            continue
        member = member_for(match, profile_id)
        if classify(member) is None:
            continue
        new = member.get("newrating")
        if new is None:
            continue
        key = (_completion(match), match_id(match) or 0)
        if best_key is None or key > best_key:
            best_key = key
            rating = new
    return rating


def parse_baseline_mode(mode):
    """Parse SESSION_BASELINE into ('now', 0) or ('last', N). Unknown -> ('now', 0)."""
    mode = (mode or "now").strip().lower()
    if mode.startswith("last:"):
        try:
            n = int(mode.split(":", 1)[1])
        except ValueError:
            n = 0
        return ("last", max(0, n))
    return ("now", 0)


def initial_baseline(matches, profile_id, mode):
    """Compute the session-start baseline set of match ids.

    - 'now'    : every currently-known match is pre-session (session starts empty).
    - 'last:N' : all matches except the N newest ranked ones are pre-session, so
                 those N most-recent ranked games count immediately (demo/testing).
    """
    all_ids = {match_id(m) for m in matches if match_id(m) is not None}
    kind, n = parse_baseline_mode(mode)
    if kind == "now" or n == 0:
        return all_ids
    newest_ranked = sorted(ranked_results(matches, profile_id), key=_completion, reverse=True)
    keep = {match_id(m) for m in newest_ranked[:n]}
    return all_ids - keep
