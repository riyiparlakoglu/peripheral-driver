import logging
from dataclasses import dataclass

from .hidpp import Channel, DeviceUnreachable, HidppError
from .hidraw import BOLT_PRODUCT, LOGITECH, HidrawTransport

log = logging.getLogger(__name__)

DIRECT = 0xFF
UNSUPPORTED = 9

FEATURE_SET = 0x0001
DEVICE_INFO = 0x0003
DEVICE_NAME = 0x0005
BATTERY_STATUS = 0x1000
UNIFIED_BATTERY = 0x1004
REPROG_CONTROLS = 0x1B04
FN_INVERSION = 0x40A0
NEW_FN_INVERSION = 0x40A2
K375S_FN_INVERSION = 0x40A3
ADJUSTABLE_DPI = 0x2201
SMART_SHIFT = 0x2110
SMART_SHIFT_ENHANCED = 0x2111
HIRES_WHEEL = 0x2121

_REG_NOTIFICATIONS = 0x00
_REG_PAIRING = 0xB5


@dataclass(frozen=True)
class Battery:
    percent: int
    charging: bool


@dataclass(frozen=True)
class Control:
    cid: int
    task: int
    flags: int  # low byte: capability bits; high byte: additional flags
    group: int
    group_mask: int
    position: int = 0  # 4 for a key printed on F4; 0 if not in the F row

    @property
    def remappable(self):
        return bool(self.flags & 0x10)

    @property
    def divertable(self):
        return bool(self.flags & 0x20)

    @property
    def virtual(self):
        return bool(self.flags & 0x80)


@dataclass(frozen=True)
class SmartShift:
    mode: int  # 1 free spin, 2 ratchet
    auto_disengage: int
    torque: int | None = None


def _u16(data, offset=0):
    return int.from_bytes(data[offset:offset + 2], "big")


class Device:
    def __init__(self, channel, index, key, name="", kind="other"):
        self.channel = channel
        self.index = index
        self.key = key
        self.name = name
        self.kind = kind
        self.features = {}
        self.online = False
        self.refresh()

    def refresh(self):
        """Reread features and name; returns False while the device is asleep."""
        try:
            self.features = _read_features(self.channel, self.index)
            self.online = True
            self._read_identity()
        except DeviceUnreachable:
            self.online = False
        return self.online

    def _read_identity(self):
        if DEVICE_NAME not in self.features:
            return
        length = self._call(DEVICE_NAME, 0)[0]
        name = b""
        while len(name) < length:
            chunk = self._call(DEVICE_NAME, 1, bytes((len(name),)))[:length - len(name)]
            if not chunk:
                break
            name += chunk
        self.name = name.rstrip(b"\0").decode("utf-8", "replace") or self.name
        self.kind = {0: "keyboard", 3: "mouse", 5: "mouse"}.get(
            self._call(DEVICE_NAME, 2)[0], "other")

    def _call(self, feature, function, params=b""):
        if feature not in self.features:
            raise HidppError(UNSUPPORTED, feature)
        try:
            return self.channel.request(self.index, self.features[feature], function, params)
        except HidppError as error:
            raise HidppError(error.code, feature) from error

    def _first(self, *features):
        return next((f for f in features if f in self.features), None)

    def battery(self):
        feature = self._first(UNIFIED_BATTERY, BATTERY_STATUS)
        if feature == UNIFIED_BATTERY:
            data = self._call(feature, 1)
            percent = data[0] or next(
                (value for bit, value in ((8, 90), (4, 50), (2, 20), (1, 5)) if data[1] & bit), 0)
            return Battery(percent, data[2] in (1, 2, 3))
        if feature == BATTERY_STATUS:
            data = self._call(feature, 0)
            return Battery(data[0], data[2] in (1, 2, 3, 4))
        return None

    def controls(self):
        if REPROG_CONTROLS not in self.features:
            return []
        result = []
        for i in range(self._call(REPROG_CONTROLS, 0)[0]):
            d = self._call(REPROG_CONTROLS, 1, bytes((i,)))
            result.append(Control(_u16(d), _u16(d, 2), d[4] | d[8] << 8, d[6], d[7],
                                  d[5]))
        return result

    def set_control(self, cid, diverted, target=0):
        # Bit 1 says the divert bit is valid. Target 0 leaves the remapping as it
        # is; pass the cid itself to restore the default.
        flags = 0x02 | bool(diverted)
        self._call(REPROG_CONTROLS, 3,
                   cid.to_bytes(2, "big") + bytes((flags,)) + target.to_bytes(2, "big"))

    def _fn_feature(self):
        return self._first(K375S_FN_INVERSION, NEW_FN_INVERSION, FN_INVERSION)

    def fn_keys(self):
        feature = self._fn_feature()
        if feature is None:
            return None
        if feature == K375S_FN_INVERSION:
            value = self._call(feature, 0, b"\xff")[1]
        else:
            value = self._call(feature, 0)[0]
        return not value & 1

    def set_fn_keys(self, enabled):
        feature = self._fn_feature() or NEW_FN_INVERSION
        value = bytes((0 if enabled else 1,))
        if feature == K375S_FN_INVERSION:
            value = b"\xff" + value
        self._call(feature, 1, value)

    def dpi(self):
        if ADJUSTABLE_DPI not in self.features:
            return None
        data = self._call(ADJUSTABLE_DPI, 2, b"\0")
        return _u16(data, 1) or _u16(data, 3)

    def dpi_choices(self):
        if ADJUSTABLE_DPI not in self.features:
            return []
        stream = b""
        values = []
        for page in range(16):
            chunk = self._call(ADJUSTABLE_DPI, 1, bytes((0, 0, page)))[1:]
            # A device that ignores the page number repeats itself.
            if stream.endswith(chunk):
                break
            stream += chunk
            values = [_u16(stream, i) for i in range(0, len(stream) - 1, 2)]
            if 0 in values:
                break
        return _expand_dpi(values)

    def set_dpi(self, dpi):
        self._call(ADJUSTABLE_DPI, 3, b"\0" + dpi.to_bytes(2, "big"))

    def smartshift(self):
        feature = self._first(SMART_SHIFT_ENHANCED, SMART_SHIFT)
        if feature is None:
            return None
        enhanced = feature == SMART_SHIFT_ENHANCED
        data = self._call(feature, 1 if enhanced else 0)
        return SmartShift(data[0], data[1], data[2] if enhanced else None)

    def set_smartshift(self, mode=None, auto_disengage=None, torque=None):
        # Zero means "leave unchanged".
        params = bytes((mode or 0, auto_disengage or 0))
        if SMART_SHIFT_ENHANCED in self.features:
            self._call(SMART_SHIFT_ENHANCED, 2, params + bytes((torque or 0,)))
        else:
            self._call(SMART_SHIFT, 1, params)

    def wheel_inverted(self):
        if HIRES_WHEEL not in self.features:
            return None
        return bool(self._call(HIRES_WHEEL, 1)[0] & 0x04)

    def set_wheel_inverted(self, inverted):
        mode = self._call(HIRES_WHEEL, 1)[0]
        mode = mode | 0x04 if inverted else mode & ~0x04
        self._call(HIRES_WHEEL, 2, bytes((mode,)))


