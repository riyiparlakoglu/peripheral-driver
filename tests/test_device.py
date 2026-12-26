import contextlib
import unittest
from unittest import mock

from peripheral_driver import device as dev
from peripheral_driver.hidpp import Channel, HidppError
from peripheral_driver.hidraw import HidNode


def u16(value):
    return value.to_bytes(2, "big")


class Peripheral:
    def __init__(self, features, handlers=None, name=b"Keys", kind=0):
        self.ids = [0, dev.FEATURE_SET, dev.DEVICE_NAME, *features]
        self.name, self.kind = name, kind
        self.handlers = handlers or {}
        self.calls = []

    def __call__(self, index, function, params):
        feature = self.ids[index]
        if feature == 0:
            wanted = int.from_bytes(params[:2], "big")
            return bytes((self.ids.index(wanted) if wanted in self.ids else 0,))
        if feature == dev.FEATURE_SET:
            return bytes((len(self.ids) - 1,)) if function == 0 else u16(self.ids[params[0]])
        if feature == dev.DEVICE_NAME:
            if function == 0:
                return bytes((len(self.name),))
            return self.name[params[0]:params[0] + 16] if function == 1 else bytes((self.kind,))
        self.calls.append((feature, function, params))
        return self.handlers[feature, function](params)


class Bus:
    """Fake transport: slot -> Peripheral, plus Bolt registers. Absent slots sleep."""

    def __init__(self, peripherals, pairing=None):
        self.peripherals = peripherals
        self.pairing = pairing or {}
        self.queue = []
        self.writes = []
        self.closed = False

    def write(self, frame):
        report, index, sub_id, address = frame[:4]
        if report == 0x10:
            self.writes.append(frame)
            if sub_id == 0x83:
                page = frame[4]
                if page in self.pairing:
                    self.queue.append(bytes((0x11, index, sub_id, address))
                                      + self.pairing[page].ljust(16, b"\0"))
                else:
                    self.queue.append(bytes((0x10, index, 0x8F, sub_id, address, 3, 0)))
            else:
                self.queue.append(bytes((0x10, index, sub_id, address, 0, 0, 0)))
        elif index in self.peripherals:
            data = self.peripherals[index](sub_id, address >> 4, frame[4:])
            self.queue.append(bytes((0x11, index, sub_id, address)) + data.ljust(16, b"\0"))
        else:
            self.queue.append(bytes((0x10, index, 0x8F, sub_id, address, 9, 0)))

    def read(self, timeout):
        return self.queue.pop(0) if self.queue else None

    def exclusive(self):
        return contextlib.nullcontext()

    def fileno(self):
        return 7

    def close(self):
        self.closed = True


def make(features=(), handlers=None, **kwargs):
    peripheral = Peripheral(features, handlers, **kwargs)
    return dev.Device(Channel(Bus({1: peripheral})), 1, "k"), peripheral


def reply(*data):
    return lambda params: bytes(data)


