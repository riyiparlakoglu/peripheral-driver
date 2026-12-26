import re
from dataclasses import dataclass

from gi.repository import Gio, GLib

BUS_NAME = "org.bluez"
ADAPTER = "org.bluez.Adapter1"
DEVICE = "org.bluez.Device1"
AGENT_MANAGER = "org.bluez.AgentManager1"
OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
AGENT_PATH = "/org/peripheral_driver/agent"
REJECTED = "org.bluez.Error.Rejected"

PAIR_TIMEOUT = 60
CALL_TIMEOUT = 30

AGENT_XML = """<node><interface name="org.bluez.Agent1">
<method name="Release"/>
<method name="DisplayPinCode"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
<method name="DisplayPasskey"><arg type="o" direction="in"/><arg type="u" direction="in"/><arg type="q" direction="in"/></method>
<method name="RequestConfirmation"><arg type="o" direction="in"/><arg type="u" direction="in"/></method>
<method name="RequestAuthorization"><arg type="o" direction="in"/></method>
<method name="AuthorizeService"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
<method name="Cancel"/>
</interface></node>"""
AGENT_INFO = Gio.DBusNodeInfo.new_for_xml(AGENT_XML).interfaces[0]

# Identifiers handed to on_done; the UI translates them.
ERRORS = {
    "org.bluez.Error.AuthenticationFailed": "auth-failed",
    "org.bluez.Error.AuthenticationCanceled": "cancelled",
    "org.bluez.Error.AuthenticationRejected": "rejected",
    "org.bluez.Error.AuthenticationTimeout": "timeout",
    "org.bluez.Error.ConnectionAttemptFailed": "connect-failed",
    "org.bluez.Error.InProgress": "busy",
    "org.bluez.Error.NotReady": "adapter-off",
    "org.bluez.Error.DoesNotExist": "device-lost",
    "org.freedesktop.DBus.Error.UnknownObject": "device-lost",
    "org.freedesktop.DBus.Error.UnknownMethod": "device-lost",
    "org.freedesktop.DBus.Error.ServiceUnknown": "bluez-unavailable",
    "org.freedesktop.DBus.Error.NameHasNoOwner": "bluez-unavailable",
    "org.freedesktop.DBus.Error.NoReply": "bluez-unavailable",
}


@dataclass
class BtDevice:
    path: str
    address: str
    address_type: str
    name: str
    modalias: str
    icon: str
    paired: bool
    bonded: bool
    trusted: bool
    connected: bool
    blocked: bool
    rssi: int | None


@dataclass(frozen=True)
class AdapterState:
    path: str
    address: str
    powered: bool
    discovering: bool


@dataclass(frozen=True)
class Finding:
    id: str
    severity: str
    fix: str | None


def error_id(error):
    name = Gio.DBusError.get_remote_error(error)
    if "page-timeout" in error.message:
        return "out-of-range"
    if name in ERRORS:
        return ERRORS[name]
    if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
        return "timeout"
    return "failed"


def _model(device):
    match = re.search(r"v[0-9A-Fa-f]{4}p[0-9A-Fa-f]{4}", device.modalias)
    return (match.group().lower(), device.name) if match else None


def stale_duplicates(devices):
    stale = []
    for device in devices:
        model = _model(device)
        if model is None or device.connected:
            continue
        # Of two paired records with neither connected, nothing tells which one is in use.
        # A freshly discovered, never paired device is not an old record either.
        if not device.paired and device.rssi is not None:
            continue
        if any(other.path != device.path and _model(other) == model
               and (other.connected or (other.paired and not device.paired))
               for other in devices):
            stale.append(device)
    return stale


def diagnose(device, adapter, devices):
    findings = []

    def add(ident, severity, fix):
        findings.append(Finding(ident, severity, fix))

    if adapter is None:
        add("no-adapter", "error", None)
    elif not adapter.powered:
        add("adapter-off", "error", "enable-adapter")
    if device.blocked:
        add("blocked", "error", "unblock")
    if not device.paired:
        add("not-paired", "error", "pair")
    else:
        if not device.bonded:
            add("not-bonded", "warning", "repair")
        if not device.trusted:
            add("not-trusted", "warning", "trust")
    model = _model(device)
    if model and any(_model(d) == model for d in stale_duplicates(devices)):
        add("duplicate", "warning", "remove-duplicates")
    healthy = (adapter is not None and adapter.powered and device.paired and device.bonded
               and device.trusted and not device.blocked)
    if healthy and not device.connected:
        add("out-of-range", "info", "connect")
    return findings


