import time
from collections import deque

SHORT, LONG, VERY_LONG = 0x10, 0x11, 0x12
_MIN_LENGTH = {SHORT: 7, LONG: 20, VERY_LONG: 20}

ERROR_10, ERROR_20 = 0x8F, 0xFF
# HID++ 1.0 codes a receiver returns for a device it cannot reach: connect failed,
# unknown device, resource error. Not verified on hardware.
_UNREACHABLE_10 = (0x04, 0x08, 0x09)


class HidppError(Exception):
    def __init__(self, code, feature):
        super().__init__(f"HID++ error {code} (feature 0x{feature:02x})")
        self.code = code
        self.feature = feature


class DeviceUnreachable(Exception):
    pass


class NodeGone(DeviceUnreachable):
    """The hidraw node itself failed, as opposed to a sleeping device."""


class Channel:
    def __init__(self, transport, on_event=None):
        self.transport = transport
        self.on_event = on_event
        self._events = deque()
        self._software_id = 1
        self._busy = False

    def fileno(self):
        return self.transport.fileno()

    def close(self):
        self.transport.close()

    def request(self, index, feature_index, function, params=b"", timeout=1.0):
        if len(params) > 16:
            raise ValueError("HID++ parameters exceed 16 bytes")
        # 0 marks events and the kernel uses 1; rotating the rest keeps a late
        # reply from being taken as the answer to the next identical request.
        self._software_id = self._software_id + 1 if self._software_id < 15 else 2
        address = (function << 4) | self._software_id
        frame = bytes((LONG, index, feature_index, address)) + params.ljust(16, b"\0")
        return self._exchange(frame, timeout)

    def read_register(self, index, register, params=b"", timeout=1.0):
        return self._register(index, 0x81, register, params, timeout)

    def write_register(self, index, register, params=b"", timeout=1.0):
        return self._register(index, 0x80, register, params, timeout)

    def read_long_register(self, index, register, params=b"", timeout=1.0):
        # Pairing registers echo the sub-page, which tells slots apart.
        return self._register(index, 0x83, register, params, timeout, params[:1])

    def dispatch(self):
        try:
            self._drain()
        finally:
            self._deliver()

    def _register(self, index, sub_id, register, params, timeout, echo=b""):
        if len(params) > 3:
            raise ValueError("register parameters exceed 3 bytes")
        frame = bytes((SHORT, index, sub_id, register)) + params.ljust(3, b"\0")
        return self._exchange(frame, timeout, echo)

    def _exchange(self, frame, timeout, echo=b""):
        try:
            with self.transport.exclusive():
                self._drain()
                return self._transact(frame, timeout, echo)
        finally:
            # Callbacks may send requests, so they run after the lock is released.
            self._deliver()

    def _drain(self):
        # Every open file of a node sees all replies, including those to other processes.
        # Bounded so a chatty device cannot stall the caller's main loop.
        for _ in range(64):
            frame = self._read(0)
            if frame is None:
                break
            self._collect(frame)

    def _transact(self, frame, timeout, echo=b""):
        index, sub_id, address = frame[1], frame[2], frame[3]
        register_access = frame[0] == SHORT
        deadline = time.monotonic() + timeout
        outer, self._busy = self._busy, True
        try:
            try:
                self.transport.write(frame)
            except OSError as error:
                raise NodeGone(str(error)) from error
            while True:
                reply = self._read(max(0.0, deadline - time.monotonic()))
                if reply is None:
                    break
                if not reply or len(reply) < _MIN_LENGTH.get(reply[0], 99):
                    continue
                if reply[1] == index:
                    if reply[2] in (ERROR_10, ERROR_20) and reply[3:5] == bytes((sub_id, address)):
                        code = reply[5]
                        if (reply[2] == ERROR_10 and not register_access
                                and index != 0xFF and code in _UNREACHABLE_10):
                            raise DeviceUnreachable(f"device {index} unreachable (code {code})")
                        raise HidppError(code, address if register_access else sub_id)
                    if reply[2] == sub_id and reply[3] == address and reply[4:].startswith(echo):
                        return bytes(reply[4:])
                self._collect(reply)
                if time.monotonic() >= deadline:
                    break
            raise DeviceUnreachable(f"device {index} did not answer")
        finally:
            self._busy = outer

    def _read(self, timeout):
        try:
            return self.transport.read(timeout)
        except OSError as error:
            raise NodeGone(str(error)) from error

    def _collect(self, frame):
        if not frame or len(frame) < _MIN_LENGTH.get(frame[0], 99):
            return
        # HID++ 2.0 events carry software id 0; 1.0 notifications use sub ids 0x40-0x7F.
        if frame[2] < 0x80 and (frame[3] & 0x0F == 0 or 0x40 <= frame[2]):
            self._events.append((frame[1], frame[2], frame[3] >> 4, bytes(frame[4:])))

    def _deliver(self):
        # Held back during a request: a callback that sends its own request would
        # otherwise consume the reply the outer one is waiting for.
        while not self._busy and self._events:
            event = self._events.popleft()
            if self.on_event:
                self.on_event(*event)
