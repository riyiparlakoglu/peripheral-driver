import argparse
import sys

from . import __version__
from .ui.i18n import _


def _list(bluez, nodes, open_devices, access, added):
    from .ui.backend import Devices
    from .ui.model import merge
    from .ui.names import battery_text

    hid, denied = Devices(nodes, open_devices, access).scan()
    for entry in merge(bluez.devices() if bluez else [], hid, added):
        state = _("Connected") if entry.connected else _("Not connected")
        print("  ".join(filter(None, (entry.name, state, battery_text(entry.battery)))))
    if denied:
        print(_("Some settings are hidden because this account has no permission to access "
                "the device."), file=sys.stderr)


def _diagnose(bluez, added):
    from .bluez import diagnose
    from .ui.model import merge
    from .ui.names import FINDINGS

    if bluez is None:
        print(_("The Bluetooth service is not running."))
        return 1
    devices = bluez.devices()
    adapter = bluez.adapter_state()
    entries = merge(devices, [], added)
    if not entries:
        print(_("No Logitech Bluetooth devices found."))
    for entry in entries:
        print(entry.name)
        findings = diagnose(entry.bt, adapter, devices)
        for finding in findings:
            print("  " + FINDINGS[finding.id][0])
        if not findings:
            print("  " + _("No problems found."))
    return 0


def _bluez():
    from gi.repository import GLib

    from .bluez import Bluez
    try:
        return Bluez()
    except GLib.Error:
        return None


def _added():
    from . import config
    try:
        return set(config.load().get("added", []))
    except config.ConfigError as error:
        print(error, file=sys.stderr)
        return set()


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="peripheral-driver", description=_("Set up your Logitech keyboard and mouse."))
    parser.add_argument("--version", action="version", version=f"peripheral-driver {__version__}")
    parser.add_argument("command", nargs="?", choices=("list", "diagnose", "service"),
                        help=_("list devices, check Bluetooth problems or run the service"))
    command = parser.parse_args(argv).command

    if command is None:
        from .ui.app import main as app_main
        return app_main()
    if command == "service":
        from .service import run
        return run()
    if command == "diagnose":
        return _diagnose(_bluez(), _added())
    from .device import open_devices
    from .hidraw import find_nodes
    from .ui.backend import accessible
    _list(_bluez(), find_nodes, open_devices, accessible, _added())
    return 0
