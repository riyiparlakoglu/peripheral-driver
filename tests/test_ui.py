import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path[:0] = [os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                os.path.dirname(os.path.abspath(__file__))]

from fakes import (FakeBluez, FakeService, bt, fake_devices, start_broadway,  # noqa: E402
                   MOUSE)

from peripheral_driver import config, keys  # noqa: E402
from peripheral_driver.ui.model import HidInfo, find_again, merge, pairable  # noqa: E402

server = None


def setUpModule():
    global server
    number = 40 + os.getpid() % 50
    server = start_broadway(number, 8100 + number)
    from gi.repository import Adw
    Adw.init()


def tearDownModule():
    server.terminate()
    server.wait(5)


def wait(condition, seconds=5):
    from gi.repository import GLib
    context = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("condition not reached")
        context.iteration(False)
        time.sleep(0.005)


class ModelTest(unittest.TestCase):
    def test_bluetooth_and_hid_records_of_one_device_are_one_entry(self):
        bluez = FakeBluez()
        devices = fake_devices()
        hid, denied = devices.scan()
        entries = merge(bluez.devices(), hid)
        self.assertFalse(denied)
        self.assertEqual([e.name for e in entries if e.connected], ["MX Keys", "MX Master 3"])
        self.assertEqual(sum(e.name == "MX Master 3" for e in entries), 2)  # one is stale
        self.assertEqual(sum(e.device is not None and e.name == "MX Master 3"
                             for e in entries), 1)

    def test_only_logitech_and_added_devices_are_listed(self):
        other = bt(5, "Other Mouse", 1, "input-mouse", modalias="usb:v1234p0001d0001")
        found = bt(6, "K380", 0xB342, "input-keyboard", paired=False, rssi=-40)
        self.assertEqual(merge([other, found], []), [])
        self.assertEqual(len(merge([other], [], {other.address})), 1)
        self.assertTrue(pairable(found))

    def test_find_again(self):
        old = bt(1, "K380", 0xB342, "input-keyboard")
        same = bt(1, "K380", 0xB342, "input-keyboard", paired=False, rssi=-40)
        moved = bt(2, "K380", 0xB342, "input-keyboard", paired=False, rssi=-40)
        second = bt(3, "K380", 0xB342, "input-keyboard", paired=False, rssi=-40)
        self.assertIs(find_again(old, [moved, same]), same)
        self.assertIs(find_again(old, [moved]), moved)
        self.assertIsNone(find_again(old, [moved, second]))

    def test_unreadable_node_is_reported_and_not_opened(self):
        hid, denied = fake_devices(lambda path: path != MOUSE.path).scan()
        self.assertTrue(denied)
        self.assertEqual([h.device.name for h in hid], ["MX Keys"])


    def test_dead_node_is_opened_again(self):
        from peripheral_driver.hidpp import DeviceUnreachable, NodeGone
        devices = fake_devices()
        [device] = [h.device for h in devices.scan()[0] if h.node == MOUSE]
        device.battery = mock.Mock(side_effect=DeviceUnreachable)
        devices.scan()
        self.assertFalse(device.online)
        device.online = True
        device.battery = mock.Mock(side_effect=NodeGone)
        devices.scan()
        self.assertNotIn(MOUSE, devices._open)


