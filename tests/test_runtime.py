"""Coverage for live config reload and its effect on the running session."""

from aoe2winloss import config as cfgmod
from aoe2winloss.config import ConfigStore
from aoe2winloss.runtime import Runtime
from aoe2winloss.state import SessionState
from support import PLACEHOLDER_PROFILE_ID as PROFILE, load_matches


class _Log:
    def __init__(self):
        self.infos = []

    def info(self, message):
        self.infos.append(message)

    def error(self, message):
        pass


def _store_state(tmp_path):
    env = tmp_path / "settings.env"
    cfgmod.sync_env_file(env)
    text = env.read_text(encoding="utf-8").replace("AOE2_PROFILE_ID=",
                                                   f"AOE2_PROFILE_ID={PROFILE}")
    env.write_text(text, encoding="utf-8")
    store = ConfigStore(cfgmod.build_config(cfgmod.load_env_file(env)), env)
    state = SessionState(store.get().profile_id, store.get().session_baseline)
    return env, store, state


def _set(env, key, value):
    lines = []
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            line = f"{key}={value}"
        lines.append(line)
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_reload_resets_session_when_profile_changes(tmp_path):
    env, store, state = _store_state(tmp_path)
    state.apply_poll(load_matches())
    assert state.baseline_ids is not None  # a session baseline was established
    runtime = Runtime(store, state, _Log())

    _set(env, "AOE2_PROFILE_ID", "123456")
    new, changed, restart_keys = runtime.reload()

    assert new.profile_id == 123456
    assert "profile_id" in changed
    assert restart_keys == []                      # profile id applies live
    assert state.profile_id == 123456
    assert state.baseline_ids is None              # session was reset
    assert runtime.poke_event.is_set()             # poller woken to re-poll


def test_reload_flags_port_change_as_restart_only(tmp_path):
    env, store, state = _store_state(tmp_path)
    runtime = Runtime(store, state, _Log())
    _set(env, "PORT", "9001")
    new, changed, restart_keys = runtime.reload()
    assert new.port == 9001
    assert restart_keys == ["port"]                # cannot rebind a live socket


def test_reload_leaves_config_intact_on_invalid_file(tmp_path):
    env, store, state = _store_state(tmp_path)
    runtime = Runtime(store, state, _Log())
    before = store.get()
    _set(env, "PORT", "not-a-number")
    try:
        runtime.reload()
        assert False, "expected reload to raise on invalid config"
    except ValueError:
        pass
    assert store.get() is before                   # unchanged after a failed reload
