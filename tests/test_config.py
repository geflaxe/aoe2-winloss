import pytest

from aoe2winloss import config


def configured(**overrides):
    """Template defaults with a valid profile id filled in.

    The shipped template leaves AOE2_PROFILE_ID blank ("not configured yet"), so a
    profile id must be supplied before build_config succeeds.
    """
    env = dict(config.load_defaults())
    env["AOE2_PROFILE_ID"] = "199325"
    env.update(overrides)
    return env


def test_config_reads_values_from_the_env_mapping():
    defaults = config.load_defaults()
    assert defaults["POLL_INTERVAL_SECONDS"] == "60"
    assert defaults["AOE2_PROFILE_ID"] == ""  # blank on purpose in the template
    cfg = config.build_config(configured())
    assert cfg.profile_id == 199325
    assert cfg.poll_interval == 60
    assert cfg.port == int(defaults["PORT"])
    assert cfg.session_cutoff is None          # template ships blank -> automatic
    assert cfg.session_gap_hours == 5.0
    assert cfg.overlay_file == defaults["OVERLAY_FILE"]


def test_parse_cutoff_forms():
    # Blank / unparseable -> automatic (None); epoch and ISO both resolve to seconds.
    assert config.parse_cutoff("") is None
    assert config.parse_cutoff("   ") is None
    assert config.parse_cutoff("not-a-date") is None
    assert config.parse_cutoff("1700000000") == 1700000000
    assert config.parse_cutoff("2026-07-28T18:00:00Z") == 1785261600
    # Round-trips through the ISO formatter.
    assert config.parse_cutoff(config.format_cutoff(1785261600)) == 1785261600


def test_blank_profile_id_is_unconfigured_not_an_error():
    # A blank id is the template's "not configured yet" state: profile_id is None
    # and is_configured is False -- it routes to setup, it does not raise.
    cfg = config.build_config(config.load_defaults())
    assert cfg.profile_id is None
    assert cfg.is_configured is False
    # A non-blank but non-numeric id is a real error, though.
    with pytest.raises(ValueError):
        config.build_config(configured(AOE2_PROFILE_ID="not-a-number"))


def test_configured_flag_true_with_real_id():
    assert config.build_config(configured()).is_configured is True


def test_config_store_reload_reports_changed_keys(tmp_path):
    env = tmp_path / "settings.env"
    config.sync_env_file(env)
    env.write_text(env.read_text().replace("AOE2_PROFILE_ID=",
                                           "AOE2_PROFILE_ID=199325"), encoding="utf-8")
    store = config.ConfigStore(config.build_config(config.load_env_file(env)), env)
    assert store.get().overlay_file == "retro.html"
    # Change one key on disk and reload: only that key is reported changed.
    env.write_text(env.read_text().replace("OVERLAY_FILE=retro.html",
                                           "OVERLAY_FILE=overlay.html"), encoding="utf-8")
    new, changed = store.reload()
    assert new.overlay_file == "overlay.html"
    assert changed == ["overlay_file"]
    assert store.get().overlay_file == "overlay.html"


def test_missing_key_raises():
    incomplete = configured()
    del incomplete["PORT"]
    with pytest.raises(KeyError):
        config.build_config(incomplete)


def test_check_updates_boolean_parsing():
    assert config.build_config(configured(CHECK_UPDATES="true")).check_updates is True
    # An explicit false must map to False, not the default (AGENTS boolean rule).
    assert config.build_config(configured(CHECK_UPDATES="false")).check_updates is False
    assert config.build_config(configured(CHECK_UPDATES="0")).check_updates is False


def test_auto_update_boolean_parsing():
    # Ships false in the template; an explicit true/false must both round-trip.
    assert config.build_config(configured()).auto_update is False
    assert config.build_config(configured(AUTO_UPDATE="true")).auto_update is True
    assert config.build_config(configured(AUTO_UPDATE="false")).auto_update is False


def test_parse_env_handles_export_and_inline_comments():
    text = "\n".join([
        "# a full-line comment",
        "export AOE2_PROFILE_ID=123   # inline comment stripped",
        "PORT = 8777",
        'BIND_HOST = "127.0.0.1"  # quoted, trailing text ignored',
        "OVERLAY_FILE=a#b.html",  # literal '#' with no leading space is kept
    ])
    env = config.parse_env_text(text)
    assert env["AOE2_PROFILE_ID"] == "123"      # export prefix + inline comment
    assert env["PORT"] == "8777"
    assert env["BIND_HOST"] == "127.0.0.1"      # quotes stripped, comment ignored
    assert env["OVERLAY_FILE"] == "a#b.html"    # '#' not preceded by space is literal


def test_sync_env_file_creates_then_is_stable(tmp_path):
    target = tmp_path / "settings.env"
    created, added = config.sync_env_file(target)
    assert created is True and added == []
    assert "AOE2_PROFILE_ID" in target.read_text(encoding="utf-8")
    # A now-complete file: nothing created, nothing added.
    created, added = config.sync_env_file(target)
    assert created is False and added == []


def test_sync_env_file_appends_missing_keys(tmp_path):
    target = tmp_path / "settings.env"
    # A pre-existing file missing keys the template has.
    target.write_text("AOE2_PROFILE_ID=123\n", encoding="utf-8")
    created, added = config.sync_env_file(target)
    assert created is False
    assert "OVERLAY_FILE" in added
    env = config.load_env_file(target)
    # Appended key takes the template default; the existing value is preserved.
    assert env["OVERLAY_FILE"] == config.load_defaults()["OVERLAY_FILE"]
    assert env["AOE2_PROFILE_ID"] == "123"
