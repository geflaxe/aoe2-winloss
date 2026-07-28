import json
import shutil
import subprocess
from pathlib import Path

import pytest

from aoe2winloss.state import SessionState
from support import PLACEHOLDER_PROFILE_ID as PROFILE, load_matches

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema" / "state.schema.json"


GAP = 5 * 3600


def _snapshots():
    matches = load_matches()
    fresh = SessionState(PROFILE, 0, GAP).snapshot()  # before any poll -> last_poll is null
    unconfigured = SessionState(None, 0, GAP).snapshot()  # no profile id -> profile_id null
    # A frozen cutoff before the fixture games -> after a poll, session_started is a real
    # ISO string (exercises that branch) and last_poll is set.
    polled_state = SessionState(PROFILE, 1_600_000_000, GAP)
    polled_state.apply_poll(matches)
    return [fresh, unconfigured, polled_state.snapshot()]


@pytest.mark.skipif(
    shutil.which("check-jsonschema") is None, reason="check-jsonschema not installed"
)
@pytest.mark.parametrize("snap", _snapshots())
def test_state_payload_matches_schema(tmp_path, snap):
    instance = tmp_path / "state.json"
    instance.write_text(json.dumps(snap), encoding="utf-8")
    result = subprocess.run(
        ["check-jsonschema", "--schemafile", str(SCHEMA), str(instance)],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
