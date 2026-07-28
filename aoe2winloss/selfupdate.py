"""In-app self-update: download a newer release bundle and hand off to an external
updater that swaps it in and relaunches.

Why an external process: while the app runs, the embeddable ``python/`` (python.exe +
DLLs) is *locked* on Windows and cannot be overwritten by the app itself. So the swap is
done by :mod:`aoe2winloss._apply_update`, run from a *temp-copied* runtime -- it waits for
this process to exit (releasing the locks), overwrites the install, and relaunches. That
also sidesteps the Windows ``os.execv``/``.bat`` restart quirks entirely.

Scope: the *bundled Windows install* self-applies. Source checkouts (with a ``python/``
absent, or a ``.git`` present) get notify-only -- the caller points them at the Releases
page instead of unzipping over a git tree. See docs/design.adoc "Update model".

Safety: verify the download *before* tearing anything down; the updater backs up what it
overwrites and rolls back on failure; the overwrite is *non-purging* so ``settings.env``
and custom overlays survive (they are simply never written and never deleted).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from . import update

# Top-level directory inside the bundle zip (see build-windows-bundle.sh: it zips "$NAME").
BUNDLE_TOP = "aoe2-winloss"
_MAX_DOWNLOAD = 250 * 1024 * 1024  # sanity cap; the bundle is ~11 MB today

# Process exit code the app returns when it is quitting *to be restarted by the staged
# updater* (not a normal stop). The Windows launcher checks it and closes its console
# instead of pausing, so the old window doesn't linger while the updater relaunches.
RESTART_EXIT_CODE = 42


class UpdateError(Exception):
    """A self-update step failed (download, verify, or apply). Message is user-facing."""


def _win():
    return os.name == "nt"


def _runtime_exe(python_dir):
    """Path to the interpreter inside a bundled ``python/`` dir, per platform."""
    return python_dir / ("python.exe" if _win() else "bin/python3")


def install_dir():
    """The install root -- the directory that holds ``aoe2winloss/``, ``python/`` etc."""
    return Path(__file__).resolve().parent.parent


def is_bundled():
    """True for a self-updatable bundled install (embeddable runtime present, not a checkout)."""
    root = install_dir()
    return _runtime_exe(root / "python").exists() and not (root / ".git").exists()


def launcher_path():
    """The double-click launcher to relaunch after an update (platform-specific)."""
    root = install_dir()
    return root / ("Start AoE2 Counter.bat" if _win() else "run.sh")


# --- cached availability check (for the /api/update endpoint) -------------------------
_cache = {"at": 0.0, "info": None, "err": None}
_cache_lock = threading.Lock()


def check(current, ttl=300, force=False, opener=None):
    """Return ``(info, error)`` for a possible update, caching the result for ``ttl`` s.

    ``info`` is :func:`update.available_update`'s dict (or None); ``error`` is a string if
    the check itself failed. Cached so the config page can poll ``/api/update`` cheaply
    without hammering the GitHub API (unauthenticated: 60 requests/hour).
    """
    now = time.time()
    with _cache_lock:
        if not force and _cache["at"] and (now - _cache["at"]) < ttl:
            return _cache["info"], _cache["err"]
    try:
        info, err = update.available_update(current, opener=opener), None
    except Exception as exc:  # offline / rate-limited / parse -- report, don't raise
        info, err = None, str(exc)
    with _cache_lock:
        _cache.update(at=now, info=info, err=err)
    return info, err


# --- download + verify ---------------------------------------------------------------
def download(url, dest, size_hint=None, timeout=120, opener=None):
    """Stream ``url`` to ``dest`` (size-capped). Raises :class:`UpdateError` on failure."""
    request = urllib.request.Request(url, headers={"User-Agent": update.USER_AGENT})
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    dest = Path(dest)
    try:
        with open_fn(request, timeout=timeout) as response, open(dest, "wb") as out:
            total = 0
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_DOWNLOAD:
                    raise UpdateError("download exceeds the size cap")
                out.write(chunk)
    except UpdateError:
        raise
    except Exception as exc:
        raise UpdateError(f"download failed: {exc}") from exc
    return dest


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _zip_version(zf, init_name):
    text = zf.read(init_name).decode("utf-8", "replace")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else None


def verify(zip_path, tag, sha256=None):
    """Validate a downloaded bundle before it is applied. Raises :class:`UpdateError`.

    Checks (in order): optional SHA-256 (corruption only -- see
    :func:`update._sha256_for`), that it is a real zip with the expected layout, and that
    the bundle's embedded ``__version__`` matches ``tag``.
    """
    if sha256 and _sha256(zip_path) != sha256.lower():
        raise UpdateError("checksum mismatch (corrupt download)")
    if not zipfile.is_zipfile(zip_path):
        raise UpdateError("not a valid zip")
    init_name = f"{BUNDLE_TOP}/aoe2winloss/__init__.py"
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        has_runtime = any(n.startswith(f"{BUNDLE_TOP}/python/") for n in names)
        if init_name not in names or not has_runtime:
            raise UpdateError("unexpected bundle layout")
        version = _zip_version(zf, init_name)
    want = tag.lstrip("vV")
    if version != want:
        raise UpdateError(f"bundle version {version!r} does not match tag {want!r}")


# --- staging + spawn the detached updater --------------------------------------------
def stage_and_spawn(zip_path, tag, log=None):
    """Stage the updater + a runtime copy in a temp dir and launch it detached.

    Copies the install's ``python/`` (about to be overwritten) and the stdlib-only
    ``_apply_update.py`` out to ``%TEMP%``, then spawns the updater as an independent
    process. The caller must then shut the app down so the file locks release. Returns the
    temp staging dir.
    """
    root = install_dir()
    tmp = Path(tempfile.mkdtemp(prefix="aoe2wl-upd-"))
    shutil.copytree(root / "python", tmp / "python")
    runner = tmp / "_apply_update.py"
    shutil.copy(Path(__file__).resolve().parent / "_apply_update.py", runner)
    zip_dst = tmp / Path(zip_path).name
    if Path(zip_path).resolve() != zip_dst.resolve():
        shutil.copy(zip_path, zip_dst)
    python = _runtime_exe(tmp / "python")
    args = [
        str(python), str(runner),
        "--pid", str(os.getpid()),
        "--zip", str(zip_dst),
        "--install", str(root),
        "--relaunch", str(launcher_path()),
        "--top", BUNDLE_TOP,
        "--tmp", str(tmp),
    ]
    kwargs = {"close_fds": True, "cwd": str(tmp)}
    if _win():
        kwargs["creationflags"] = (subprocess.DETACHED_PROCESS
                                   | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, **kwargs)
    if log:
        log.info(f"update {tag} staged -- the app will restart to finish installing.")
    return tmp


def schedule_restart(server, delay=0.4):
    """Stop ``server`` shortly after (lets the HTTP response flush), so the process exits.

    ``server.serve_forever()`` returns, the CLI's ``run()`` unwinds normally, and the
    process ends -- which is what the staged updater is waiting for before it overwrites
    the (now unlocked) files and relaunches.
    """
    def _stop():
        time.sleep(delay)
        try:
            server.shutdown()
        except Exception:
            pass
    threading.Thread(target=_stop, daemon=True).start()
