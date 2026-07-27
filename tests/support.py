"""Shared test helpers.

The placeholder profile id is read from the single source of defaults
(``dot.env.example``) rather than duplicated as a literal here -- and the recorded
fixture was captured for that same profile, so the two stay in step.
"""

import json
from pathlib import Path

from aoe2winloss.config import load_defaults

PLACEHOLDER_PROFILE_ID = int(load_defaults()["AOE2_PROFILE_ID"])

FIXTURE = Path(__file__).parent / "fixtures" / "recent_matches.json"


def load_matches():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["matchHistoryStats"]
