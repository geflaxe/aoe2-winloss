#!/usr/bin/env python3
"""Detached updater: swap a downloaded aoe2-winloss bundle over the install, then relaunch.

Run by the app (see ``aoe2winloss/selfupdate.py``) from a *temp-copied* runtime, AFTER the
bundle has been downloaded and verified. It must NOT import the ``aoe2winloss`` package: it
overwrites that very tree and the install's ``python/``, so it depends on nothing inside the
install and uses the standard library only.

Sequence: wait for the app process to exit (releasing Windows file locks) -> back up the
files it is about to overwrite -> extract and copy the new bundle over the install
(*non-purging*: only files the release ships are written; ``settings.env`` and custom
overlays are never touched) -> on any failure, restore the backup -> relaunch the app ->
best-effort cleanup. A one-line ``update.log`` is left in the temp dir for diagnostics.
"""

import argparse
import os
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

# Files that must never be overwritten even if a future bundle shipped one (belt and
# suspenders -- the release zip does not contain settings.env today).
PROTECTED = {"settings.env"}


def _alive(pid):
    """True if process ``pid`` is still running (best-effort, cross-platform)."""
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=10,
            )
            return f" {pid} " in f" {out.stdout} "
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False
    except Exception:
        return False


def _wait_for_exit(pid, timeout=60):
    """Poll until ``pid`` is gone or ``timeout`` elapses. Returns True if it exited."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.25)
    return not _alive(pid)


def _files(root):
    for path in Path(root).rglob("*"):
        if path.is_file():
            yield path


def copy_over(src, dst, backup=None, protected=PROTECTED):
    """Copy every file under ``src`` into ``dst``, overwriting -- but never deleting.

    Non-purging: files present in ``dst`` but not in ``src`` (e.g. ``settings.env``, a
    user's custom overlay, or a module removed in a newer release) are left in place. When
    ``backup`` is given, an existing target is copied there first so the change can be
    rolled back.
    """
    src, dst = Path(src), Path(dst)
    for f in _files(src):
        rel = f.relative_to(src)
        if str(rel).replace("\\", "/") in protected:
            continue
        target = dst / rel
        if backup is not None and target.exists():
            saved = Path(backup) / rel
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, saved)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)


def _restore(backup, dst):
    for f in _files(backup):
        rel = f.relative_to(Path(backup))
        target = Path(dst) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)


def apply_bundle(zip_path, install, top="aoe2-winloss", backup=None):
    """Extract ``zip_path`` and copy the bundle tree over ``install`` (non-purging).

    Returns the install path. The bundle nests everything under ``top/``; if that dir is
    absent (an unexpected shape) the extract root is used instead.
    """
    zip_path = Path(zip_path)
    extract = zip_path.parent / "extract"
    if extract.exists():
        shutil.rmtree(extract, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(extract)
    src = extract / top
    if not src.is_dir():
        src = extract
    copy_over(src, install, backup=backup)
    return Path(install)


def _relaunch(launcher):
    launcher = Path(launcher)
    cwd = str(launcher.parent)
    try:
        if os.name == "nt":
            subprocess.Popen(
                ["cmd", "/c", "start", "", str(launcher)], cwd=cwd, close_fds=True,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        else:
            subprocess.Popen(["bash", str(launcher)], cwd=cwd,
                             start_new_session=True, close_fds=True)
    except Exception:
        pass


def _log(tmp, message):
    try:
        with open(Path(tmp) / "update.log", "a", encoding="utf-8") as handle:
            handle.write(message + "\n")
    except Exception:
        pass


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--zip", required=True)
    parser.add_argument("--install", required=True)
    parser.add_argument("--relaunch", required=True)
    parser.add_argument("--top", default="aoe2-winloss")
    parser.add_argument("--tmp", required=True)
    args = parser.parse_args(argv)

    _wait_for_exit(args.pid)
    time.sleep(0.5)  # small grace for OS file handles to release after exit

    tmp = Path(args.tmp)
    backup = tmp / "backup"
    if backup.exists():
        shutil.rmtree(backup, ignore_errors=True)
    backup.mkdir(parents=True, exist_ok=True)

    ok = True
    try:
        apply_bundle(args.zip, args.install, top=args.top, backup=backup)
        _log(tmp, "update applied")
    except Exception as exc:
        ok = False
        try:
            _restore(backup, args.install)
            _log(tmp, f"update failed, rolled back: {exc}")
        except Exception as restore_exc:
            _log(tmp, f"update failed AND rollback failed: {exc} / {restore_exc}")

    _relaunch(args.relaunch)
    # Reclaim the big extraction; leave python/ (we are running under it), backup and log.
    shutil.rmtree(tmp / "extract", ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
