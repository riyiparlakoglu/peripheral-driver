import fcntl
import os
import select
from contextlib import contextmanager
from dataclasses import dataclass

LOGITECH = 0x046D
BOLT_PRODUCT = 0xC548
BLUETOOTH = 5
HIDPP_REPORTS = (0x10, 0x11)


@dataclass(frozen=True)
class HidNode:
    path: str
    bus: int
    vendor: int
    product: int
    name: str
    uniq: str


def _has_hidpp(descriptor):
    page = 0
    i = 0
    while i < len(descriptor):
        prefix = descriptor[i]
        if prefix == 0xFE:  # long item
            i += 3 + (descriptor[i + 1] if i + 1 < len(descriptor) else 0)
            continue
        size = (0, 1, 2, 4)[prefix & 3]
        value = int.from_bytes(descriptor[i + 1:i + 1 + size], "little")
        tag = prefix & 0xFC
        if tag == 0x04:
            page = value
        elif tag == 0x84 and value in HIDPP_REPORTS and page >= 0xFF00:
            return True
        i += 1 + size
    return False


def _read_node(sysfs, entry):
    device = os.path.join(sysfs, "class", "hidraw", entry, "device")
    try:
        with open(os.path.join(device, "uevent"), encoding="utf-8", errors="replace") as f:
            props = dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
        bus, vendor, product = (int(x, 16) for x in props["HID_ID"].split(":"))
        # The udev rule grants access to these two kinds only.
        if vendor != LOGITECH or (bus != BLUETOOTH and product != BOLT_PRODUCT):
            return None
        with open(os.path.join(device, "report_descriptor"), "rb") as f:
            if not _has_hidpp(f.read()):
                return None
    except (OSError, KeyError, ValueError):
        return None
    return HidNode(f"/dev/{entry}", bus, vendor, product,
                   props.get("HID_NAME", ""), props.get("HID_UNIQ", ""))


def find_nodes(sysfs="/sys"):
    try:
        entries = os.listdir(os.path.join(sysfs, "class", "hidraw"))
    except OSError:
        return []
    entries.sort(key=lambda e: (len(e), e))
    return [node for node in (_read_node(sysfs, e) for e in entries) if node]


class HidrawTransport:
    def __init__(self, path):
        self._fd = os.open(path, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)

    def write(self, data):
        os.write(self._fd, data)

    def read(self, timeout):
        ready, _, _ = select.select([self._fd], [], [], max(0.0, timeout))
        if not ready:
            return None
        try:
            data = os.read(self._fd, 64)
        except BlockingIOError:
            return None
        if not data:
            raise OSError("hidraw node closed")
        return data

    @contextmanager
    def exclusive(self):
        """Keeps the service and the window from mixing up their replies."""
        fcntl.flock(self._fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if self._fd >= 0:
                fcntl.flock(self._fd, fcntl.LOCK_UN)

    def fileno(self):
        return self._fd

    def close(self):
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1
