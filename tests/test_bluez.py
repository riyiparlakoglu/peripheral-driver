import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gi.repository import Gio, GLib

from peripheral_driver import bluez
from peripheral_driver.bluez import AdapterState, Bluez, BtDevice, diagnose, stale_duplicates

HCI = "/org/bluez/hci0"
DEV = HCI + "/dev_AA_BB_CC_DD_EE_01"

XML = """<node>
<interface name="org.freedesktop.DBus.ObjectManager">
 <method name="GetManagedObjects"><arg type="a{oa{sa{sv}}}" direction="out"/></method>
</interface>
<interface name="org.bluez.AgentManager1">
 <method name="RegisterAgent"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
 <method name="UnregisterAgent"><arg type="o" direction="in"/></method>
</interface>
<interface name="org.bluez.Adapter1">
 <method name="StartDiscovery"/><method name="StopDiscovery"/>
 <method name="RemoveDevice"><arg type="o" direction="in"/></method>
 <property name="Powered" type="b" access="readwrite"/>
</interface>
<interface name="org.bluez.Device1">
 <method name="Pair"/><method name="CancelPairing"/><method name="Connect"/>
 <property name="Trusted" type="b" access="readwrite"/>
 <property name="Blocked" type="b" access="readwrite"/>
</interface>
</node>"""
INFO = {i.name: i for i in Gio.DBusNodeInfo.new_for_xml(XML).interfaces}


def connect_bus(address):
    bus = Gio.DBusConnection.new_for_address_sync(
        address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
        | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
    bus.set_exit_on_close(False)
    return bus


class FakeBluez:
    def __init__(self, address):
        self.calls = []
        self.errors = {}
        self.agent = None
        self.held = []
        # Agent calls made during Pair: (method, signature, args)
        self.script = []
        self.replies = []
        self.context = GLib.MainContext()
        self.loop = GLib.MainLoop(self.context)
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(address, ready), daemon=True)
        self.thread.start()
        assert ready.wait(5)

    def _run(self, address, ready):
        self.context.push_thread_default()
        self.bus = connect_bus(address)
        self.objects = {}
        for path, name in (("/", "org.freedesktop.DBus.ObjectManager"),
                           ("/org/bluez", "org.bluez.AgentManager1"),
                           (HCI, "org.bluez.Adapter1"), (DEV, "org.bluez.Device1")):
            self.objects[path] = self.bus.register_object(path, INFO[name], self._method)
        self._name("RequestName", "(su)", ("org.bluez", 0))
        ready.set()
        self.loop.run()

    def _name(self, method, signature, args):
        self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus",
                           "org.freedesktop.DBus", method, GLib.Variant(signature, args), None,
                           Gio.DBusCallFlags.NONE, 2000, None)

    def run(self, function):
        done = threading.Event()

        def call():
            function()
            done.set()
            return False

        source = GLib.idle_source_new()
        source.set_callback(lambda *_: call())
        source.attach(self.context)
        assert done.wait(5)

    def stop(self):
        self.run(lambda: self.bus.close_sync(None))
        self.loop.quit()
        self.thread.join(5)

    def vanish_device(self):
        def vanish():
            self.bus.emit_signal(None, "/", "org.freedesktop.DBus.ObjectManager",
                                 "InterfacesRemoved",
                                 GLib.Variant("(oas)", (DEV, ["org.bluez.Device1"])))

        self.run(vanish)

    def restart(self):
        self.run(lambda: self._name("ReleaseName", "(s)", ("org.bluez",)))

    def names(self):
        return [c[0] for c in self.calls]

    def call_agent(self, method, signature, args, done):
        def finished(bus, result):
            try:
                bus.call_finish(result)
                self.replies.append((method, None))
            except GLib.Error as error:
                self.replies.append((method, Gio.DBusError.get_remote_error(error)))
            done()

        sender, path = self.agent
        self.bus.call(sender, path, "org.bluez.Agent1", method,
                      GLib.Variant(signature, args) if signature else None, None,
                      Gio.DBusCallFlags.NONE, 5000, None, finished)

    def _method(self, _bus, sender, path, interface, method, parameters, invocation):
        args = parameters.unpack()
        if method == "GetManagedObjects":
            invocation.return_value(self._managed())
            return
        self.calls.append((method, path, args))
        if method in self.errors:
            error = self.errors[method]
            if error == "hold":
                self.held.append(invocation)
            else:
                invocation.return_dbus_error(error, "fake")
            return
        if method == "RegisterAgent":
            self.agent = (sender, args[0])
        if method == "Pair":
            self._pair_step(list(self.script), invocation)
            return
        invocation.return_value(None)

    def _pair_step(self, steps, invocation):
        if not steps:
            invocation.return_value(None)
            return
        method, signature, args = steps.pop(0)

        def next_step():
            if self.replies[-1][1]:
                invocation.return_dbus_error("org.bluez.Error.AuthenticationRejected", "fake")
            else:
                self._pair_step(steps, invocation)

        self.call_agent(method, signature, args, next_step)

    def _managed(self):
        def variants(**values):
            return {k: GLib.Variant(s, v) for k, (s, v) in values.items()}

        return GLib.Variant("(a{oa{sa{sv}}})", ({
            HCI: {"org.bluez.Adapter1": variants(
                Address=("s", "00:11:22:33:44:55"), Powered=("b", True),
                Discovering=("b", False))},
            DEV: {"org.bluez.Device1": variants(
                Address=("s", "AA:BB:CC:DD:EE:01"), AddressType=("s", "public"),
                Name=("s", "Keyboard K380"), Modalias=("s", "usb:v046DpB342d4201"),
                Paired=("b", True), RSSI=("n", -40))},
        },))


class ServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dbus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
        cls.dbus.up()

    @classmethod
    def tearDownClass(cls):
        cls.dbus.down()

    def setUp(self):
        address = self.dbus.get_bus_address()
        self.fake = FakeBluez(address)
        self.client = Bluez(connect_bus(address))
        self.done = []
        self.codes = []

    def tearDown(self):
        self.fake.stop()
        self.client.bus.close_sync(None)
        self.spin(lambda: False, 0.05)

    def spin(self, until, timeout=3):
        end = time.monotonic() + timeout
        context = GLib.MainContext.default()
        while not until() and time.monotonic() < end:
            if not context.iteration(False):
                time.sleep(0.002)
        return until()

    def pair(self, on_code=None):
        self.client.pair(DEV, on_code or (lambda *a: self.codes.append(a)), self.done.append)

    def finish(self):
        self.assertTrue(self.spin(lambda: self.done))
        self.assertTrue(self.spin(lambda: "UnregisterAgent" in self.fake.names()))
        return self.done

    def test_read(self):
        [device] = self.client.devices()
        self.assertEqual((device.path, device.name, device.paired, device.bonded, device.rssi),
                         (DEV, "Keyboard K380", True, False, -40))
        self.assertEqual(self.client.adapter_state(),
                         AdapterState(HCI, "00:11:22:33:44:55", True, False))

    def test_pair_order_and_codes(self):
        self.fake.script = [("DisplayPasskey", "(ouq)", (DEV, 42, 1)),
                            ("DisplayPinCode", "(os)", (DEV, "0000"))]
        self.pair()
        self.assertEqual(self.finish(), [None])
        self.assertEqual(self.codes, [("000042", 1, None), ("0000", None, None)])
        self.assertEqual(self.fake.names(), ["RegisterAgent", "Pair", "Set", "Connect",
                                             "UnregisterAgent"])
        self.assertEqual(self.fake.calls[0][2][1], "KeyboardDisplay")

    def test_confirmation(self):
        for accept, result in ((True, None), (False, "rejected")):
            with self.subTest(accept=accept):
                self.done.clear()
                self.fake.calls.clear()
                self.fake.script = [("RequestConfirmation", "(ou)", (DEV, 7))]
                self.pair(lambda code, entered, reply: reply(accept))
                self.assertEqual(self.finish(), [result])

    def test_service_authorization(self):
        self.fake.script = [
            ("RequestAuthorization", "(o)", (DEV,)),
            ("AuthorizeService", "(os)", (DEV, "00001124-0000-1000-8000-00805f9b34fb"))]
        self.pair()
        self.assertEqual(self.finish(), [None])

    def test_switches(self):
        self.client.power_on(self.done.append)
        self.client.unblock(DEV, self.done.append)
        self.assertTrue(self.spin(lambda: len(self.done) == 2))
        self.assertEqual(self.done, [None, None])
        self.assertEqual([c[1:] for c in self.fake.calls],
                         [(HCI, ("org.bluez.Adapter1", "Powered", True)),
                          (DEV, ("org.bluez.Device1", "Blocked", False))])

    def test_other_device_rejected(self):
        self.fake.script = [("RequestConfirmation", "(ou)", (HCI + "/dev_other", 7))]
        self.pair()
        self.assertEqual(self.finish(), ["rejected"])
        self.assertEqual(self.codes, [])
        self.assertEqual(self.fake.replies, [("RequestConfirmation", "org.bluez.Error.Rejected")])

    def test_other_sender_rejected_and_busy(self):
        self.fake.errors["Pair"] = "hold"
        self.pair()
        self.assertTrue(self.spin(lambda: "Pair" in self.fake.names()))
        other = connect_bus(self.dbus.get_bus_address())
        results = []

        def finished(bus, res):
            try:
                bus.call_finish(res)
                results.append(None)
            except GLib.Error as error:
                results.append(Gio.DBusError.get_remote_error(error))

        other.call(self.client.bus.get_unique_name(), bluez.AGENT_PATH, "org.bluez.Agent1",
                   "DisplayPinCode", GLib.Variant("(os)", (DEV, "1")), None,
                   Gio.DBusCallFlags.NONE, 2000, None, finished)
        self.assertTrue(self.spin(lambda: results))
        self.assertEqual(results, ["org.bluez.Error.Rejected"])
        self.assertEqual(self.codes, [])
        busy = []
        self.client.pair(DEV, None, busy.append)
        self.assertTrue(self.spin(lambda: busy))
        self.assertEqual(busy, ["busy"])
        self.client.cancel_pair()
        other.close_sync(None)

    def interrupted(self, action):
        self.fake.errors["Pair"] = "hold"
        self.pair()
        self.assertTrue(self.spin(lambda: "Pair" in self.fake.names()))
        action()
        return self.finish()

    def test_cancel(self):
        self.assertEqual(self.interrupted(self.client.cancel_pair), ["cancelled"])
        self.assertIn("CancelPairing", self.fake.names())
        self.fake.run(lambda: self.fake.held[0].return_value(None))
        self.spin(lambda: False, 0.1)
        self.assertEqual(self.done, ["cancelled"])
        self.assertNotIn("Connect", self.fake.names())

    def test_timeout(self):
        old = bluez.PAIR_TIMEOUT
        bluez.PAIR_TIMEOUT = 1
        try:
            self.assertEqual(self.interrupted(lambda: None), ["timeout"])
        finally:
            bluez.PAIR_TIMEOUT = old
        self.assertIn("CancelPairing", self.fake.names())

    def test_device_lost(self):
        self.assertEqual(self.interrupted(self.fake.vanish_device), ["device-lost"])

    def test_bluez_restart(self):
        self.fake.errors["Pair"] = "hold"
        self.pair()
        self.assertTrue(self.spin(lambda: "Pair" in self.fake.names()))
        changes = []
        self.client.on_changed = lambda: changes.append(1)
        self.fake.restart()
        self.assertTrue(self.spin(lambda: self.done and changes))
        self.assertEqual(self.done, ["bluez-unavailable"])
        self.assertEqual(self.client.devices(), [])
        self.pair()
        self.assertTrue(self.spin(lambda: len(self.done) == 2))
        self.assertEqual(self.done[1], "bluez-unavailable")

    def test_errors(self):
        cases = (("RegisterAgent", "org.bluez.Error.AlreadyExists", "failed"),
                 ("Pair", "org.bluez.Error.AuthenticationFailed", "auth-failed"),
                 ("Pair", "org.bluez.Error.AlreadyExists", None),
                 ("Connect", "org.bluez.Error.Failed", "connect-failed"),
                 ("Connect", "org.bluez.Error.AlreadyConnected", None))
        self.assertEqual(bluez.error_id(GLib.Error("br-connection-page-timeout")), "out-of-range")
        for method, error, result in cases:
            with self.subTest(method=method, error=error):
                self.done.clear()
                self.fake.calls.clear()
                self.fake.errors = {method: error}
                self.pair()
                self.assertEqual(self.finish(), [result])

    def test_simple_calls(self):
        self.client.start_scan(self.done.append)
        self.client.stop_scan(self.done.append)
        self.client.connect(DEV, self.done.append)
        self.client.trust(DEV, self.done.append)
        self.client.remove(DEV, self.done.append)
        self.assertTrue(self.spin(lambda: len(self.done) == 5))
        self.assertEqual(self.done, [None] * 5)
        self.assertEqual(self.fake.calls[-1], ("RemoveDevice", HCI, (DEV,)))


