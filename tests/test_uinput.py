import re
import struct

import pytest

from peripheral_driver import uinput


@pytest.fixture
def calls(monkeypatch):
    log = []
    monkeypatch.setattr(uinput.os, "open", lambda *a: 99)
    monkeypatch.setattr(uinput.os, "close", lambda fd: log.append(("close",)))
    monkeypatch.setattr(uinput.os, "write", lambda fd, data: log.append(
        ("event", *struct.unpack("llHHi", data)[2:])))
    monkeypatch.setattr(uinput.fcntl, "ioctl", lambda fd, *a: log.append(("ioctl", a[0])))
    return log


def events(log):
    return [e[1:] for e in log if e[0] == "event"]


def test_ioctl_numbers():
    def ioc(direction, number, size):
        return direction << 30 | size << 16 | ord("U") << 8 | number

    assert uinput.UI_DEV_CREATE == ioc(0, 1, 0)
    assert uinput.UI_DEV_DESTROY == ioc(0, 2, 0)
    assert uinput.UI_DEV_SETUP == ioc(1, 3, uinput._SETUP.size)
    assert uinput.UI_SET_EVBIT == ioc(1, 100, 4)
    assert uinput.UI_SET_KEYBIT == ioc(1, 101, 4)
    with open("/usr/include/linux/uinput.h", encoding="utf-8") as f:
        assert re.search(r"_IOW\(UINPUT_IOCTL_BASE, 101, int\)", f.read())


def test_press_and_release_order(calls):
    keyboard = uinput.UInput()
    keyboard.press([29, 46])
    keyboard.release([29, 46])
    assert events(calls) == [(1, 29, 1), (1, 46, 1), (0, 0, 0),
                             (1, 46, 0), (1, 29, 0), (0, 0, 0)]


def test_shared_modifier_and_close(calls):
    keyboard = uinput.UInput()
    keyboard.press([29, 46])
    keyboard.press([29, 47])
    calls.clear()
    keyboard.release([29, 46])
    assert events(calls) == [(1, 46, 0), (0, 0, 0)]
    calls.clear()
    keyboard.close()
    keyboard.close()
    assert sorted(e for e in events(calls) if e[0] == 1) == [(1, 29, 0), (1, 47, 0)]
    assert calls[-2:] == [("ioctl", uinput.UI_DEV_DESTROY), ("close",)]
