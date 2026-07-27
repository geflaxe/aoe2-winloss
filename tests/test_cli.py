"""Coverage for cli.py branches that do not start the (blocking) server:
the --version flag, config seeding, and the bad-config error path.
"""

import pytest

from aoe2winloss import __version__, cli, config


def test_version_flag_prints_and_exits_zero(capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_main_reports_bad_config_without_serving(tmp_path):
    # Seed a complete .env from the template (no server started), then corrupt the
    # profile id. main() must surface the bad config as exit code 2 -- exercising the
    # sync/load/build_config wiring -- rather than reaching the blocking server.
    env = tmp_path / "settings.env"
    config.sync_env_file(env)
    text = env.read_text(encoding="utf-8").replace("AOE2_PROFILE_ID=",
                                                   "AOE2_PROFILE_ID=not-a-number")
    env.write_text(text, encoding="utf-8")
    assert cli.main(["--env", str(env)]) == 2
