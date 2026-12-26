import fcntl
import os
import struct

from . import keys

EV_SYN, EV_KEY = 0, 1
BUS_VIRTUAL = 0x06

UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
UI_DEV_SETUP = 0x405C5503
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565

_EVENT = struct.Struct("llHHi")
_SETUP = struct.Struct("HHHH80sI")


class UInput:
    def __init__(self, path="/dev/uinput"):
        self._held = {}
        self._fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            fcntl.ioctl(self._fd, UI_SET_EVBIT, EV_KEY)
            for code in sorted(keys.CODES.values()):
                fcntl.ioctl(self._fd, UI_SET_KEYBIT, code)
            fcntl.ioctl(self._fd, UI_DEV_SETUP, _SETUP.pack(
                BUS_VIRTUAL, 0, 0, 1, b"peripheral-driver virtual keyboard", 0))
            fcntl.ioctl(self._fd, UI_DEV_CREATE)
        except OSError:
            os.close(self._fd)
            raise

    def _emit(self, kind, code, value):
        os.write(self._fd, _EVENT.pack(0, 0, kind, code, value))

    # Counted so that two buttons sharing a modifier do not release it for each other.
    def press(self, codes):
        for code in codes:
            if not self._held.get(code):
                self._emit(EV_KEY, code, 1)
            self._held[code] = self._held.get(code, 0) + 1
        self._emit(EV_SYN, 0, 0)

    def release(self, codes):
        for code in reversed(codes):
            count = self._held.get(code, 0)
            if count > 1:
                self._held[code] = count - 1
            elif count:
                del self._held[code]
                self._emit(EV_KEY, code, 0)
        self._emit(EV_SYN, 0, 0)

    def close(self):
        if self._fd < 0:
            return
        try:
            for code in list(self._held):
                self._held[code] = 1
                self.release([code])
            fcntl.ioctl(self._fd, UI_DEV_DESTROY)
        finally:
            os.close(self._fd)
            self._fd = -1