class WindowTest(unittest.TestCase):
    def setUp(self):
        from peripheral_driver.ui.window import Window
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        self.path = os.path.join(directory, "config.json")
        self.bluez = FakeBluez()
        self.window = Window(self.bluez, fake_devices(), FakeService(), self.path)
        self.addCleanup(self.window.destroy)
        self.addCleanup(self.window.close)
        wait(lambda: self.window.hid and not self.window.service_active)

    def open(self, name, connected=True):
        entry = next(e for e in self.window.entries
                     if e.name == name and e.connected == connected)
        self.window.open_device(entry.id)
        return self.window.navigation.get_visible_page()

    def test_settings_are_written_to_the_config_only(self):
        page = self.open("MX Master 3")
        wait(lambda: page.button_rows)
        self.assertNotIn(0xD7, page.button_rows)  # virtual, there is nothing to press
        self.assertFalse(os.path.exists(self.path))
        self.window.save_setting("046d:b023:01", "dpi", 1600)
        self.window.save_button("046d:b023:01", 0x53, {"type": "key", "keys": "ctrl+c"})
        saved = config.load(self.path)["devices"]["046d:b023:01"]
        self.assertEqual(saved, {"dpi": 1600, "buttons": {0x53: {"type": "key",
                                                                 "keys": "ctrl+c"}}})

    def test_button_that_cannot_be_diverted_is_dimmed(self):
        page = self.open("MX Keys")
        wait(lambda: page.button_rows)
        self.assertFalse(page.button_rows[0xD1].get_sensitive())
        self.assertTrue(page.button_rows[0xE5].get_sensitive())

    def test_key_names_come_from_the_keyboard(self):
        page = self.open("MX Keys")
        wait(lambda: page.button_rows)
        self.assertEqual([page.button_rows[c].get_title() for c in (0xBB, 0xE5, 0xBE)],
                         ["F4 key", "F9 · Play or pause key", "Key 190"])

    def test_one_click_assigns_an_action_and_starts_the_service(self):
        from peripheral_driver.ui.action_dialog import ActionDialog
        page = self.open("MX Master 3")
        wait(lambda: page.button_rows)
        self.assertFalse(self.window._service_missing())  # nothing to apply yet
        item = page.button_rows[0x53]
        with mock.patch("peripheral_driver.ui.device_page.ActionDialog", wraps=ActionDialog) as opened:
            item.activate()
        title, _action, save = opened.call_args.args
        dialog = ActionDialog(title, {"type": "default"}, save)
        for action, text in (({"type": "key", "keys": "ctrl+c"}, "Copy"),
                             ({"type": "key", "keys": "ctrl+shift+k"}, "Ctrl+Shift+K")):
            dialog.choose(action)
            saved = config.load(self.path)["devices"]["046d:b023:01"]["buttons"][0x53]
            self.assertEqual((saved, item.get_subtitle()), (action, text))
        wait(lambda: self.window.service_active)

    def test_failed_connection_offers_repair(self):
        page = self.open("Keyboard K380", connected=False)
        page.fix("connect")
        wait(lambda: page.connect_failed)
        self.assertIn("repair", [fix for _ident, fix in page._findings()])

    def test_repair_removes_then_pairs_the_same_device(self):
        record = self.bluez.items[0]
        record.rssi = -40
        self.bluez.nearby = bt(1, record.name, 0xB342, "input-keyboard", paired=False,
                               bonded=False, rssi=-40)
        self.window.add_device(repair=record)
        dialog = self.window.pair_dialog
        wait(lambda: dialog.code.get_text() == "042137")
        calls = [c if isinstance(c, str) else c[0] for c in self.bluez.calls]
        self.assertEqual(calls, ["start_scan", "stop_scan", "remove", "start_scan",
                                 "stop_scan", "pair"])
        dialog.shutdown()
        self.assertEqual(self.bluez.calls[-1], "cancel_pair")

    def test_repair_keeps_the_record_until_the_device_is_found(self):
        record = self.bluez.items[0]
        self.window.add_device(repair=record)
        wait(lambda: self.bluez.scanning)
        self.window.refresh()
        self.window.pair_dialog.finish("not-found")
        self.assertIn(record, self.bluez.items)

    def test_repair_with_a_new_address_removes_the_old_record_last(self):
        record = self.bluez.items[0]
        self.bluez.nearby = bt(8, record.name, 0xB342, "input-keyboard", paired=False,
                               bonded=False, rssi=-40)
        self.window.add_device(repair=record)
        dialog = self.window.pair_dialog
        wait(lambda: dialog.state == "pairing")
        self.assertIn(record, self.bluez.items)
        dialog._paired(None)
        self.assertNotIn(record, self.bluez.items)

    def test_sleeping_device_is_not_offered_repair(self):
        page = self.open("Keyboard K380", connected=False)
        page._connected("out-of-range")
        self.assertFalse(page.connect_failed)

    def test_known_device_in_pairing_mode_is_offered_again(self):
        record = self.bluez.items[0]
        record.rssi = -40
        self.window.add_device()
        dialog = self.window.pair_dialog
        wait(lambda: any(r.get_title() == record.name for r in dialog.found.rows))
        self.assertNotIn(("remove", record.path), self.bluez.calls)
        self.bluez.nearby = bt(1, record.name, 0xB342, "input-keyboard", paired=False,
                               bonded=False, rssi=-40)
        dialog.pair_again(record)
        wait(lambda: dialog.code.get_text() == "042137")
        self.assertIn(("remove", record.path), self.bluez.calls)
        dialog.shutdown()

    def test_closing_the_pairing_window_stops_the_scan(self):
        self.window.add_device()
        dialog = self.window.pair_dialog
        wait(lambda: dialog.found.rows)
        dialog.shutdown()
        self.assertFalse(self.bluez.scanning)
        self.assertIsNone(self.window.pair_dialog)

    def test_service_banner_start(self):
        self.window.start_service()
        wait(lambda: self.window.service_active)


class ActionsTest(unittest.TestCase):
    def test_presets_are_valid(self):
        from peripheral_driver.ui.actions import LABELS, PRESETS
        self.assertEqual(len(LABELS), sum(len(items) for _title, items in PRESETS))
        for shortcut in LABELS:
            self.assertEqual(keys.format_keys(keys.parse(shortcut)), shortcut)


class CaptureTest(unittest.TestCase):
    def test_capture(self):
        from peripheral_driver.ui.action_dialog import Capture
        capture = Capture()
        self.assertIsNone(capture.press(keys.CODES["ctrl"]))
        self.assertIsNone(capture.press(keys.CODES["shift"]))
        self.assertEqual(capture.press(keys.CODES["t"]), "ctrl+shift+t")
        capture.press(keys.CODES["super"])
        self.assertEqual(capture.release(keys.CODES["super"]), "super")
        self.assertEqual(capture.press(9999), "")


if __name__ == "__main__":
    unittest.main()
