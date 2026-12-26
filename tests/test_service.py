import os
from types import SimpleNamespace

import pytest

from peripheral_driver import config
from peripheral_driver.hidpp import DeviceUnreachable
from peripheral_driver.service import Service

KEY = "046d:b342:ab"
NODE = SimpleNamespace(path="/dev/hidraw9")


class FakeChannel:
    def __init__(self):
        self.read, self.write = os.pipe()
        self.closed = False
        self.on_event = None

    def fileno(self):
        return self.read

    def close(self):
        self.closed = True
        os.close(self.read)
        os.close(self.write)


class FakeDevice:
    def __init__(self, online=True):
        self.channel = FakeChannel()
        self.index, self.key, self.name = 1, KEY, "fake"
        self.features = {0x1B04: 8, 0x1D4B: 4}
        self.online = online
        self.awake = online
        self.calls = []

    def refresh(self):
        self.online = self.awake
        return self.online

    def _record(self, *call):
        if not self.awake:
            raise DeviceUnreachable("asleep")
        self.calls.append(call)

    def set_fn_keys(self, value):
        self._record("fn", value)

    def set_control(self, cid, diverted, target=0):
        self._record("control", cid, diverted)


class FakeKeyboard:
    def __init__(self):
        self.log = []

    def press(self, codes):
        self.log.append(("press", codes))

    def release(self, codes):
        self.log.append(("release", codes))

    def close(self):
        self.log.append(("close",))


BUTTONS = {82: {"type": "key", "keys": "ctrl+c"},
           83: {"type": "command", "argv": ["true", "a b"]}}


@pytest.fixture
def make(tmp_path):
    services = []

    def build(device, nodes=None, keyboard=FakeKeyboard):
        path = str(tmp_path / "config.json")
        config.save({"devices": {KEY: {"fn_keys": True, "buttons": BUTTONS}}}, path)
        world = SimpleNamespace(nodes=[NODE] if nodes is None else nodes, spawned=[])
        world.service = Service(path, lambda: world.nodes, lambda _n: [device], keyboard,
                                world.spawned.append, lambda f, *a: f(*a))
        world.service.reload()
        world.service.scan()
        services.append(world.service)
        return world

    yield build
    for service in services:
        service.stop()


def press(device, *cids):
    data = b"".join(c.to_bytes(2, "big") for c in cids).ljust(16, b"\0")
    device.channel.on_event(1, 8, 0, data)


def test_waits_for_device_and_applies(make):
    device = FakeDevice()
    world = make(device, nodes=[])
    assert not device.calls
    world.nodes = [NODE]
    world.service.tick()
    assert sorted(device.calls) == [("control", 82, True), ("control", 83, True), ("fn", True)]


def test_buttons(make):
    device = FakeDevice()
    world = make(device)
    press(device, 82)
    press(device, 82, 83)
    press(device)
    keyboard = world.service._keyboard
    assert keyboard.log == [("press", [29, 46]), ("release", [29, 46])]
    assert world.spawned == [["true", "a b"]]


def test_app_button(make):
    device = FakeDevice()
    world = make(device)
    opened = []
    world.service._launch = opened.append
    config.save({"devices": {KEY: {"buttons": {90: {"type": "app", "id": "x.desktop"}}}}},
                world.service.config_path)
    world.service._config_changed()
    press(device, 90)
    press(device)
    assert ("control", 90, True) in device.calls and opened == ["x.desktop"]


def test_missing_app_is_only_logged(monkeypatch):
    from peripheral_driver import service
    warnings = []
    monkeypatch.setattr(service.log, "warning", lambda text, *args: warnings.append(text % args))
    service._launch("no-such-app.desktop")
    assert warnings == ["application no-such-app.desktop is not installed"]


def test_sleeping_device_is_configured_on_wake(make):
    device = FakeDevice(online=False)
    make(device)
    assert not device.calls
    device.awake = True
    device.channel.on_event(1, 0x41, 1, b"\x00\x00\x00")
    assert ("fn", True) in device.calls
    device.calls.clear()
    device.channel.on_event(1, 4, 0, b"\x01\x01")
    assert ("control", 82, True) in device.calls


@pytest.mark.parametrize("cause", ["link", "node"])
def test_disconnect_releases_held_keys(make, cause):
    device = FakeDevice()
    world = make(device)
    press(device, 82)
    keyboard = world.service._keyboard
    if cause == "link":
        device.channel.on_event(1, 0x41, 1, b"\x40\x00\x00")
    else:
        world.nodes = []
        world.service.tick()
        assert device.channel.closed
    assert keyboard.log[-1] == ("release", [29, 46])


def test_changing_a_held_button_releases_its_keys(make):
    device = FakeDevice()
    world = make(device)
    press(device, 82)
    config.save({"devices": {KEY: {}}}, world.service.config_path)
    world.service._config_changed()
    assert ("control", 82, False) in device.calls
    assert world.service._keyboard.log[-1] == ("release", [29, 46])


def test_stop_restores_buttons(make):
    device = FakeDevice()
    world = make(device)
    device.calls.clear()
    keyboard = world.service._keyboard
    world.service.stop()
    assert sorted(device.calls) == [("control", 82, False), ("control", 83, False)]
    assert device.channel.closed and keyboard.log == [("close",)]


def test_broken_config_keeps_settings(make):
    device = FakeDevice()
    world = make(device)
    with open(world.service.config_path, "w") as f:
        f.write("{")
    assert not world.service.reload()
    device.calls.clear()
    world.service.configure(device)
    assert ("fn", True) in device.calls
    with open(world.service.config_path) as f:
        assert f.read() == "{"


def test_no_virtual_keyboard_leaves_key_button_alone(make):
    def broken():
        raise PermissionError("uinput")

    device = FakeDevice()
    make(device, keyboard=broken)
    assert ("control", 82, True) not in device.calls
    assert ("control", 83, True) in device.calls
