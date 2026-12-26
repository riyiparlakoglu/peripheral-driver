import re
from dataclasses import dataclass

from ..hidraw import LOGITECH

BLUETOOTH_BUS = 5
INPUT_ICONS = ("input-keyboard", "input-mouse", "input-tablet")


@dataclass
class HidInfo:
    node: object
    device: object
    battery: object = None


@dataclass
class Entry:
    id: str
    name: str
    kind: str
    connected: bool
    battery: object = None
    bt: object = None
    device: object = None


def is_logitech(bt):
    return bool(re.search(rf"v{LOGITECH:04x}p", bt.modalias, re.IGNORECASE))


def pairable(bt):
    # A paired device that is discoverable but not connected has lost its side of the pairing.
    return (not (bt.paired and bt.connected) and bt.rssi is not None
            and (bt.icon in INPUT_ICONS or is_logitech(bt)))


def same_model(a, b):
    def product(bt):
        match = re.search(r"v[0-9a-f]{4}p[0-9a-f]{4}", bt.modalias, re.IGNORECASE)
        return match.group().lower() if match else None

    return a.name == b.name and (product(a) is None or product(b) is None
                                 or product(a) == product(b))


def find_again(old, devices):
    """The freshly discovered record of a forgotten device, or None if unsure."""
    found = [d for d in devices if not d.paired and d.rssi is not None]
    for device in found:
        if device.address == old.address:
            return device
    named = [d for d in found if same_model(old, d)]
    return named[0] if len(named) == 1 else None


def _kind(icon):
    return {"input-keyboard": "keyboard", "input-mouse": "mouse"}.get(icon, "other")


def merge(bt_devices, hid, added=()):
    """One entry per physical device. `added` holds addresses paired through the app."""
    entries = []
    used = set()
    for bt in bt_devices:
        listed = bt.address in added or is_logitech(bt)
        # A record that was only discovered does not belong to the list yet.
        if not listed or (not bt.paired and not bt.connected and bt.rssi is not None):
            continue
        match = next((h for h in hid if h.node.bus == BLUETOOTH_BUS
                      and h.node.uniq.upper() == bt.address.upper()), None)
        if match:
            used.add(id(match))
        entries.append(Entry(
            id=bt.path,
            name=bt.name or bt.address,
            kind=match.device.kind if match else _kind(bt.icon),
            connected=bt.connected,
            battery=match.battery if match and bt.connected else None,
            bt=bt,
            device=match.device if match else None))
    for item in hid:
        if id(item) not in used:
            device = item.device
            entries.append(Entry(
                id=device.key, name=device.name or item.node.name, kind=device.kind,
                connected=device.online, battery=item.battery, device=device))
    return sorted(entries, key=lambda e: (not e.connected, e.name.lower(), e.id))
