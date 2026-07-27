"""Shared test helpers.

The template ``settings.example.env`` now ships a blank profile id (blank = "not
configured yet"), so the fixture's profile id is pinned here instead. The recorded
fixtures (``recent_matches.json`` / ``personal_stat.json``) were both captured for
this public profile -- the pro player Hera -- so they stay in step.
"""

import json
from pathlib import Path

PLACEHOLDER_PROFILE_ID = 199325

FIXTURES = Path(__file__).parent / "fixtures"


def load_matches():
    text = (FIXTURES / "recent_matches.json").read_text(encoding="utf-8")
    return json.loads(text)["matchHistoryStats"]


def load_personal_stat():
    return json.loads((FIXTURES / "personal_stat.json").read_text(encoding="utf-8"))
