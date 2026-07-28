"""Coverage for the detached updater's file-swap logic (aoe2winloss/_apply_update.py).

The risky orchestration (wait-for-exit, spawn, relaunch) is integration-only, but the
core -- a non-purging overwrite that preserves user data, with a backup for rollback --
is pure filesystem work and is tested directly here.
"""

import zipfile

from aoe2winloss import _apply_update as upd


def _make_install(root):
    (root / "aoe2winloss").mkdir(parents=True)
    (root / "aoe2winloss" / "core.py").write_text("OLD core", encoding="utf-8")
    (root / "aoe2winloss" / "gone.py").write_text("removed next release", encoding="utf-8")
    (root / "overlay").mkdir()
    (root / "overlay" / "retro.html").write_text("OLD retro", encoding="utf-8")
    (root / "overlay" / "mine.html").write_text("my custom overlay", encoding="utf-8")
    (root / "settings.env").write_text("AOE2_PROFILE_ID=199325\n", encoding="utf-8")


def _make_bundle(zip_path, top="aoe2-winloss"):
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(f"{top}/aoe2winloss/core.py", "NEW core")
        zf.writestr(f"{top}/aoe2winloss/added.py", "brand new")
        zf.writestr(f"{top}/overlay/retro.html", "NEW retro")
        zf.writestr(f"{top}/settings.env", "SHOULD NEVER OVERWRITE")  # protected even if shipped
    return zip_path


def test_apply_bundle_overwrites_adds_and_preserves(tmp_path):
    inst = tmp_path / "install"
    _make_install(inst)
    zp = _make_bundle(tmp_path / "b.zip")
    backup = tmp_path / "backup"
    backup.mkdir()

    upd.apply_bundle(zp, inst, backup=backup)

    assert (inst / "aoe2winloss" / "core.py").read_text() == "NEW core"      # overwritten
    assert (inst / "aoe2winloss" / "added.py").read_text() == "brand new"    # added
    assert (inst / "overlay" / "retro.html").read_text() == "NEW retro"      # bundled overlay updated
    assert (inst / "aoe2winloss" / "gone.py").exists()                       # orphan left in place
    assert (inst / "overlay" / "mine.html").read_text() == "my custom overlay"  # user overlay kept
    assert (inst / "settings.env").read_text() == "AOE2_PROFILE_ID=199325\n"    # user data untouched
    # the pre-overwrite copies are captured for rollback
    assert (backup / "aoe2winloss" / "core.py").read_text() == "OLD core"


def test_copy_over_skips_protected_files(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "settings.env").write_text("FROM RELEASE", encoding="utf-8")
    dst = tmp_path / "dst"
    dst.mkdir()
    (dst / "settings.env").write_text("USER VALUE", encoding="utf-8")
    upd.copy_over(src, dst)
    assert (dst / "settings.env").read_text() == "USER VALUE"


def test_restore_rolls_back(tmp_path):
    inst = tmp_path / "install"
    _make_install(inst)
    backup = tmp_path / "backup"
    (backup / "aoe2winloss").mkdir(parents=True)
    (backup / "aoe2winloss" / "core.py").write_text("OLD core", encoding="utf-8")
    # Simulate a half-applied update, then roll back.
    (inst / "aoe2winloss" / "core.py").write_text("HALF WRITTEN", encoding="utf-8")
    upd._restore(backup, inst)
    assert (inst / "aoe2winloss" / "core.py").read_text() == "OLD core"
