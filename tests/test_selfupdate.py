"""Unit coverage for the in-app self-update helpers (download / verify / detect / cache).

All offline: the network is exercised via an injected opener, and ``install_dir`` is
monkeypatched to a temp layout. The actual file swap lives in ``_apply_update`` (tested
separately); the detached spawn is integration-only (needs a real bundled runtime).
"""

import os
import zipfile

import pytest

from aoe2winloss import selfupdate


def _fake_bundle(path, version="9.9.9", top=selfupdate.BUNDLE_TOP):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{top}/aoe2winloss/__init__.py", f'__version__ = "{version}"\n')
        zf.writestr(f"{top}/python/python.exe", "runtime marker")
        zf.writestr(f"{top}/overlay/retro.html", "<html>")
    return path


# --- verify ----------------------------------------------------------------------

def test_verify_accepts_good_bundle(tmp_path):
    selfupdate.verify(_fake_bundle(tmp_path / "b.zip", "9.9.9"), "v9.9.9")  # no raise


def test_verify_rejects_version_mismatch(tmp_path):
    with pytest.raises(selfupdate.UpdateError):
        selfupdate.verify(_fake_bundle(tmp_path / "b.zip", "9.9.8"), "v9.9.9")


def test_verify_rejects_bad_layout(tmp_path):
    p = tmp_path / "b.zip"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("random.txt", "x")
    with pytest.raises(selfupdate.UpdateError):
        selfupdate.verify(p, "v9.9.9")


def test_verify_rejects_non_zip(tmp_path):
    p = tmp_path / "b.zip"
    p.write_bytes(b"not a zip at all")
    with pytest.raises(selfupdate.UpdateError):
        selfupdate.verify(p, "v9.9.9")


def test_verify_rejects_checksum_mismatch(tmp_path):
    z = _fake_bundle(tmp_path / "b.zip")
    with pytest.raises(selfupdate.UpdateError):
        selfupdate.verify(z, "v9.9.9", sha256="00" * 32)


def test_verify_accepts_matching_checksum(tmp_path):
    z = _fake_bundle(tmp_path / "b.zip")
    selfupdate.verify(z, "v9.9.9", sha256=selfupdate._sha256(z))  # no raise


# --- bundled detection -----------------------------------------------------------

def test_is_bundled_detection(tmp_path, monkeypatch):
    root = tmp_path / "install"
    exe = selfupdate._runtime_exe(root / "python")
    exe.parent.mkdir(parents=True)
    exe.write_text("x")
    monkeypatch.setattr(selfupdate, "install_dir", lambda: root)
    assert selfupdate.is_bundled() is True
    (root / ".git").mkdir()  # a checkout is not a self-updatable bundle
    assert selfupdate.is_bundled() is False


def test_is_bundled_false_without_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(selfupdate, "install_dir", lambda: tmp_path)
    assert selfupdate.is_bundled() is False


# --- download --------------------------------------------------------------------

class _Resp:
    def __init__(self, data):
        self._data = data

    def read(self, n=-1):
        if not self._data:
            return b""
        cut = len(self._data) if n is None or n < 0 else n
        chunk, self._data = self._data[:cut], self._data[cut:]
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Opener:
    def __init__(self, data):
        self.data = data

    def open(self, request, timeout=None):
        return _Resp(self.data)


def test_download_streams_to_file(tmp_path):
    dest = tmp_path / "out.zip"
    selfupdate.download("http://x/out.zip", dest, opener=_Opener(b"payload-bytes"))
    assert dest.read_bytes() == b"payload-bytes"


# --- cached check ----------------------------------------------------------------

def test_check_caches_result(monkeypatch):
    calls = []

    def fake(current, opener=None):
        calls.append(current)
        return {"tag": "v9.9.9"}

    monkeypatch.setattr(selfupdate.update, "available_update", fake)
    selfupdate._cache.update(at=0.0, info=None, err=None)
    info, err = selfupdate.check("0.1.0", force=True)
    assert info == {"tag": "v9.9.9"} and err is None
    selfupdate.check("0.1.0")  # within ttl -> served from cache
    assert len(calls) == 1


def test_check_reports_error_without_raising(monkeypatch):
    def boom(current, opener=None):
        raise RuntimeError("offline")

    monkeypatch.setattr(selfupdate.update, "available_update", boom)
    selfupdate._cache.update(at=0.0, info=None, err=None)
    info, err = selfupdate.check("0.1.0", force=True)
    assert info is None and "offline" in err
