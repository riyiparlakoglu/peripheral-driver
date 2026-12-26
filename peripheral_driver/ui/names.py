from .i18n import _

# finding id -> (title, button label)
FINDINGS = {
    "no-adapter": (_("This computer has no Bluetooth adapter."), None),
    "adapter-off": (_("Bluetooth is turned off."), _("Turn On")),
    "blocked": (_("This device is blocked."), _("Unblock")),
    "not-paired": (_("This device is not paired."), _("Pair")),
    "not-bonded": (_("The pairing was not saved and may be lost after a restart."), _("Repair")),
    "not-trusted": (_("The device may not reconnect on its own."), _("Allow")),
    "duplicate": (_("There are old records of this device."), _("Remove")),
    "out-of-range": (_("The device is off, asleep or out of range."), _("Connect")),
}

ERRORS = {
    "auth-failed": _("The code was not accepted."),
    "cancelled": _("Pairing was cancelled."),
    "rejected": _("Pairing was rejected."),
    "timeout": _("The device did not answer in time."),
    "connect-failed": _("The connection failed."),
    "out-of-range": _("The device did not respond. Wake it with a key press. If that does not "
                      "help, put it into pairing mode and use Add Device."),
    "busy": _("Bluetooth is busy. Try again."),
    "adapter-off": _("Bluetooth is turned off."),
    "no-adapter": _("This computer has no Bluetooth adapter."),
    "device-lost": _("The device disappeared. Put it into pairing mode again."),
    "bluez-unavailable": _("The Bluetooth service is not running."),
    "not-found": _("The device was not found. Check that it is in pairing mode."),
    "failed": _("The operation failed."),
}

CONTROLS = {
    0x0001: _("Volume up key"),
    0x0002: _("Volume down key"),
    0x0003: _("Mute key"),
    0x0004: _("Play or pause key"),
    0x0005: _("Next track key"),
    0x0006: _("Previous track key"),
    0x0050: _("Left button"),
    0x0051: _("Right button"),
    0x0052: _("Middle button"),
    0x0053: _("Back button"),
    0x0056: _("Forward button"),
    0x00C3: _("Thumb button"),
    0x00C4: _("Wheel mode button"),
    0x00C7: _("Brightness down key"),
    0x00C8: _("Brightness up key"),
    0x00D1: _("Device 1 key"),
    0x00D2: _("Device 2 key"),
    0x00D3: _("Device 3 key"),
    0x00E4: _("Previous track key"),
    0x00E5: _("Play or pause key"),
    0x00E6: _("Next track key"),
    0x00E7: _("Mute key"),
    0x00E8: _("Volume down key"),
    0x00E9: _("Volume up key"),
}


def error_text(ident):
    return ERRORS.get(ident, ERRORS["failed"])


def is_named(control):
    return control.cid in CONTROLS or control.position > 0


def control_name(control):
    name = CONTROLS.get(control.cid)
    if control.position:
        key = f"F{control.position}"
        return f"{key} · {name}" if name else _("{key} key").format(key=key)
    return name or _("Key {number}").format(number=control.cid)


def battery_text(battery):
    if battery is None:
        return ""
    if battery.charging:
        return _("Battery {percent}%, charging").format(percent=battery.percent)
    return _("Battery {percent}%").format(percent=battery.percent)
