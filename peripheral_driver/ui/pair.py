from gi.repository import Adw, GLib, Gtk

from .i18n import _
from .model import find_again, pairable
from .names import error_text
from .widgets import Section, button, confirm, row

SEARCH_SECONDS = 60


class PairDialog(Adw.Dialog):
    """Scan, pick, show the code, report. `repair` is a record to replace once it is found."""

    def __init__(self, window, target=None, repair=None):
        super().__init__(title=_("Add Device"), content_width=460, content_height=480)
        self.window = window
        self.bluez = window.bluez
        self.repair = repair
        self.old = None
        self.state = None
        self.scanning = False
        self.reply = None
        self._timer = 0
        self._listed = None

        self.stack = Gtk.Stack(vhomogeneous=False)
        self.found = Section(title=_("Nearby Devices"),
                             description=_("Put your keyboard or mouse into pairing mode."))
        self.found.set_header_suffix(Gtk.Spinner(spinning=True, valign=Gtk.Align.CENTER))
        page = Adw.PreferencesPage()
        page.add(self.found)
        self.stack.add_named(page, "search")

        self.instruction = self._label()
        self.code = self._label("title-1")
        self.hint = self._label("dim-label")
        self.yes = button(_("Codes Match"), lambda: self._answer(True), "suggested-action")
        self.no = button(_("They Differ"), lambda: self._answer(False))
        self.stack.add_named(self._column(self.instruction, self.code, self.hint,
                                          self.yes, self.no), "pairing")

        self.result = self._label("title-4")
        self.retry = button(_("Search Again"), self.search)
        self.done = button(_("Close"), self.close, "suggested-action")
        self.stack.add_named(self._column(self.result, self.done, self.retry), "result")

        view = Adw.ToolbarView(content=self.stack)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        self.connect("closed", lambda *_args: self.shutdown())

        if target:
            self.pair(target)
        else:
            self.search()

    def _label(self, *classes):
        label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        for name in classes:
            label.add_css_class(name)
        return label

    def _column(self, *children):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, valign=Gtk.Align.CENTER,
                      margin_top=24, margin_bottom=24, margin_start=24, margin_end=24)
        for child in children:
            if isinstance(child, Gtk.Button):
                child.set_halign(Gtk.Align.CENTER)
            box.append(child)
        return Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER)

    def _show(self, name):
        self.stack.set_visible_child_name(name)

    def _message(self, instruction, code="", hint=""):
        self.instruction.set_text(instruction)
        for label, text in ((self.code, code), (self.hint, hint)):
            label.set_text(text)
            label.set_visible(bool(text))
        self.yes.set_visible(False)
        self.no.set_visible(False)

    def pair_again(self, record):
        self._stop_search()
        self.repair = record
        self.search()

    def _forget(self, record):
        self._stop_search()
        self.state = "removing"
        self._message(_("Deleting the old pairing…"))
        self.bluez.remove(record.path, self._removed)

    def _confirm_again(self, record):
        confirm(self, _("Pair this device again?"),
                _("“{name}” is already paired but not connected. The saved pairing will be "
                  "deleted and a new one will be made.").format(name=record.name),
                _("Delete and Pair Again"), lambda: self.pair_again(record))

    def _removed(self, error):
        if self.state != "removing":
            return
        if error and error != "device-lost":
            # The record is still there, so searching again is an ordinary scan.
            self.repair = None
            self.finish(error)
        else:
            self.search()

    def search(self):
        self.state = "search"
        self._listed = None
        self.found.clear()
        if self.repair:
            self._show("pairing")
            self._message(_("Looking for “{name}”…").format(name=self.repair.name),
                          hint=_("Keep the device in pairing mode."))
            self._timer = GLib.timeout_add_seconds(SEARCH_SECONDS, self._search_timeout)
        else:
            self._show("search")
        self.scanning = True
        self.bluez.start_scan(self._scan_started)

    def _scan_started(self, error):
        if error and self.state == "search":
            self.finish(error)
        else:
            self.update(self.window.bluez.devices())

    def _search_timeout(self):
        self._timer = 0
        self.finish("not-found")
        return False

    def update(self, devices):
        if self.state != "search":
            return
        if self.repair:
            old = next((d for d in devices if d.path == self.repair.path and d.paired), None)
            device = find_again(self.repair, devices)
            if device:
                self.old = old
                self.pair(device)
            elif old and not old.connected and old.rssi is not None:
                # Discoverable under the same address: the old record is in the way.
                self._forget(old)
            return
        found = sorted((d for d in devices if pairable(d)), key=lambda d: (d.name, d.address))
        signature = [(d.path, d.name, d.paired) for d in found]
        if signature == self._listed:
            return
        self._listed = signature
        self.found.clear()
        for device in found:
            item = self.found.append(row(device.name or device.address, device.address))
            if device.paired:
                item.add_suffix(button(_("Pair Again"),
                                       lambda device=device: self._confirm_again(device)))
            else:
                item.add_suffix(button(_("Pair"), lambda device=device: self.pair(device)))

    def _stop_search(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self.scanning:
            self.scanning = False
            self.bluez.stop_scan()

    def pair(self, device):
        self._stop_search()
        self.state = "pairing"
        self.target = device
        self._show("pairing")
        self._message(_("Pairing with “{name}”…").format(name=device.name or device.address))
        self.bluez.pair(device.path, self._code, self._paired)

    def _code(self, code, entered, reply):
        self.reply = reply
        if reply:
            self._message(_("Check that the device shows this code."), code)
            self.yes.set_visible(True)
            self.no.set_visible(True)
        else:
            hint = ""
            if entered:
                hint = _("Characters typed: {count}").format(count=entered)
            self._message(_("Type this code on the keyboard, then press Enter."), code, hint)

    def _answer(self, accept):
        reply, self.reply = self.reply, None
        if reply:
            self._message(_("Pairing…"))
            reply(accept)

    def _paired(self, error):
        if self.state != "pairing":
            return
        if error is None:
            self.window.remember(self.target.address)
            self._remove_replaced()
        self.finish(error)

    def _remove_replaced(self):
        # The device came back under a new address, which leaves its old record behind.
        old, self.old = self.old, None
        if old and any(d.path == old.path and not d.connected for d in self.bluez.devices()):
            self.bluez.remove(old.path)

    def finish(self, error):
        self._stop_search()
        self.state = "result"
        self.result.set_text(error_text(error) if error else _("The device is paired and "
                                                             "connected."))
        self.retry.set_visible(error is not None)
        self.done.set_visible(True)
        self._show("result")
        self.window.refresh()

    def shutdown(self):
        state, self.state = self.state, "closed"
        self._stop_search()
        if state == "pairing":
            self.bluez.cancel_pair()
        if self.window.pair_dialog is self:
            self.window.pair_dialog = None