class _Pairing:
    def __init__(self, path, on_code, on_done, owner):
        self.path = path
        self.on_code = on_code
        self.on_done = on_done
        self.owner = owner
        self.registration = 0
        self.timer = 0
        self.confirmation = None
        self.in_pair = False


class Bluez:
    def __init__(self, bus=None):
        self.bus = bus or Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self.on_changed = None
        self._pairing = None
        subscribe = self.bus.signal_subscribe
        flags = Gio.DBusSignalFlags.NONE
        subscribe(BUS_NAME, OBJECT_MANAGER, "InterfacesAdded", "/", None, flags, self._changed)
        subscribe(BUS_NAME, OBJECT_MANAGER, "InterfacesRemoved", "/", None, flags, self._removed)
        subscribe(BUS_NAME, PROPERTIES, "PropertiesChanged", None, None, flags, self._changed)
        subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
                  "/org/freedesktop/DBus", BUS_NAME, flags, self._owner_changed)

    def _objects(self):
        try:
            reply = self.bus.call_sync(BUS_NAME, "/", OBJECT_MANAGER, "GetManagedObjects", None,
                                       GLib.VariantType("(a{oa{sa{sv}}})"),
                                       Gio.DBusCallFlags.NONE, 5000, None)
        except GLib.Error:
            return {}
        return reply.unpack()[0]

    def devices(self):
        result = []
        for path, interfaces in sorted(self._objects().items()):
            p = interfaces.get(DEVICE)
            if p is None:
                continue
            result.append(BtDevice(
                path=path,
                address=p.get("Address", ""),
                address_type=p.get("AddressType", ""),
                name=p.get("Name") or p.get("Alias", ""),
                modalias=p.get("Modalias", ""),
                icon=p.get("Icon", ""),
                paired=p.get("Paired", False),
                bonded=p.get("Bonded", False),
                trusted=p.get("Trusted", False),
                connected=p.get("Connected", False),
                blocked=p.get("Blocked", False),
                rssi=p.get("RSSI")))
        return result

    def adapter_state(self):
        for path, interfaces in sorted(self._objects().items()):
            p = interfaces.get(ADAPTER)
            if p is not None:
                return AdapterState(path, p.get("Address", ""), p.get("Powered", False),
                                    p.get("Discovering", False))
        return None

    def start_scan(self, on_done=None):
        self._adapter_call("StartDiscovery", on_done)

    def stop_scan(self, on_done=None):
        self._adapter_call("StopDiscovery", on_done)

    def connect(self, path, on_done):
        self._call(path, DEVICE, "Connect", None, self._reporter(on_done, "AlreadyConnected"))

    def trust(self, path, on_done=None):
        self._set(path, DEVICE, "Trusted", True, self._reporter(on_done))

    def unblock(self, path, on_done=None):
        self._set(path, DEVICE, "Blocked", False, self._reporter(on_done))

    def power_on(self, on_done=None):
        adapter = self.adapter_state()
        if adapter is None:
            if on_done:
                GLib.idle_add(lambda: on_done("no-adapter") and False)
            return
        self._set(adapter.path, ADAPTER, "Powered", True, self._reporter(on_done))

    def remove(self, path, on_done=None):
        adapter = path.rsplit("/", 1)[0]
        self._call(adapter, ADAPTER, "RemoveDevice", GLib.Variant("(o)", (path,)),
                   self._reporter(on_done))

    def pair(self, path, on_code, on_done):
        if self._pairing:
            GLib.idle_add(lambda: on_done("busy") and False)
            return
        try:
            owner = self.bus.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                "GetNameOwner", GLib.Variant("(s)", (BUS_NAME,)), GLib.VariantType("(s)"),
                Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
        except GLib.Error:
            GLib.idle_add(lambda: on_done("bluez-unavailable") and False)
            return
        job = self._pairing = _Pairing(path, on_code, on_done, owner)
        try:
            job.registration = self.bus.register_object(AGENT_PATH, AGENT_INFO, self._agent_call)
        except GLib.Error:
            self._pairing = None
            GLib.idle_add(lambda: on_done("failed") and False)
            return
        job.timer = GLib.timeout_add_seconds(PAIR_TIMEOUT, self._pair_timeout, job)
        self._call("/org/bluez", AGENT_MANAGER, "RegisterAgent",
                   GLib.Variant("(os)", (AGENT_PATH, "KeyboardDisplay")),
                   lambda error: self._registered(job, error))

    def cancel_pair(self):
        self._abort("cancelled")

    def _call(self, path, interface, method, args, callback, timeout=CALL_TIMEOUT):
        def done(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error as error:
                callback(error)
            else:
                callback(None)

        self.bus.call(BUS_NAME, path, interface, method, args, None, Gio.DBusCallFlags.NONE,
                      timeout * 1000, None, done)

    def _reporter(self, on_done, harmless=None):
        def report(error):
            if on_done is None:
                return
            if error and harmless:
                if Gio.DBusError.get_remote_error(error) == f"org.bluez.Error.{harmless}":
                    error = None
            on_done(error_id(error) if error else None)

        return report

    def _adapter_call(self, method, on_done):
        adapter = self.adapter_state()
        if adapter is None:
            if on_done:
                GLib.idle_add(lambda: on_done("no-adapter") and False)
            return
        self._call(adapter.path, ADAPTER, method, None, self._reporter(on_done))

    def _set(self, path, interface, name, value, callback):
        args = GLib.Variant("(ssv)", (interface, name, GLib.Variant("b", value)))
        self._call(path, PROPERTIES, "Set", args, callback)

    # Each step checks that the job is still current: a late reply after cancel is ignored.
    def _registered(self, job, error):
        if job is not self._pairing:
            return
        if error:
            self._finish(error_id(error))
            return
        job.in_pair = True
        self._call(job.path, DEVICE, "Pair", None, lambda e: self._paired(job, e),
                   PAIR_TIMEOUT + 5)

    def _paired(self, job, error):
        if job is not self._pairing:
            return
        job.in_pair = False
        if error and Gio.DBusError.get_remote_error(error) != "org.bluez.Error.AlreadyExists":
            self._finish(error_id(error))
            return
        GLib.source_remove(job.timer)
        job.timer = 0
        self._set(job.path, DEVICE, "Trusted", True, lambda e: self._trusted(job, e))

    def _trusted(self, job, error):
        if job is not self._pairing:
            return
        if error:
            self._finish(error_id(error))
            return
        self._call(job.path, DEVICE, "Connect", None, lambda e: self._connected(job, e))

    def _connected(self, job, error):
        if job is not self._pairing:
            return
        if error and Gio.DBusError.get_remote_error(error) != "org.bluez.Error.AlreadyConnected":
            ident = error_id(error)
            self._finish("connect-failed" if ident == "failed" else ident)
            return
        self._finish(None)

    def _pair_timeout(self, job):
        job.timer = 0
        if job is self._pairing:
            self._abort("timeout")
        return False

    def _abort(self, reason):
        job = self._pairing
        if job is None:
            return
        if job.in_pair:
            self._call(job.path, DEVICE, "CancelPairing", None, lambda error: None)
        self._finish(reason)

    def _finish(self, result):
        job, self._pairing = self._pairing, None
        if job.timer:
            GLib.source_remove(job.timer)
        if job.confirmation:
            job.confirmation.return_dbus_error(REJECTED, "Pairing ended")
        self._call("/org/bluez", AGENT_MANAGER, "UnregisterAgent",
                   GLib.Variant("(o)", (AGENT_PATH,)), lambda error: None)
        self.bus.unregister_object(job.registration)
        job.on_done(result)

    def _agent_call(self, _bus, sender, _path, _interface, method, parameters, invocation):
        job = self._pairing
        args = parameters.unpack()
        if job is None or sender != job.owner or (args and args[0] != job.path):
            invocation.return_dbus_error(REJECTED, "Not requested")
            return
        if method == "RequestConfirmation":
            job.confirmation = invocation

            def reply(accept):
                if job.confirmation is not invocation or job is not self._pairing:
                    return
                job.confirmation = None
                if accept:
                    invocation.return_value(None)
                else:
                    invocation.return_dbus_error(REJECTED, "Rejected by user")

            job.on_code(f"{args[1]:06d}", None, reply)
            return
        # The user picked this device, so its own service requests need no further question.
        invocation.return_value(None)
        if method == "DisplayPinCode":
            job.on_code(args[1], None, None)
        elif method == "DisplayPasskey":
            job.on_code(f"{args[1]:06d}", args[2], None)
        elif method == "Cancel" and job.confirmation:
            job.confirmation.return_dbus_error(REJECTED, "Cancelled")
            job.confirmation = None

    def _changed(self, *_args):
        if self.on_changed:
            self.on_changed()

    def _removed(self, _bus, _sender, _path, _interface, _signal, parameters):
        path, interfaces = parameters.unpack()
        if self._pairing and path == self._pairing.path and DEVICE in interfaces:
            self._finish("device-lost")
        self._changed()

    def _owner_changed(self, _bus, _sender, _path, _interface, _signal, parameters):
        _name, old, _new = parameters.unpack()
        if self._pairing and old == self._pairing.owner:
            self._finish("bluez-unavailable")
        self._changed()
