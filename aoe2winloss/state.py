"""Thread-safe session state shared between the poller and the HTTP server.

The poller writes (apply_poll / mark_poll_failed); the server reads (snapshot) and
retargets the session (reconfigure). The pure counting lives in ``core``; this class
holds state, locks, and the last poll's matches so a cutoff change re-counts instantly.

The session is defined by a single ``cutoff`` (epoch seconds): ranked games finishing
after it count. ``cutoff is None`` means *automatic* -- the cutoff is derived from the
match history each time (the most recent play session), so the overlay is never empty
on startup and follows the last session across restarts until the user freezes it.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

from . import core


def _iso(epoch):
    if not epoch:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


class SessionState:
    def __init__(self, profile_id, cutoff, gap_seconds):
        self._lock = threading.Lock()
        self.profile_id = profile_id
        self.cutoff = cutoff            # None = automatic (last session)
        self.gap_seconds = gap_seconds
        self._last_matches = []         # most recent poll, for instant re-count on a cutoff change
        self.effective_cutoff = None    # the concrete cutoff last applied (0 = "all")
        self.wins = 0
        self.losses = 0
        self.elo_delta = 0
        self.streak = 0
        self.current_rating = None
        self.last_poll = None
        self.api_ok = False

    def reconfigure(self, profile_id, cutoff, gap_seconds):
        """Retarget the session (profile/cutoff/gap changed) and re-count immediately.

        Re-counts from the last poll's matches, so a Start-fresh / Recover / manual
        cutoff takes effect at once rather than after the next poll. Leaves
        ``last_poll``/``api_ok`` untouched (no new network happened here).
        """
        with self._lock:
            self.profile_id = profile_id
            self.cutoff = cutoff
            self.gap_seconds = gap_seconds
            self._recount_locked()

    def apply_poll(self, matches):
        """Fold a fresh match list into the session totals."""
        with self._lock:
            self._last_matches = matches
            self._recount_locked()
            self.last_poll = time.time()
            self.api_ok = True

    def mark_poll_failed(self):
        with self._lock:
            self.last_poll = time.time()
            self.api_ok = False

    def _recount_locked(self):
        """Re-derive the session totals from the cached matches under the current cutoff."""
        matches = self._last_matches
        effective = self.cutoff
        if effective is None:  # automatic: derive the last-session boundary from history
            effective = core.session_cutoff_last_session(
                matches, self.profile_id, self.gap_seconds
            )
        result = core.reduce_session(matches, effective, self.profile_id)
        self.effective_cutoff = effective
        self.wins = result["wins"]
        self.losses = result["losses"]
        self.elo_delta = result["eloDelta"]
        self.streak = result["streak"]
        self.current_rating = core.current_rating(matches, self.profile_id)

    def snapshot(self):
        """Return the /state payload (see schema/state.schema.json)."""
        with self._lock:
            total = self.wins + self.losses
            win_rate = round(100 * self.wins / total) if total else None
            return {
                "wins": self.wins,
                "losses": self.losses,
                "eloDelta": self.elo_delta,
                "winRate": win_rate,
                "streak": self.streak,
                "currentRating": self.current_rating,
                "session_started": _iso(self.effective_cutoff),
                "last_poll": _iso(self.last_poll),
                "api_ok": self.api_ok,
                "profile_id": self.profile_id,
            }
