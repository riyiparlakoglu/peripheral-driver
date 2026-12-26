from gi.repository import Adw, Gtk

from ..bluez import diagnose, stale_duplicates
from .action_dialog import ActionDialog
from .actions import DEFAULT, action_text
from .backend import read_settings
from .i18n import _
from .model import same_model
from .names import FINDINGS, battery_text, control_name, error_text, is_named
from .widgets import Section, button, confirm, row


class DevicePage(Adw.NavigationPage):
    def __init__(self, window, entry):
        super().__init__(title=entry.name)
        self.window = window
        self.entry_id = entry.id
        self.entry = entry
        self.connect_failed = False
        self.busy = False
        self.groups = []
        self.button_rows = {}
        self._status = None
        self._loaded = None

        self.page = Adw.PreferencesPage()
        self.status = Section()
        self.page.add(self.status)
        self.set_child(window.toolbar(Adw.HeaderBar(), self.page))

    def update(self, entry):
        self.entry = entry
        self.set_title(entry.name)
        self._update_status()
        self._update_settings()

    def _findings(self):
        bt = self.entry.bt
        if bt is None:
            return []
        findings = diagnose(bt, self.window.adapter, self.window.bt_devices)
        items = [(f.id, f.fix) for f in findings]
        # A failed connection to a healthy record usually means the two keys differ.
        if self.connect_failed and not bt.connected and not any(f == "repair" for _i, f in items):
            items.append(("connect-failed", "repair"))
        return items

    def _update_status(self):
        entry = self.entry
        if entry.connected:
            self.connect_failed = False
        findings = self._findings()
        signature = (entry.connected, entry.battery, self.busy, findings)
        if signature == self._status:
            return
        self._status = signature
        self.status.clear()
        state = _("Connected") if entry.connected else _("Not connected")
        self.status.append(row(state, battery_text(entry.battery)))
        for ident, fix in findings:
            if ident == "connect-failed":
                title, label = error_text(ident), _("Repair")
            else:
                title, label = FINDINGS[ident]
            item = self.status.append(row(title))
            if fix:
                widget = button(label, lambda fix=fix: self.fix(fix))
                widget.set_sensitive(not self.busy)
                item.add_suffix(widget)

    def fix(self, name):
        bt = self.entry.bt
        bluez = self.window.bluez
        if name == "enable-adapter":
            bluez.power_on(self._done)
        elif name == "unblock":
            bluez.unblock(bt.path, self._done)
        elif name == "trust":
            bluez.trust(bt.path, self._done)
        elif name == "connect":
            self.busy = True
            self._update_status()
            bluez.connect(bt.path, self._connected)
        elif name == "pair":
            self.window.add_device(target=bt)
        elif name == "repair":
            self._confirm_repair(bt)
        elif name == "remove-duplicates":
            self._confirm_duplicates(bt)

    def _done(self, error):
        if error:
            self.window.toast(error_text(error))
        self.window.refresh()

    def _connected(self, error):
        self.busy = False
        # A device that is merely off or asleep must not lead to deleting its pairing.
        self.connect_failed = error in ("connect-failed", "auth-failed")
        self._done(error)

    def _confirm_repair(self, bt):
        body = _("First put the device into pairing mode: hold its pairing button until the "
                 "light blinks. Once it is found, the saved pairing of “{name}” will be "
                 "deleted and the device will be paired again.").format(name=bt.name)
        confirm(self.window, _("Pair this device again?"), body, _("Delete and Pair Again"),
                lambda: self.window.add_device(repair=bt))

    def _confirm_duplicates(self, bt):
        stale = [d for d in stale_duplicates(self.window.bt_devices) if same_model(d, bt)]
        body = _("These records are not connected and will be deleted. If you own two devices "
                 "of this model, one of them will have to be paired again.")
        body += "\n\n" + "\n".join(f"{d.name} ({d.address})" for d in stale)

        def remove():
            # Something may have connected while the question was open.
            paths = {d.path for d in stale}
            for device in stale_duplicates(self.window.bluez.devices()):
                if device.path in paths:
                    self.window.bluez.remove(device.path, self._done)

        confirm(self.window, _("Delete old records?"), body, _("Delete"), remove)

    def _update_settings(self):
        entry = self.entry
        device = entry.device
        signature = (id(device), entry.connected, self.window.denied,
                     device.online if device else None)
        if signature == self._loaded:
            return
        self._loaded = signature
        if device is None:
            if self.window.denied:
                self._note(_("Settings are hidden because this account has no permission to "
                             "access the device."))
            elif entry.connected:
                self._note(_("This device has no settings that can be changed here."))
            else:
                self._note(_("Connect the device to change its settings."))
        elif entry.bt is not None and not entry.connected:
            self._note(_("Connect the device to change its settings."))
        else:
            self._note(_("Reading settings…"))
            self.window.worker.submit(lambda: read_settings(device),
                                      lambda values, error: self._read(signature, values, error))

    def _clear_settings(self):
        for group in self.groups:
            self.page.remove(group)
        self.groups = []
        self.button_rows = {}

    def _group(self, title=""):
        group = Adw.PreferencesGroup(title=title)
        self.page.add(group)
        self.groups.append(group)
        return group

    def _note(self, text):
        self._clear_settings()
        self._group().add(row(text))

    def _read(self, signature, values, error):
        if signature != self._loaded:
            return
        if error or values is None:
            self._note(_("The device is not answering. Press a key or move the mouse, then open "
                         "this page again."))
            self._loaded = None
            return
        self._clear_settings()
        self._build(values, self.window.settings(self.entry.device.key))
        if not self.groups:
            self._note(_("This device has no settings that can be changed here."))

    def _save(self, name, value):
        self.window.save_setting(self.entry.device.key, name, value)

    def _switch(self, group, title, active, name):
        widget = Adw.SwitchRow(title=title, active=active)
        widget.connect("notify::active", lambda w, _p: self._save(name, w.get_active()))
        group.add(widget)

    def _build(self, values, saved):
        if values["fn_keys"] is not None:
            self._switch(self._group(_("Keyboard")), _("Use F1 to F12 without the Fn key"),
                         saved.get("fn_keys", values["fn_keys"]), "fn_keys")
        choices = values["dpi_choices"] or []
        smartshift = values["smartshift"]
        inverted = values["wheel_inverted"]
        has_dpi = values["dpi"] is not None and len(choices) > 1
        if has_dpi or smartshift or inverted is not None:
            group = self._group(_("Mouse"))
            if has_dpi:
                self._dpi(group, saved.get("dpi", values["dpi"]), choices)
            if smartshift:
                self._smartshift(group, smartshift, saved.get("smartshift", {}))
            if inverted is not None:
                self._switch(group, _("Reverse scroll direction"),
                             saved.get("wheel_inverted", inverted), "wheel_inverted")
        controls = [c for c in values["controls"] or [] if (c.remappable or c.divertable) and not c.virtual]
        if controls:
            group = self._group(_("Buttons"))
            others = Adw.ExpanderRow(title=_("Other keys"))
            buttons = saved.get("buttons", {})
            for control in controls:
                item = self._button(control, buttons.get(control.cid, DEFAULT))
                if is_named(control):
                    group.add(item)
                else:
                    others.add_row(item)
            if not all(is_named(c) for c in controls):
                group.add(others)

    def _dpi(self, group, value, choices):
        adjustment = Gtk.Adjustment(lower=choices[0], upper=choices[-1],
                                    step_increment=choices[1] - choices[0], value=value)
        widget = Adw.SpinRow(title=_("Pointer speed (DPI)"), adjustment=adjustment)

        def changed(*_args):
            chosen = int(widget.get_value())
            nearest = min(choices, key=lambda c: abs(c - chosen))
            if nearest != chosen:
                widget.set_value(nearest)
            else:
                self._save("dpi", nearest)

        widget.connect("notify::value", changed)
        group.add(widget)

    def _smartshift(self, group, current, saved):
        state = {"mode": saved.get("mode") or current.mode,
                 "auto_disengage": saved.get("auto_disengage") or current.auto_disengage}
        mode = Adw.ComboRow(title=_("Wheel mode"),
                            model=Gtk.StringList.new([_("Free spin"), _("Ratchet")]),
                            selected=0 if state["mode"] == 1 else 1)
        speed = Adw.SpinRow(
            title=_("Free spin threshold"),
            subtitle=_("Lower values unlock the wheel sooner. 255 never unlocks it."),
            adjustment=Gtk.Adjustment(lower=1, upper=255, step_increment=1,
                                      value=state["auto_disengage"] or 1))

        def changed(name, value):
            state[name] = value
            self._save("smartshift", dict(state))

        mode.connect("notify::selected",
                     lambda w, _p: changed("mode", w.get_selected() + 1))
        speed.connect("notify::value",
                      lambda w, _p: changed("auto_disengage", int(w.get_value())))
        group.add(mode)
        group.add(speed)

    def _button(self, control, action):
        item = row(control_name(control), action_text(action))
        self.button_rows[control.cid] = item
        if control.divertable:
            current = {"action": action}

            def save(new):
                current["action"] = new
                self.window.save_button(self.entry.device.key, control.cid, new)
                item.set_subtitle(action_text(new))

            item.set_activatable(True)
            item.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            item.connect("activated", lambda *_args: ActionDialog(
                control_name(control), current["action"], save).present(self.window))
        else:
            item.set_subtitle(_("Cannot be changed"))
            item.set_sensitive(False)
        return item
