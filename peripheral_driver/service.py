import logging
import os
import signal

from gi.repository import Gio, GLib

from . import config, keys
from .hidpp import DeviceUnreachable, HidppError
from .uinput import UInput

log = logging.getLogger(__name__)

REPROG_CONTROLS = 0x1B04
WIRELESS_STATUS = 0x1D4B
CONNECTION_NOTICE = 0x41
RETRY_SECONDS = 5


def _find_nodes():
    from .hidraw import find_nodes
    return find_nodes()


def _open_devices(nodes):
    from .device import open_devices
    return open_devices(nodes, notifications=True)


def _launch(app_id):
    # new() returns NULL for an uninstalled application, which PyGObject reports as TypeError.
    try:
        app = Gio.DesktopAppInfo.new(app_id)
    except TypeError:
        app = None
    if app is None:
        log.warning("application %s is not installed", app_id)
    else:
        app.launch([], None)


def _spawn(argv):
    Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE)


class Service:
    def __init__(self, config_path=None, find_nodes=_find_nodes, open_devices=_open_devices,
                 keyboard_factory=UInput, spawn=_spawn, schedule=GLib.idle_add,
                 launch=_launch):
        self.config_path = config_path or config.default_path()
        self._find_nodes = find_nodes
        self._open_devices = open_devices
        self._keyboard_factory = keyboard_factory
        self._spawn = spawn
        self._schedule = schedule
        self._launch = launch
        self._settings = {}
        self._keyboard = None
        self._nodes = {}     # path -> (channel, devices)
        self._watches = {}   # path -> GLib source id
        self._pending = set()
        self._diverted = {}  # device -> {cid}
        self._pressed = {}   # device -> {cid: held key codes}
        self._monitors = []
        self._timer = None

    def start(self):
        self.reload()
        self._virtual_keyboard()
        os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
        self._monitor(Gio.File.new_for_path(self.config_path).monitor_file, self._config_changed)
        self._monitor(Gio.File.new_for_path("/dev").monitor_directory, self._dev_changed)
        self.scan()
        self._timer = GLib.timeout_add_seconds(RETRY_SECONDS, self.tick)

    def stop(self):
        for monitor in self._monitors:
            monitor.cancel()
        self._monitors = []
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None
        for device in list(self._diverted):
            for cid in self._diverted.pop(device):
                try:
                    device.set_control(cid, False)
                except (HidppError, DeviceUnreachable) as error:
                    log.warning("%s: cannot restore button %d: %s", device.name, cid, error)
        for path in list(self._nodes):
            self._drop(path)
        if self._keyboard:
            self._keyboard.close()
            self._keyboard = None

    def _monitor(self, create, callback):
        try:
            monitor = create(Gio.FileMonitorFlags.WATCH_MOVES, None)
        except GLib.Error as error:
            log.warning("cannot watch for changes: %s", error)
            return
        monitor.connect("changed", callback)
        self._monitors.append(monitor)

    def _config_changed(self, *_args):
        if self.reload():
            for device in self._devices():
                self.configure(device)

    def _dev_changed(self, _monitor, file, _other, event):
        path = file.get_path()
        if not os.path.basename(path).startswith("hidraw"):
            return
        if event == Gio.FileMonitorEvent.DELETED:
            self._drop(path)
        elif event in (Gio.FileMonitorEvent.CREATED, Gio.FileMonitorEvent.ATTRIBUTE_CHANGED):
            # ATTRIBUTE_CHANGED is udev granting access after the node appeared.
            self._schedule(self._scan_once)

    def _scan_once(self):
        self.scan()
        return False

    def reload(self):
        try:
            self._settings = config.load(self.config_path)["devices"]
        except config.ConfigError as error:
            log.error("keeping the previous settings: %s", error)
            return False
        return True

    def tick(self):
        self.scan()
        for device in list(self._pending):
            self.configure(device)
        return True

    def scan(self):
        nodes = {node.path: node for node in self._find_nodes()}
        for path in set(self._nodes) - set(nodes):
            self._drop(path)
        for path in set(nodes) - set(self._nodes):
            self._open(nodes[path])

    def _open(self, node):
        devices = self._open_devices([node])
        if not devices:
            return
        channel = devices[0].channel
        self._nodes[node.path] = (channel, devices)
        channel.on_event = lambda *event: self._event(node.path, *event)
        self._watches[node.path] = GLib.unix_fd_add_full(
            GLib.PRIORITY_DEFAULT, channel.fileno(),
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
            self._readable, node.path)
        for device in devices:
            self.configure(device)

    def _drop(self, path):
        if path not in self._nodes:
            return
        channel, devices = self._nodes.pop(path)
        for device in devices:
            self._release(device)
            self._pending.discard(device)
            self._diverted.pop(device, None)
        watch = self._watches.pop(path, None)
        if watch:
            GLib.source_remove(watch)
        channel.on_event = None
        channel.close()

    def _readable(self, _fd, condition, path):
        channel = self._nodes[path][0]
        try:
            if condition & (GLib.IOCondition.HUP | GLib.IOCondition.ERR):
                raise DeviceUnreachable("device node closed")
            channel.dispatch()
        except DeviceUnreachable as error:
            log.info("%s: %s", path, error)
            # Returning False removes the source, so _drop must not remove it again.
            self._watches.pop(path, None)
            self._drop(path)
            return False
        return path in self._watches

    def _devices(self):
        return [device for _channel, devices in self._nodes.values() for device in devices]

    def _virtual_keyboard(self):
        if self._keyboard is None:
            try:
                self._keyboard = self._keyboard_factory()
            except OSError as error:
                log.warning("cannot open the virtual keyboard: %s", error)
        return self._keyboard

    def configure(self, device):
        self._pending.discard(device)
        settings = self._settings.get(device.key, {})
        try:
            if not device.online and not device.refresh():
                self._pending.add(device)
                return
            for name, setter in (("fn_keys", "set_fn_keys"), ("dpi", "set_dpi"),
                                 ("wheel_inverted", "set_wheel_inverted")):
                if name in settings:
                    self._try(device, getattr(device, setter), settings[name])
            if settings.get("smartshift"):
                self._try(device, lambda v: device.set_smartshift(**v), settings["smartshift"])
            self._divert(device, settings.get("buttons", {}))
        except DeviceUnreachable as error:
            log.info("%s is not answering: %s", device.name, error)
            self._pending.add(device)
        except HidppError as error:
            log.warning("%s: %s", device.name, error)

    def _try(self, device, function, *args):
        try:
            function(*args)
            return True
        except HidppError as error:
            log.warning("%s: %s", device.name, error)
            return False

    def _divert(self, device, buttons):
        wanted = {cid for cid, action in buttons.items()
                  if action["type"] in ("command", "app")
                  # Diverting without a virtual keyboard would leave the button dead.
                  or (action["type"] == "key" and self._virtual_keyboard())}
        diverted = self._diverted.setdefault(device, set())
        for cid in diverted - wanted:
            self._try(device, device.set_control, cid, False)
            diverted.discard(cid)
            codes = self._pressed.get(device, {}).pop(cid, None)
            if codes:
                self._keyboard.release(codes)
        for cid in wanted:
            if self._try(device, device.set_control, cid, True):
                diverted.add(cid)

    def _event(self, path, index, feature_index, function, data):
        if path not in self._nodes:
            return
        device = next((d for d in self._nodes[path][1] if d.index == index), None)
        if feature_index == CONNECTION_NOTICE:
            if data and data[0] & 0x40:
                if device:
                    device.online = False
                    self._release(device)
            elif device:
                self._schedule(self._wake, device)
            else:
                self._schedule(self._reopen, path)
        elif device is None:
            return
        elif feature_index and feature_index == device.features.get(WIRELESS_STATUS):
            self._schedule(self._wake, device)
        elif (feature_index and feature_index == device.features.get(REPROG_CONTROLS)
              and function == 0):
            self._buttons(device, data)

    # Deferred: events arrive from inside Channel requests, which must not nest.
    def _wake(self, device):
        if device in self._devices():
            self._release(device)
            try:
                device.refresh()
            except HidppError as error:
                log.warning("%s: %s", device.name, error)
            self.configure(device)
        return False

    def _reopen(self, path):
        self._drop(path)
        self.scan()
        return False

    def _buttons(self, device, data):
        down = set()
        for offset in range(0, min(len(data), 8) - 1, 2):
            cid = int.from_bytes(data[offset:offset + 2], "big")
            if not cid:
                break
            down.add(cid)
        pressed = self._pressed.setdefault(device, {})
        for cid in set(pressed) - down:
            codes = pressed.pop(cid)
            if codes:
                self._keyboard.release(codes)
        actions = self._settings.get(device.key, {}).get("buttons", {})
        for cid in down - set(pressed):
            pressed[cid] = self._run(actions.get(cid, {}))

    def _run(self, action):
        if action.get("type") == "key" and self._virtual_keyboard():
            codes = keys.parse(action["keys"])
            self._keyboard.press(codes)
            return codes
        if action.get("type") == "command":
            try:
                self._spawn(action["argv"])
            except (GLib.Error, OSError) as error:
                log.warning("cannot run %s: %s", action["argv"][0], error)
        if action.get("type") == "app":
            try:
                self._launch(action["id"])
            except GLib.Error as error:
                log.warning("cannot open %s: %s", action["id"], error)
        return []

    def _release(self, device):
        for codes in self._pressed.pop(device, {}).values():
            if codes:
                self._keyboard.release(codes)


def run():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    loop = GLib.MainLoop()
    service = Service()

    def quit_loop():
        loop.quit()
        return False

    for number in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, number, quit_loop)
    service.start()
    try:
        loop.run()
    finally:
        service.stop()
    return 0
