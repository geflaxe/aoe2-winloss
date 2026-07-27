"""Thread-safe session state shared between the poller and the HTTP server.

The poller writes (apply_poll / mark_poll_failed); the server reads (snapshot).
The pure counting lives in ``core``; this class only holds state and locks.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

from . import core


def _iso(epoch):
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


class SessionState:
    def __init__(self, profile_id, session_baseline):
        self._lock = threading.Lock()
        self.profile_id = profile_id
        self.session_baseline = session_baseline
        self.session_started = time.time()
        self.baseline_ids = None  # established on the first successful poll
        self.wins = 0
        self.losses = 0
        self.elo_delta = 0
        self.streak = 0
        self.current_rating = None
        self.last_poll = None
        self.api_ok = False

    def reconfigure(self, profile_id, session_baseline):
        """Apply a live profile-id / baseline change: start a fresh session.

        Changing who or what we track invalidates the running tally, so this resets
        the baseline (re-established on the next poll) and zeroes the counters -- the
        session effectively restarts from now.
        """
        with self._lock:
            self.profile_id = profile_id
            self.session_baseline = session_baseline
            self.baseline_ids = None
            self.session_started = time.time()
            self.wins = 0
            self.losses = 0
            self.elo_delta = 0
            self.streak = 0
            self.current_rating = None
            self.last_poll = None
            self.api_ok = False

    def apply_poll(self, matches):
        """Fold a fresh match list into the session totals (first poll fixes baseline)."""
        with self._lock:
            if self.baseline_ids is None:
                self.baseline_ids = core.initial_baseline(
                    matches, self.profile_id, self.session_baseline
                )
            result = core.reduce_session(matches, self.baseline_ids, self.profile_id)
            self.wins = result["wins"]
            self.losses = result["losses"]
            self.elo_delta = result["eloDelta"]
            self.streak = result["streak"]
            self.current_rating = core.current_rating(matches, self.profile_id)
            self.last_poll = time.time()
            self.api_ok = True

    def mark_poll_failed(self):
        with self._lock:
            self.last_poll = time.time()
            self.api_ok = False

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
                "session_started": _iso(self.session_started),
                "last_poll": _iso(self.last_poll),
                "api_ok": self.api_ok,
                "profile_id": self.profile_id,
            }
