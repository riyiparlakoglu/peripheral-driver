import logging

from gi.repository import Adw, GLib, Gtk

from .. import config
from .backend import Worker
from .device_page import DevicePage
from .i18n import _
from .model import merge
from .names import battery_text, error_text
from .pair import PairDialog
from .widgets import Section, button, row

log = logging.getLogger(__name__)

NAME = "Peripheral Driver"
POLL_SECONDS = 15
# The hidraw node shows up a moment after the Bluetooth connection.
SETTLE_SECONDS = 2


class Window(Adw.ApplicationWindow):
    def __init__(self, bluez, devices, service, config_path=None, **kwargs):
        super().__init__(title=NAME, default_width=560, default_height=640, **kwargs)
        self.bluez = bluez
        self.devices = devices
        self.service = service
        self.config_path = config_path or config.default_path()
        self.worker = Worker()
        self.system = Worker()
        self.hid = []
        self.denied = False
        self.entries = []
        self.bt_devices = []
        self.adapter = None
        self.service_active = True
        self.pair_dialog = None
        self._banners = []
        self._pending_refresh = 0
        self._connected = None
        self._listed = None
        self._sources = []
        self._added = set()
        self.settings_error = False
        self._load_config()

        self.navigation = Adw.NavigationView()
        self.toasts = Adw.ToastOverlay(child=self.navigation)
        self.set_content(self.toasts)

        page = Adw.PreferencesPage()
        self.notes = Section()
        self.list = Section(title=_("Devices"))
        page.add(self.notes)
        page.add(self.list)
        header = Adw.HeaderBar()
        header.pack_start(button(_("Add Device"), self.add_device))
        self.navigation.add(Adw.NavigationPage(title=NAME, child=self.toolbar(header, page)))

        bluez.on_changed = self._bluez_changed
        self._sources = [GLib.timeout_add_seconds(POLL_SECONDS, self._poll)]
        self.connect("close-request", self._closed)
        self.refresh()
        self.refresh_devices()
        self.refresh_service()

    def toolbar(self, header, content):
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(header)
        banner = Adw.Banner(title=_("Settings are not applied because the background service "
                                    "is not running."),
                            button_label=_("Start"), revealed=self._service_missing())
        banner.connect("button-clicked", lambda *_args: self.start_service())
        view.add_top_bar(banner)
        self._banners.append(banner)
        return view

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, use_markup=False))

    def _closed(self, *_args):
        for source in self._sources:
            GLib.source_remove(source)
        self._sources = []
        if self._pending_refresh:
            GLib.source_remove(self._pending_refresh)
            self._pending_refresh = 0
        if self.pair_dialog:
            self.pair_dialog.shutdown()
        self.bluez.on_changed = None
        return False

    # Settings are only written here; the service applies them to the device.
    def _load_config(self):
        try:
            data = config.load(self.config_path)
        except config.ConfigError as error:
            log.warning("%s", error)
            self.settings_error = True
            data = {"devices": {}}
        else:
            self.settings_error = False
        self._added = set(data.get("added", []))
        self._has_settings = bool(data["devices"])
        return data

    def settings(self, key):
        return self._load_config()["devices"].get(key, {})

    def _save(self, change):
        try:
            data = config.load(self.config_path)
            change(data)
            config.save(data, self.config_path)
        except (config.ConfigError, OSError) as error:
            log.warning("%s", error)
            self.toast(_("The settings could not be saved."))
            return
        self._has_settings = bool(data["devices"])
        if self._has_settings and not self.service_active:
            self.start_service()

    def _service_missing(self):
        return self._has_settings and not self.service_active

    def save_setting(self, key, name, value):
        self._save(lambda data: data["devices"].setdefault(key, {}).__setitem__(name, value))

    def save_button(self, key, cid, action):
        self._save(lambda data: data["devices"].setdefault(key, {})
                   .setdefault("buttons", {}).__setitem__(cid, action))

    def remember(self, address):
        self._added.add(address)
        self._save(lambda data: data.__setitem__("added", sorted(self._added)))

    def refresh(self):
        self.bt_devices = self.bluez.devices()
        self.adapter = self.bluez.adapter_state()
        self._update()
        connected = {d.address for d in self.bt_devices if d.connected}
        if self._connected is not None and connected != self._connected:
            self.refresh_devices()
            self._later(SETTLE_SECONDS, self.refresh_devices)
        self._connected = connected
        if self.pair_dialog:
            self.pair_dialog.update(self.bt_devices)

    def _later(self, seconds, function):
        def run():
            self._sources.remove(source)
            function()
            return False

        source = GLib.timeout_add_seconds(seconds, run)
        self._sources.append(source)

    def _bluez_changed(self):
        # Signal strength changes arrive constantly while scanning.
        if not self._pending_refresh:
            self._pending_refresh = GLib.timeout_add(300, self._refresh_once)

    def _refresh_once(self):
        self._pending_refresh = 0
        self.refresh()
        return False

    def _poll(self):
        self.refresh()
        self.refresh_devices()
        self.refresh_service()
        return True

    def refresh_devices(self):
        self.worker.submit(self.devices.scan, self._scanned)

    def _scanned(self, result, error):
        if error:
            return
        self.hid, self.denied = result
        self._update()

    def refresh_service(self):
        self.system.submit(self.service.is_active, self._service_checked)

    def start_service(self):
        def done(started, error):
            if error or not started:
                self.toast(_("The service could not be started."))
            self.refresh_service()

        self.system.submit(self.service.start, done)

    def _service_checked(self, active, error):
        self.service_active = bool(active) and not error
        for banner in self._banners:
            banner.set_revealed(self._service_missing())

    def _update(self):
        self.entries = merge(self.bt_devices, self.hid, self._added)
        self._update_list()
        page = self.navigation.get_visible_page()
        if isinstance(page, DevicePage):
            entry = self.entry(page.entry_id)
            if entry:
                page.update(entry)
            else:
                self.navigation.pop()

    def entry(self, entry_id):
        return next((e for e in self.entries if e.id == entry_id), None)

    def _update_list(self):
        signature = ([(e.id, e.name, e.connected, e.battery) for e in self.entries], self.denied,
                     self.settings_error)
        if signature == self._listed:
            return
        self._listed = signature
        self.notes.clear()
        if self.denied:
            self.notes.append(row(_("Some settings are hidden because this account has no "
                                    "permission to access the device.")))
        if self.settings_error:
            self.notes.append(row(_("The settings file cannot be read, so changes are not "
                                    "saved.")))
        self.notes.set_visible(bool(self.notes.rows))
        self.list.clear()
        self.list.set_description(None if self.entries else
                                  _("No devices found. Use Add Device to pair one."))
        for entry in self.entries:
            state = _("Connected") if entry.connected else _("Not connected")
            battery = battery_text(entry.battery)
            item = row(entry.name, f"{state} · {battery}" if battery else state)
            item.set_activatable(True)
            item.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            item.connect("activated", lambda _row, ident=entry.id: self.open_device(ident))
            self.list.append(item)

    def open_device(self, entry_id):
        entry = self.entry(entry_id)
        if entry:
            page = DevicePage(self, entry)
            self.navigation.push(page)
            page.update(entry)

    def add_device(self, target=None, repair=None):
        if self.adapter is None:
            self.toast(_("This computer has no Bluetooth adapter."))
        elif not self.adapter.powered:
            def powered(error):
                self.refresh()
                if error:
                    self.toast(error_text(error))
                elif self.adapter and self.adapter.powered:
                    self.add_device(target, repair)

            self.bluez.power_on(powered)
        else:
            self.pair_dialog = PairDialog(self, target=target, repair=repair)
            self.pair_dialog.present(self)
