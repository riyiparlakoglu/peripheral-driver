import shlex

from gi.repository import Adw, Gdk, Gtk

from .. import keys
from .actions import DEFAULT, LABELS, PRESETS, action_text, applications
from .i18n import _
from .widgets import button, row

MODIFIERS = frozenset(keys.CODES[name] for name in (
    "ctrl", "rightctrl", "shift", "rightshift", "alt", "altgr", "super", "rightsuper"))
# GDK hardware keycodes are the Linux key codes shifted by 8, on X11 and Wayland.
XKB_OFFSET = 8


class Capture:
    """Turns key presses and releases into a shortcut."""

    def __init__(self):
        self.held = []

    def press(self, code):
        """The finished shortcut, "" for a key that cannot be used, or None to wait."""
        if code in MODIFIERS:
            if code not in self.held:
                self.held.append(code)
            return None
        return self._finish(self.held + [code])

    def release(self, code):
        # A modifier pressed and released on its own is a shortcut too.
        if code in self.held:
            return self._finish(list(self.held))
        return None

    def _finish(self, codes):
        self.held = []
        try:
            return keys.format_keys(codes)
        except ValueError:
            return ""


class ActionDialog(Adw.Dialog):
    """Pick what a button does. A click on an entry saves it and closes the dialog."""

    def __init__(self, title, action, save):
        super().__init__(title=title, content_width=440, content_height=560)
        self.current = action
        self.save = save
        self.capture = None
        self.navigation = Adw.NavigationView()
        self.set_child(self.navigation)
        self.navigation.add(self._main_page(title))

        controller = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", self._pressed)
        controller.connect("key-released", self._released)
        self.add_controller(controller)

    def choose(self, action):
        self.save(action)
        self.close()

    def _main_page(self, title):
        group = Adw.PreferencesGroup()
        group.add(self._choice(_("Default"), DEFAULT))
        group.add(self._link(_("Open an application"), self._apps_page, "app"))
        group.add(self._link(_("Other shortcut"), self._shortcut_page, "key"))
        groups = [group]
        for name, items in PRESETS:
            group = Adw.PreferencesGroup(title=name)
            for label, shortcut in items:
                group.add(self._choice(label, {"type": "key", "keys": shortcut}))
            groups.append(group)
        group = Adw.PreferencesGroup(title=_("Advanced"))
        group.add(self._link(_("Run a command"), self._command_page, "command"))
        groups.append(group)
        return self._page(title, groups)

    def _choice(self, label, action):
        item = row(label)
        item.set_activatable(True)
        if action == self.current:
            item.add_suffix(Gtk.Image(icon_name="object-select-symbolic"))
        item.connect("activated", lambda *_args: self.choose(action))
        return item

    def _link(self, label, build, kind):
        listed = kind == "key" and self.current.get("keys") in LABELS
        item = row(label, action_text(self.current)
                   if kind == self.current["type"] and not listed else "")
        item.set_activatable(True)
        item.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        item.connect("activated", lambda *_args: self.navigation.push(build()))
        return item

    def _page(self, title, groups, top=None):
        content = Adw.PreferencesPage()
        for group in groups:
            content.add(group)
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(Adw.HeaderBar())
        if top:
            view.add_top_bar(top)
        return Adw.NavigationPage(title=title, child=view)

    def _apps_page(self):
        group = Adw.PreferencesGroup()
        rows = []
        for app in applications():
            item = self._choice(app.get_display_name(), {"type": "app", "id": app.get_id()})
            icon = app.get_icon()
            if icon:
                item.add_prefix(Gtk.Image(gicon=icon, pixel_size=32))
            group.add(item)
            rows.append(item)
        search = Gtk.SearchEntry(placeholder_text=_("Search applications"),
                                 margin_start=12, margin_end=12, margin_bottom=6)

        def filter_rows(*_args):
            text = search.get_text().casefold()
            for item in rows:
                item.set_visible(text in item.get_title().casefold())

        search.connect("search-changed", filter_rows)
        return self._page(_("Open an application"), [group], search)

    def _shortcut_page(self):
        self.hint = Gtk.Label(label=_("Press the shortcut you want, or Esc to go back."),
                              wrap=True, justify=Gtk.Justification.CENTER, margin_top=48)
        self.hint.add_css_class("title-4")
        group = Adw.PreferencesGroup()
        group.add(self.hint)
        page = self._page(_("Other shortcut"), [group])
        page.connect("shown", lambda *_args: self._record(True))
        page.connect("hiding", lambda *_args: self._record(False))
        return page

    def _command_page(self):
        entry = Adw.EntryRow(title=_("Command"), show_apply_button=True)
        if self.current["type"] == "command":
            entry.set_text(shlex.join(self.current["argv"]))

        def apply(*_args):
            try:
                argv = shlex.split(entry.get_text())
            except ValueError:
                argv = None
            if argv:
                self.choose({"type": "command", "argv": argv})
            else:
                entry.add_css_class("error")

        entry.connect("apply", apply)
        entry.connect("changed", lambda *_args: entry.remove_css_class("error"))
        group = Adw.PreferencesGroup()
        group.add(entry)
        return self._page(_("Run a command"), [group])

    def _record(self, active):
        if active == (self.capture is not None):
            return
        self.capture = Capture() if active else None
        # Otherwise the desktop acts on combinations such as Super+L before they arrive here.
        native = self.get_native()
        surface = native.get_surface() if native else None
        if isinstance(surface, Gdk.Toplevel):
            if active:
                surface.inhibit_system_shortcuts(None)
            else:
                surface.restore_system_shortcuts()

    def _pressed(self, _controller, keyval, keycode, _state):
        if not self.capture:
            return False
        if keyval == Gdk.KEY_Escape and not self.capture.held:
            self.navigation.pop()
        else:
            self._captured(self.capture.press(keycode - XKB_OFFSET))
        return True

    def _released(self, _controller, _keyval, keycode, _state):
        if self.capture:
            self._captured(self.capture.release(keycode - XKB_OFFSET))

    def _captured(self, shortcut):
        if shortcut:
            self._record(False)
            self.choose({"type": "key", "keys": shortcut})
        elif shortcut == "":
            self.hint.set_label(_("This key cannot be used. Press another one."))