def device(path, **changes):
    values = dict(path=path, address="", address_type="public", name="K380",
                  modalias="usb:v046DpB342d4201", icon="input-keyboard", paired=True,
                  bonded=True, trusted=True, connected=False, blocked=False, rssi=None)
    values.update(changes)
    return BtDevice(**values)


class PureTest(unittest.TestCase):
    def test_stale_duplicates(self):
        cases = (
            ([device("a")], []),
            ([device("a", connected=True), device("b")], ["b"]),
            ([device("a"), device("b")], []),
            ([device("a"), device("b", paired=False)], ["b"]),
            ([device("a", paired=False), device("b", paired=False)], []),
            ([device("a"), device("b", paired=False, rssi=-50)], []),
            ([device("a", connected=True), device("b", name="other")], []),
            ([device("a", connected=True), device("b", modalias="usb:v046DpB34Fd0001")], []),
            ([device("a", connected=True), device("b", modalias="")], []),
            ([device("a", connected=True), device("b", connected=True)], []),
        )
        for devices, expected in cases:
            with self.subTest(devices=devices):
                self.assertEqual([d.path for d in stale_duplicates(devices)], expected)

    def test_diagnose(self):
        on = AdapterState(HCI, "", True, False)
        off = AdapterState(HCI, "", False, False)
        cases = (
            (device("a", connected=True), on, []),
            (device("a"), on, ["out-of-range"]),
            (device("a"), off, ["adapter-off"]),
            (device("a"), None, ["no-adapter"]),
            (device("a", blocked=True), on, ["blocked"]),
            (device("a", paired=False), on, ["not-paired"]),
            (device("a", bonded=False, connected=True), on, ["not-bonded"]),
            (device("a", trusted=False, connected=True), on, ["not-trusted"]),
        )
        for dev, adapter, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual([f.id for f in diagnose(dev, adapter, [dev])], expected)
        current = device("a", connected=True)
        found = diagnose(current, on, [current, device("b")])
        self.assertEqual([f.id for f in found], ["duplicate"])


if __name__ == "__main__":
    unittest.main()
