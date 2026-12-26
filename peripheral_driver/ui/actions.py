import shlex

from gi.repository import Gio

from .i18n import _

DEFAULT = {"type": "default"}

# GNOME and common application shortcuts.
PRESETS = (
    (_("Editing"), (
        (_("Copy"), "ctrl+c"),
        (_("Paste"), "ctrl+v"),
        (_("Cut"), "ctrl+x"),
        (_("Undo"), "ctrl+z"),
        (_("Redo"), "ctrl+shift+z"),
        (_("Select all"), "ctrl+a"),
    )),
    (_("Windows"), (
        (_("Show all windows"), "super"),
        (_("Show the desktop"), "super+d"),
        (_("Switch to the last application"), "alt+tab"),
        (_("Close the window"), "alt+f4"),
        (_("Previous workspace"), "super+pageup"),
        (_("Next workspace"), "super+pagedown"),
        (_("Take a screenshot"), "sysrq"),
        (_("Lock the screen"), "super+l"),
    )),
    (_("Browser"), (
        (_("Back"), "alt+left"),
        (_("Forward"), "alt+right"),
        (_("New tab"), "ctrl+t"),
        (_("Close the tab"), "ctrl+w"),
        (_("Reopen the closed tab"), "ctrl+shift+t"),
        (_("Reload"), "f5"),
    )),
    (_("Sound and media"), (
        (_("Volume up"), "volumeup"),
        (_("Volume down"), "volumedown"),
        (_("Mute"), "mute"),
        (_("Mute the microphone"), "micmute"),
        (_("Play or pause"), "playpause"),
        (_("Next track"), "nextsong"),
        (_("Previous track"), "previoussong"),
    )),
)
LABELS = {keys: label for _title, items in PRESETS for label, keys in items}


def applications():
    found = [app for app in Gio.AppInfo.get_all() if app.should_show() and app.get_id()]
    return sorted(found, key=lambda app: app.get_display_name().casefold())


def action_text(action):
    kind = action["type"]
    if kind == "key":
        return LABELS.get(action["keys"]) or "+".join(
            part.capitalize() for part in action["keys"].split("+"))
    if kind == "app":
        name = next((a.get_display_name() for a in Gio.AppInfo.get_all()
                     if a.get_id() == action["id"]), action["id"])
        return _("Open {name}").format(name=name)
    if kind == "command":
        return shlex.join(action["argv"])
    return _("Default")