class DeviceTest(unittest.TestCase):
    def test_identity(self):
        device, _ = make(name=b"MX Keys Mini For Business", kind=0)
        self.assertEqual(device.name, "MX Keys Mini For Business")
        self.assertEqual((device.kind, device.online), ("keyboard", True))
        self.assertEqual(device.features[dev.DEVICE_NAME], 2)
        self.assertEqual(make(kind=3)[0].kind, "mouse")

    def test_missing_features(self):
        device, _ = make()
        self.assertEqual((device.battery(), device.fn_keys(), device.dpi(), device.smartshift(),
                          device.wheel_inverted()), (None,) * 5)
        self.assertEqual((device.controls(), device.dpi_choices()), ([], []))
        with self.assertRaises(HidppError) as caught:
            device.set_dpi(800)
        self.assertEqual(caught.exception.feature, dev.ADJUSTABLE_DPI)

    def test_battery(self):
        device, _ = make([dev.BATTERY_STATUS], {(dev.BATTERY_STATUS, 0): reply(70, 50, 0)})
        self.assertEqual(device.battery(), dev.Battery(70, False))
        device, _ = make([dev.UNIFIED_BATTERY], {(dev.UNIFIED_BATTERY, 1): reply(0, 4, 1)})
        self.assertEqual(device.battery(), dev.Battery(50, True))

    def test_controls(self):
        info = u16(0x50) + u16(0x38) + bytes((0x31, 0, 1, 3, 1))
        device, peripheral = make([dev.REPROG_CONTROLS], {
            (dev.REPROG_CONTROLS, 0): reply(1),
            (dev.REPROG_CONTROLS, 1): lambda p: info,
            (dev.REPROG_CONTROLS, 3): lambda p: p,
        })
        [control] = device.controls()
        self.assertEqual(control, dev.Control(0x50, 0x38, 0x131, 1, 3))
        self.assertTrue(control.divertable and control.remappable)
        device.set_control(0x50, True)
        self.assertEqual(peripheral.calls[-1][2][:5], bytes((0, 0x50, 3, 0, 0)))
        device.set_control(0x50, False, 0x51)
        self.assertEqual(peripheral.calls[-1][2][:5], bytes((0, 0x50, 2, 0, 0x51)))

    def test_fn_keys(self):
        device, peripheral = make([dev.NEW_FN_INVERSION], {
            (dev.NEW_FN_INVERSION, 0): reply(1, 1), (dev.NEW_FN_INVERSION, 1): lambda p: p})
        self.assertFalse(device.fn_keys())
        device.set_fn_keys(True)
        self.assertEqual(peripheral.calls[-1][2][0], 0)
        device, peripheral = make([dev.K375S_FN_INVERSION], {
            (dev.K375S_FN_INVERSION, 0): reply(0xFF, 0, 1),
            (dev.K375S_FN_INVERSION, 1): lambda p: p})
        self.assertTrue(device.fn_keys())
        device.set_fn_keys(False)
        self.assertEqual(peripheral.calls[-1][2][:2], b"\xff\x01")

    def test_dpi(self):
        stream = b"".join(map(u16, (400, 0xE000 | 100, 800, 1000, 1200, 1400, 1600, 2000, 0))) + bytes(12)
        device, peripheral = make([dev.ADJUSTABLE_DPI], {
            (dev.ADJUSTABLE_DPI, 1): lambda p: b"\0" + stream[15 * p[2]:15 * p[2] + 15],
            (dev.ADJUSTABLE_DPI, 2): lambda p: b"\0" + u16(0) + u16(1000),
            (dev.ADJUSTABLE_DPI, 3): lambda p: p,
        })
        self.assertEqual(device.dpi_choices(),
                         [400, 500, 600, 700, 800, 1000, 1200, 1400, 1600, 2000])
        self.assertEqual(device.dpi(), 1000)
        device.set_dpi(1600)
        self.assertEqual(peripheral.calls[-1][2][:3], b"\0\x06\x40")

    def test_dpi_page_number_ignored(self):
        page = b"\0" + b"".join(map(u16, range(100, 800, 100))) + b"\x03"
        device, peripheral = make([dev.ADJUSTABLE_DPI], {(dev.ADJUSTABLE_DPI, 1): lambda p: page})
        self.assertEqual(device.dpi_choices(), list(range(100, 800, 100)))
        self.assertEqual(len(peripheral.calls), 2)

    def test_smartshift_and_wheel(self):
        device, peripheral = make([dev.SMART_SHIFT_ENHANCED, dev.HIRES_WHEEL], {
            (dev.SMART_SHIFT_ENHANCED, 1): reply(2, 10, 50),
            (dev.SMART_SHIFT_ENHANCED, 2): lambda p: p,
            (dev.HIRES_WHEEL, 1): reply(0x02),
            (dev.HIRES_WHEEL, 2): lambda p: p,
        })
        self.assertEqual(device.smartshift(), dev.SmartShift(2, 10, 50))
        device.set_smartshift(mode=1)
        self.assertEqual(peripheral.calls[-1][2][:3], b"\x01\0\0")
        self.assertFalse(device.wheel_inverted())
        device.set_wheel_inverted(True)
        self.assertEqual(peripheral.calls[-1][2][0], 0x06)

    def test_smartshift_basic(self):
        device, peripheral = make([dev.SMART_SHIFT], {
            (dev.SMART_SHIFT, 0): reply(1, 8, 8), (dev.SMART_SHIFT, 1): lambda p: p})
        self.assertEqual(device.smartshift(), dev.SmartShift(1, 8))
        device.set_smartshift(auto_disengage=20)
        self.assertEqual(peripheral.calls[-1][2][:2], b"\0\x14")


class OpenDevices(unittest.TestCase):
    def open(self, bus, product, name="Node", notifications=False):
        node = HidNode("/fake", 5, 0x46D, product, name, "aa:bb:cc:dd:ee:ff")
        with mock.patch.object(dev, "HidrawTransport", return_value=bus):
            return dev.open_devices([node], notifications)

    def test_bluetooth(self):
        keyboard = Peripheral([dev.DEVICE_INFO], {
            (dev.DEVICE_INFO, 0): reply(1, 0xDE, 0xAD, 0xBE, 0xEF)}, name=b"K380")
        [device] = self.open(Bus({0xFF: keyboard}), 0xB342)
        self.assertEqual((device.key, device.name, device.index),
                         ("046d:b342:deadbeef", "K380", 0xFF))

    def test_bolt_with_sleeping_device(self):
        def record(page, kind, wpid, unit):
            return bytes((page, kind)) + wpid.to_bytes(2, "little") + bytes.fromhex(unit)

        bus = Bus({1: Peripheral([], name=b"MX Keys")}, {
            0x51: record(0x51, 1, 0xB369, "01020304"),
            0x52: record(0x52, 2, 0xB034, "05060708"),
            0x62: b"\x62\x01\x09MX Master",
        })
        keys, mouse = self.open(bus, dev.BOLT_PRODUCT)
        self.assertEqual((keys.key, keys.name, keys.online), ("046d:b369:01020304", "MX Keys", True))
        self.assertEqual((mouse.key, mouse.name, mouse.kind, mouse.online),
                         ("046d:b034:05060708", "MX Master", "mouse", False))
        self.assertEqual((mouse.features, mouse.battery()), ({}, None))
        self.assertIs(keys.channel, mouse.channel)
        self.assertFalse([w for w in bus.writes if w[2] == 0x80])
        self.open(bus, dev.BOLT_PRODUCT, notifications=True)
        self.assertIn(bytes((0x10, 0xFF, 0x80, 0x00, 0, 1, 0)), bus.writes)
        bus.peripherals[2] = Peripheral([], name=b"MX Master 3S", kind=3)
        self.assertTrue(mouse.refresh())
        self.assertEqual(mouse.name, "MX Master 3S")

    def test_failures_are_skipped(self):
        bus = Bus({})
        self.assertEqual(self.open(bus, 0xB342), [])
        self.assertTrue(bus.closed)
        node = HidNode("/fake", 5, 0x46D, 0xB342, "n", "")
        with mock.patch.object(dev, "HidrawTransport", side_effect=PermissionError):
            self.assertEqual(dev.open_devices([node]), [])


if __name__ == "__main__":
    unittest.main()
