from aoe2winloss import update


class FakeLog:
    def __init__(self):
        self.infos = []

    def info(self, message):
        self.infos.append(message)

    def error(self, message):
        pass


def test_version_tuple_parsing_and_order():
    # Normalised to semver (major, minor, patch); missing components default to 0.
    assert update._version_tuple("v1.2.3") == (1, 2, 3)
    assert update._version_tuple("1.2.3") == (1, 2, 3)
    assert update._version_tuple("v2.0") == (2, 0, 0)
    assert update._version_tuple("") == (0, 0, 0)
    assert update._version_tuple("v1.2.3") > update._version_tuple("1.2.2")
    assert update._version_tuple("0.1.0") == update._version_tuple("v0.1.0")
    # A short tag must not sort as "less" than its zero-padded equivalent.
    assert update._version_tuple("2.0") == update._version_tuple("2.0.0")
    assert not (update._version_tuple("2.0") < update._version_tuple("2.0.0"))


def test_notifies_when_newer(monkeypatch):
    monkeypatch.setattr(update, "latest_release",
                        lambda repo=None, timeout=6: ("v9.9.9", "http://example/rel"))
    log = FakeLog()
    update.check_for_update("0.1.0", log)
    assert any("update available" in m and "v9.9.9" in m for m in log.infos)


def test_silent_when_not_newer(monkeypatch):
    monkeypatch.setattr(update, "latest_release",
                        lambda repo=None, timeout=6: ("v0.1.0", "http://example/rel"))
    log = FakeLog()
    update.check_for_update("0.1.0", log)
    assert log.infos == []


def test_fail_silent_on_error(monkeypatch):
    def boom(repo=None, timeout=6):
        raise RuntimeError("offline")

    monkeypatch.setattr(update, "latest_release", boom)
    log = FakeLog()
    update.check_for_update("0.1.0", log)  # must not raise
    assert log.infos == []
