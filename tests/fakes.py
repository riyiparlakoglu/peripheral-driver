"""Stand-ins for BlueZ and HID++ devices. Nothing here touches the real system."""
import os
import subprocess
import time

from gi.repository import GLib

from peripheral_driver.bluez import AdapterState, BtDevice
from peripheral_driver.device import Battery, Control, SmartShift
from peripheral_driver.hidraw import HidNode
from peripheral_driver.ui.backend import Devices

HCI = "/org/bluez/hci0"


def bt(number, name, product, icon, **values):
    address = f"AA:BB:CC:DD:EE:{number:02X}"
    fields = dict(paired=True, bonded=True, trusted=True, connected=False, blocked=False,
                  rssi=None, modalias=f"usb:v046Dp{product:04X}d0001")
    fields.update(values)
    return BtDevice(path=f"{HCI}/dev_{address.replace(':', '_')}", address=address,
                    address_type="public", name=name, icon=icon, **fields)


class FakeBluez:
    def __init__(self):
        self.on_changed = None
        self.calls = []
        self.powered = True
        self.scanning = False
        self.items = [
            bt(1, "Keyboard K380", 0xB342, "input-keyboard", bonded=False),
            bt(2, "MX Master 3", 0xB023, "input-mouse", connected=True),
            bt(3, "MX Master 3", 0xB023, "input-mouse", paired=False, bonded=False,
               trusted=False),
        ]
        self.nearby = bt(9, "Pebble K380s", 0xB380, "input-keyboard", paired=False,
                         bonded=False, trusted=False, rssi=-50)
        self._timers = []

    def devices(self):
        return list(self.items)

    def adapter_state(self):
        return AdapterState(HCI, "00:11:22:33:44:55", self.powered, self.scanning)

    def device(self, path):
        return next(d for d in self.items if d.path == path)

    def _changed(self):
        if self.on_changed:
            self.on_changed()

    def _later(self, milliseconds, function):
        def run():
            self._timers.remove(source)
            function()
            return False

        source = GLib.timeout_add(milliseconds, run)
        self._timers.append(source)

    def _reply(self, callback, *args):
        if callback:
            GLib.idle_add(lambda: callback(*args) and False)

    def start_scan(self, on_done=None):
        self.calls.append("start_scan")
        self.scanning = True
        if not any(d.path == self.nearby.path for d in self.items):
            self.items.append(self.nearby)
        self._reply(on_done, None)

    def stop_scan(self, on_done=None):
        self.calls.append("stop_scan")
        self.scanning = False
        self._reply(on_done, None)

    def pair(self, path, on_code, on_done):
        self.calls.append(("pair", path))

        def finish():
            device = self.device(path)
            device.paired = device.bonded = device.trusted = device.connected = True
            device.rssi = None
            on_done(None)
            self._changed()

        self._later(500, lambda: on_code("042137", 0, None))
        self._later(8000, finish)

    def cancel_pair(self):
        self.calls.append("cancel_pair")
        for source in self._timers:
            GLib.source_remove(source)
        self._timers = []

    def connect(self, path, on_done):
        self.calls.append(("connect", path))
        self._reply(on_done, "connect-failed")

    def trust(self, path, on_done=None):
        self.calls.append(("trust", path))
        self.device(path).trusted = True
        self._reply(on_done, None)

    def unblock(self, path, on_done=None):
        self.device(path).blocked = False
        self._reply(on_done, None)

    def power_on(self, on_done=None):
        self.powered = True
        self._reply(on_done, None)

    def remove(self, path, on_done=None):
        self.calls.append(("remove", path))
        self.items = [d for d in self.items if d.path != path]
        self._reply(on_done, None)
        self._changed()


class FakeChannel:
    def close(self):
        pass


class FakeDevice:
    def __init__(self, key, name, kind):
        self.channel = FakeChannel()
        self.key = key
        self.name = name
        self.kind = kind
        self.online = True

    def refresh(self):
        return self.online

    def battery(self):
        return Battery(70 if self.kind == "mouse" else 90, False)

    def controls(self):
        if self.kind == "mouse":
            return [Control(0x50, 0x38, 0x01, 1, 0), Control(0x53, 0x3C, 0x31, 1, 1),
                    Control(0x56, 0x3E, 0x31, 1, 1), Control(0xC3, 0x9C, 0x31, 2, 3),
                    Control(0xD7, 0xB4, 0xA0, 3, 0)]
        return [Control(0xBB, 1, 0x3A, 0, 0, 4), Control(0xE5, 2, 0x34, 0, 0, 9),
                Control(0xD1, 3, 0x14, 0, 0), Control(0xBE, 4, 0x38, 0, 0)]

    def fn_keys(self):
        return False if self.kind == "keyboard" else None

    def dpi(self):
        return 1000 if self.kind == "mouse" else None

    def dpi_choices(self):
        return list(range(200, 4001, 50)) if self.kind == "mouse" else []

    def smartshift(self):
        return SmartShift(2, 20) if self.kind == "mouse" else None

    def wheel_inverted(self):
        return False if self.kind == "mouse" else None


MOUSE = HidNode("/fake/hidraw0", 5, 0x046D, 0xB023, "MX Master 3", "aa:bb:cc:dd:ee:02")
RECEIVER = HidNode("/fake/hidraw1", 3, 0x046D, 0xC548, "Logi Bolt", "")


def fake_devices(access=lambda path: True):
    found = {MOUSE: [FakeDevice("046d:b023:01", "MX Master 3", "mouse")],
             RECEIVER: [FakeDevice("046d:b366:02", "MX Keys", "keyboard")]}
    return Devices(lambda: [MOUSE, RECEIVER], lambda nodes: found[nodes[0]], access)


class FakeService:
    def __init__(self, active=False):
        self.active = active

    def is_active(self):
        return self.active

    def start(self):
        self.active = True
        return True


def start_broadway(number, port):
    """Run a private Broadway display so nothing opens on the desktop."""
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):
        os.environ.pop(name, None)
    os.environ.update(GDK_BACKEND="broadway", BROADWAY_DISPLAY=f":{number}",
                      GSETTINGS_BACKEND="memory", NO_AT_BRIDGE="1")
    server = subprocess.Popen(
        ["gtk4-broadwayd", "--address=127.0.0.1", f"--port={port}", f":{number}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    if server.poll() is not None:
        raise RuntimeError(f"gtk4-broadwayd could not start on display {number}, port {port}")
    return server