def _expand_dpi(values):
    result = []
    step = 0
    for value in values:
        if value == 0:
            break
        if value >> 13 == 0b111:
            step = value & 0x1FFF
        elif step and result:
            result.extend(range(result[-1] + step, value + 1, step))
            step = 0
        else:
            result.append(value)
    return result


def _read_features(channel, index):
    set_index = channel.request(index, 0, 0, FEATURE_SET.to_bytes(2, "big"))[0]
    if not set_index:
        return {0: 0}
    features = {0: 0}
    for i in range(1, channel.request(index, set_index, 0)[0] + 1):
        features[_u16(channel.request(index, set_index, 1, bytes((i,))))] = i
    return features


def _key(product, unit):
    return f"{LOGITECH:04x}:{product:04x}:{unit}"


def _open_direct(channel, node):
    features = _read_features(channel, DIRECT)
    unit = "0"
    if DEVICE_INFO in features:
        unit = channel.request(DIRECT, features[DEVICE_INFO], 0)[1:5].hex()
    return [Device(channel, DIRECT, _key(node.product, unit), node.name)]


def _enable_notifications(channel):
    # Without "wireless notifications" the receiver does not report a device waking.
    try:
        flags = channel.read_register(DIRECT, _REG_NOTIFICATIONS)[:3]
        if not flags[1] & 0x01:
            channel.write_register(DIRECT, _REG_NOTIFICATIONS,
                                   bytes((flags[0], flags[1] | 0x01, flags[2])))
    except HidppError as error:
        log.warning("cannot enable receiver notifications: %s", error)


def _open_bolt(channel, notifications):
    if notifications:
        _enable_notifications(channel)
    devices = []
    for slot in range(1, 7):
        try:
            info = channel.read_long_register(DIRECT, _REG_PAIRING, bytes((0x50 + slot,)))
        except HidppError:
            continue
        product = int.from_bytes(info[2:4], "little")
        if not product:
            continue
        kind = {1: "keyboard", 2: "mouse", 8: "mouse"}.get(info[1] & 0x0F, "other")
        name = ""
        try:
            data = channel.read_long_register(DIRECT, _REG_PAIRING, bytes((0x60 + slot, 1)))
            name = data[3:3 + data[2]].decode("utf-8", "replace")
        except HidppError:
            pass
        # The pairing record, unlike feature 0x0003, is readable while the device
        # sleeps, so the key stays the same in both states.
        try:
            devices.append(Device(channel, slot, _key(product, info[4:8].hex()), name, kind))
        except HidppError as error:
            log.warning("skipping receiver slot %d: %s", slot, error)
    return devices


def open_devices(nodes, notifications=False):
    devices = []
    for node in nodes:
        try:
            channel = Channel(HidrawTransport(node.path))
        except OSError as error:
            log.warning("cannot open %s: %s", node.path, error)
            continue
        found = []
        try:
            if node.product == BOLT_PRODUCT:
                found = _open_bolt(channel, notifications)
            else:
                found = _open_direct(channel, node)
        except (HidppError, DeviceUnreachable) as error:
            log.warning("no HID++ device at %s: %s", node.path, error)
        if not found:
            channel.close()
        devices.extend(found)
    return devices
