import contextlib
import unittest

from peripheral_driver.hidpp import Channel, DeviceUnreachable, HidppError


def long(index, feature, address, data=b""):
    return bytes((0x11, index, feature, address)) + data.ljust(16, b"\0")


def short(index, sub_id, address, data=b""):
    return bytes((0x10, index, sub_id, address)) + data.ljust(3, b"\0")


class Fake:
    """reply(frame) returns the reports the device sends after that write."""

    def __init__(self, reply=lambda frame: []):
        self.reply = reply
        self.written = []
        self.queue = []
        self.error = None

    def write(self, data):
        self.written.append(bytes(data))
        self.queue.extend(self.reply(bytes(data)))

    def read(self, timeout):
        if self.error:
            raise self.error
        return self.queue.pop(0) if self.queue else None

    def exclusive(self):
        return contextlib.nullcontext()

    def fileno(self):
        return 7

    def close(self):
        pass


def channel(reply=lambda frame: []):
    events = []
    result = Channel(Fake(reply))
    result.on_event = lambda *args: events.append(args)
    return result, events


class Request(unittest.TestCase):
    def test_frame_and_software_id(self):
        c, _ = channel(lambda f: [long(f[1], f[2], f[3], b"ok")])
        ids = []
        for _ in range(20):
            self.assertEqual(c.request(2, 5, 3, b"\x01")[:2], b"ok")
            ids.append(c.transport.written[-1][3] & 0x0F)
        self.assertEqual(c.transport.written[0][:5], bytes((0x11, 2, 5, 0x32, 1)))
        self.assertEqual(len(c.transport.written[0]), 20)
        self.assertNotIn(0, ids)
        self.assertNotIn(1, ids)

    def test_matching_and_interleaved_notifications(self):
        def reply(f):
            index, feature, address = f[1], f[2], f[3]
            return [
                long(3, feature, address, b"other index"),
                long(index, 9, address, b"other feature"),
                long(index, feature, address ^ 0x10, b"other function"),
                long(index, feature, (address & 0xF0) | 1, b"kernel"),
                long(index, 8, 0x00, b"event"),
                short(2, 0x41, 0x04, b"\x41"),
                b"\x11\x01",
                b"",
                b"\x02" + bytes(19),
                long(index, feature, address)[:8],
                long(index, feature, address, b"answer"),
            ]

        c, events = channel(reply)
        self.assertEqual(c.request(1, 5, 2)[:6], b"answer")
        self.assertEqual([e[:3] for e in events], [(1, 8, 0), (2, 0x41, 0)])
        self.assertEqual(events[0][3][:5], b"event")

    def test_callback_may_send_requests(self):
        def reply(f):
            answer = long(f[1], f[2], f[3], bytes((f[2],)))
            return [long(1, 8, 0), answer] if f[2] == 5 else [answer]

        c = Channel(Fake(reply))
        nested = []
        c.on_event = lambda *args: nested.append(c.request(1, 6, 0)[0])
        self.assertEqual(c.request(1, 5, 0)[0], 5)
        self.assertEqual(nested, [6])

    def test_error_20(self):
        c, _ = channel(lambda f: [long(f[1], 0xFF, f[2], bytes((f[3], 2)))])
        with self.assertRaises(HidppError) as caught:
            c.request(0xFF, 5, 1)
        self.assertEqual((caught.exception.code, caught.exception.feature), (2, 5))

    def test_error_10(self):
        c, _ = channel(lambda f: [short(f[1], 0x8F, f[2], bytes((f[3], 9)))])
        with self.assertRaises(DeviceUnreachable):
            c.request(1, 0, 0)
        c, _ = channel(lambda f: [short(f[1], 0x8F, f[2], bytes((f[3], 1)))])
        with self.assertRaises(HidppError):
            c.request(1, 0, 0)

    def test_timeout_and_sleeping_device(self):
        c, _ = channel()
        with self.assertRaises(DeviceUnreachable):
            c.request(1, 0, 0, timeout=0.01)

    def test_unrelated_traffic_does_not_extend_timeout(self):
        c, events = channel()
        c.transport.read = lambda timeout: long(1, 8, 0)
        with self.assertRaises(DeviceUnreachable):
            c.request(1, 0, 0, timeout=0.02)
        self.assertTrue(events)

    def test_unplugged(self):
        c, _ = channel()
        c.transport.error = OSError(19, "gone")
        with self.assertRaises(DeviceUnreachable):
            c.request(1, 0, 0)
        with self.assertRaises(DeviceUnreachable):
            c.dispatch()

    def test_dispatch(self):
        c, events = channel()
        c.transport.queue = [b"\x11", long(1, 4, 0x10, b"z"), long(1, 4, 0x2A)]
        c.dispatch()
        self.assertEqual([e[:3] for e in events], [(1, 4, 1)])
        self.assertEqual(c.fileno(), 7)


class Registers(unittest.TestCase):
    def test_short_read_and_write(self):
        c, _ = channel(lambda f: [short(f[1], f[2], f[3], b"\x01\x02\x03")])
        self.assertEqual(c.read_register(0xFF, 0x02), b"\x01\x02\x03")
        c.write_register(0xFF, 0x02, b"\x02")
        self.assertEqual(c.transport.written, [short(0xFF, 0x81, 0x02), short(0xFF, 0x80, 0x02, b"\x02")])

    def test_long_read_checks_sub_page(self):
        c, _ = channel(lambda f: [long(f[1], 0x83, f[3], b"\x51stale"),
                                  long(f[1], 0x83, f[3], b"\x52right")])
        self.assertEqual(c.read_long_register(0xFF, 0xB5, b"\x52")[:6], b"\x52right")

    def test_register_error(self):
        c, _ = channel(lambda f: [short(f[1], 0x8F, f[2], bytes((f[3], 8)))])
        with self.assertRaises(HidppError) as caught:
            c.read_long_register(0xFF, 0xB5, b"\x51")
        self.assertEqual(caught.exception.code, 8)


if __name__ == "__main__":
    unittest.main()
