import json

import pytest

from peripheral_driver import config

DATA = {"devices": {"046d:b342:ab": {
    "fn_keys": True, "buttons": {82: {"type": "key", "keys": "ctrl+c"}}}}}


def test_missing_file_is_empty(tmp_path):
    assert config.load(str(tmp_path / "none.json")) == {"devices": {}}


def test_round_trip(tmp_path):
    path = tmp_path / "sub" / "config.json"
    config.save(DATA, str(path))
    assert config.load(str(path)) == DATA
    assert [p.name for p in path.parent.iterdir()] == ["config.json"]


@pytest.mark.parametrize("text", [
    "{", "[]", '{"devices": {"k": {"dpi": "fast"}}}',
    '{"devices": {"k": {"buttons": {"82": {"type": "command", "argv": "rm -rf"}}}}}',
    '{"devices": {"k": {"buttons": {"x": {"type": "default"}}}}}',
])
def test_broken_file_is_never_overwritten(tmp_path, text):
    path = tmp_path / "config.json"
    path.write_text(text)
    with pytest.raises(config.ConfigError):
        config.load(str(path))
    with pytest.raises(config.ConfigError):
        config.save(DATA, str(path))
    assert path.read_text() == text


def test_default_path(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config.save(DATA)
    assert json.loads((tmp_path / "peripheral-driver" / "config.json").read_text())
