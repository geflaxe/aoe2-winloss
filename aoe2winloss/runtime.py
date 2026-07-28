"""Shared runtime state for the running service.

Bundles the pieces the poller and the HTTP handlers both need -- the live
``ConfigStore``, the ``SessionState``, the logger, and the stop/poke events -- and
owns the one operation that mutates config at runtime: :meth:`Runtime.reload`.

Kept separate from ``cli`` so ``server`` can depend on it without a circular import.
"""

from __future__ import annotations

import threading

# Config keys that cannot be applied to a running service (a bound socket can't be
# moved); everything else takes effect live. Names match Config dataclass fields.
RESTART_ONLY_KEYS = ("port", "bind_host")


class Runtime:
    def __init__(self, store, state, log):
        self.store = store
        self.state = state
        self.log = log
        self.stop_event = threading.Event()
        # Set to wake the poll loop early (e.g. right after a config change), so a
        # fresh profile id is polled promptly instead of after the full interval.
        self.poke_event = threading.Event()
        # Set when the service is shutting down to be restarted by the staged updater
        # (self-update), so the CLI can exit with RESTART_EXIT_CODE and the launcher
        # closes its window instead of pausing.
        self.updating = threading.Event()

    def reload(self):
        """Re-read the config file and apply what can change live.

        Returns ``(new_cfg, changed_keys, restart_keys)`` where ``restart_keys`` is
        the subset of changes that only take effect after a restart. Raises
        (ValueError/KeyError) on an invalid file, leaving the running config intact.
        """
        old = self.store.get()
        new, changed = self.store.reload()
        # Retargeting the tracked profile, or moving the session cutoff / gap, re-counts
        # the session (Start-fresh / Recover / manual all land here via a config write).
        if any(k in changed for k in ("profile_id", "session_cutoff", "session_gap_hours")):
            self.state.reconfigure(
                new.profile_id, new.session_cutoff, new.session_gap_hours * 3600
            )
        self.poke_event.set()  # wake the poller so the change is reflected now
        restart_keys = [k for k in changed if k in RESTART_ONLY_KEYS]
        if old.is_configured != new.is_configured or changed:
            self.log.info(f"config reloaded (changed: {', '.join(changed) or 'nothing'})")
        return new, changed, restart_keys
