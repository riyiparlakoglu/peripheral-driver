import logging
import os
import queue
import subprocess
import threading

from gi.repository import GLib

from ..hidpp import DeviceUnreachable, NodeGone
from .model import HidInfo

log = logging.getLogger(__name__)

SERVICE = "peripheral-driver.service"


class Worker:
    """The only thread that touches HID++ channels."""

    def __init__(self):
        self._jobs = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def submit(self, function, callback=None):
        self._jobs.put((function, callback))

    def _run(self):
        while True:
            function, callback = self._jobs.get()
            result = error = None
            try:
                result = function()
            except Exception as caught:
                log.warning("device request failed: %s", caught)
                error = caught
            if callback:
                GLib.idle_add(_deliver, callback, result, error)


def _deliver(callback, result, error):
    callback(result, error)
    return False


def accessible(path):
    return os.access(path, os.R_OK | os.W_OK)


class Devices:
    """Keeps HID++ devices open between refreshes. Call only from the worker."""

    def __init__(self, find_nodes, open_devices, access=accessible):
        self.find_nodes = find_nodes
        self.open_devices = open_devices
        self.access = access
        self._open = {}

    def scan(self):
        """Returns (list[HidInfo], denied)."""
        nodes = self.find_nodes()
        denied = any(not self.access(node.path) for node in nodes)
        for node in [n for n in self._open if n not in nodes]:
            self._close(node)
        result = []
        for node in nodes:
            devices = self._open.get(node)
            if devices is None:
                if not self.access(node.path):
                    continue
                devices = self.open_devices([node])
                if devices:
                    self._open[node] = devices
            try:
                result += [HidInfo(node, device, _battery(device)) for device in devices]
            except NodeGone:
                # Unplugged and replugged under the same name; the next scan opens it again.
                self._close(node)
        return result, denied

    def _close(self, node):
        for channel in {d.channel for d in self._open.pop(node, [])}:
            channel.close()


def _battery(device):
    try:
        if device.online or device.refresh():
            return device.battery()
    except NodeGone:
        raise
    except DeviceUnreachable:
        device.online = False
    except Exception as error:
        log.info("no battery from %s: %s", device.key, error)
    return None


def read_settings(device):
    """Everything the device page shows; None if the device does not answer."""
    if not device.refresh():
        return None
    result = {}
    readers = {"fn_keys": device.fn_keys, "dpi": device.dpi, "dpi_choices": device.dpi_choices,
               "smartshift": device.smartshift, "wheel_inverted": device.wheel_inverted,
               "controls": device.controls}
    for name, read in readers.items():
        try:
            result[name] = read()
        except Exception as error:
            log.warning("cannot read %s: %s", name, error)
            result[name] = None
    return result


class Service:
    def is_active(self):
        return self._run("is-active", "--quiet")

    def start(self):
        return self._run("enable", "--now")

    def _run(self, *args):
        try:
            return subprocess.run(["systemctl", "--user", *args, SERVICE], capture_output=True,
                                  timeout=20).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
