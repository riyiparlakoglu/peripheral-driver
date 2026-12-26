import fcntl
import os
import tempfile
import unittest

from peripheral_driver.hidraw import HidrawTransport, HidNode, find_nodes

VENDOR = bytes.fromhex("0600ff0901a101851095067508150026ff00090181000901 9100c0"
                       "0600ff0902a101851195137508150026ff000902810009029100c0")
KEYBOARD = bytes.fromhex("05010906a101850175019508050719e029e78102c0")
LONG_ONLY = bytes.fromhex("0643ff0a0202a101851175089513150026ff000902810009029100c0")
# Report id 0x11 outside a vendor page is not HID++.
PLAIN_0X11 = bytes.fromhex("05010906a1018511c0")


class FindNodes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sysfs = tmp.name

    def add(self, entry, hid_id, descriptor, name="Dev", uniq=""):
        device = os.path.join(self.sysfs, "class", "hidraw", entry, "device")
        os.makedirs(device)
        with open(os.path.join(device, "uevent"), "w") as f:
            f.write(f"DRIVER=hid-generic\nHID_ID={hid_id}\nHID_NAME={name}\nHID_UNIQ={uniq}\n")
        with open(os.path.join(device, "report_descriptor"), "wb") as f:
            f.write(descriptor)

    def test_selects_by_descriptor(self):
        receiver = "0003:0000046D:0000C548"
        self.add("hidraw1", receiver, KEYBOARD)
        self.add("hidraw10", receiver, VENDOR, "Logitech USB Receiver")
        self.add("hidraw2", "0005:0000046D:0000B342", LONG_ONLY, "K380", "aa:bb")
        self.add("hidraw3", "0003:00000DB0:00001606", VENDOR)
        self.add("hidraw4", receiver, PLAIN_0X11)
        self.add("hidraw5", "garbage", VENDOR)
        self.add("hidraw6", "0003:0000046D:0000C52B", VENDOR, "Unifying")
        self.assertEqual(find_nodes(self.sysfs), [
            HidNode("/dev/hidraw2", 5, 0x46D, 0xB342, "K380", "aa:bb"),
            HidNode("/dev/hidraw10", 3, 0x46D, 0xC548, "Logitech USB Receiver", ""),
        ])

    def test_missing_sysfs(self):
        self.assertEqual(find_nodes(os.path.join(self.sysfs, "none")), [])


class Transport(unittest.TestCase):
    def test_read_timeout_and_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "fifo")
            os.mkfifo(path)
            transport = HidrawTransport(path)
            self.assertIsNone(transport.read(0))
            transport.write(b"\x10\x01")
            self.assertEqual(transport.read(0.1), b"\x10\x01")
            other = HidrawTransport(path)
            with transport.exclusive():
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with other.exclusive():
                pass
            other.close()
            transport.close()
            transport.close()


if __name__ == "__main__":
    unittest.main()
