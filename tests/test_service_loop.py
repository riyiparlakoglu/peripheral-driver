import contextlib
import os
import socket
import time

import pytest
from gi.repository import GLib

from peripheral_driver import config
from peripheral_driver.device import Device
from peripheral_driver.hidpp import Channel
from peripheral_driver.hidraw import HidNode
from peripheral_driver.service import Service

FEATURES = {0x0001: 1, 0x1B04: 2, 0x40A2: 3}


class SocketTransport:
    def __init__(self, sock):
        self.sock = sock

    def write(self, data):
        self.sock.send(data)

    def read(self, timeout):
        self.sock.settimeout(timeout or 0.001)
        try:
            data = self.sock.recv(64)
        except TimeoutError:
            return None
        if not data:
            raise OSError("closed")
        return data

    def exclusive(self):
        return contextlib.nullcontext()

    def fileno(self):
        return self.sock.fileno()

    def close(self):
        self.sock.close()


class Keyboard:
    """The device end of the socket, answering from its own thread."""

    def __init__(self, sock):
        self.sock = sock
        self.writes = []

    def run(self):
        while True:
            try:
                frame = self.sock.recv(64)
            except OSError:
                return
            if not frame:
                return
            feature, function, params = frame[2], frame[3] >> 4, frame[4:]
            if feature == 0:
                reply = bytes((FEATURES.get(int.from_bytes(params[:2], "big"), 0),))
            elif feature == 1 and function == 0:
                reply = bytes((len(FEATURES),))
            elif feature == 1:
                reply = list(FEATURES)[params[0] - 1].to_bytes(2, "big")
            else:
                self.writes.append((feature, function, params[:5]))
                reply = params
            self.sock.send(frame[:4] + reply.ljust(16, b"\0"))

    def buttons(self, *cids):
        data = b"".join(c.to_bytes(2, "big") for c in cids)
        self.sock.send(bytes((0x11, 0xFF, 2, 0)) + data.ljust(16, b"\0"))


class Recorder:
    def __init__(self):
        self.events = []

    def press(self, codes):
        self.events.append(("press", codes))

    def release(self, codes):
        self.events.append(("release", codes))

    def close(self):
        pass


def spin(until, timeout=5):
    context = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while not until() and time.monotonic() < end:
        if not context.iteration(False):
            time.sleep(0.002)
    return until()


@pytest.fixture
def setup(tmp_path):
    import threading

    ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    keyboard = Keyboard(theirs)
    threading.Thread(target=keyboard.run, daemon=True).start()
    path = os.path.join(tmp_path, "peripheral-driver", "config.json")
    nodes = [HidNode("/dev/hidraw99", 5, 0x046D, 0xB342, "K380", "")]
    output = Recorder()
    service = Service(
        config_path=path, find_nodes=lambda: list(nodes),
        open_devices=lambda _: [Device(Channel(SocketTransport(ours)), 0xFF, "k", "K380")],
        keyboard_factory=lambda: output)
    service.start()
    yield service, keyboard, output, path, nodes
    service.stop()
    theirs.close()


def test_saved_settings_reach_the_device_and_buttons_work(setup):
    service, keyboard, output, path, nodes = setup
    config.save({"devices": {"k": {
        "fn_keys": True, "buttons": {"199": {"type": "key", "keys": "ctrl+c"}}}}}, path)
    assert spin(lambda: len(keyboard.writes) >= 2)
    assert (3, 1, bytes(5)) in keyboard.writes
    assert (2, 3, bytes((0, 199, 3, 0, 0))) in keyboard.writes

    keyboard.buttons(199)
    keyboard.buttons()
    assert spin(lambda: len(output.events) == 2)
    assert output.events == [("press", [29, 46]), ("release", [29, 46])]


def test_disconnect_releases_held_key(setup):
    service, keyboard, output, path, nodes = setup
    config.save({"devices": {"k": {
        "buttons": {"199": {"type": "key", "keys": "a"}}}}}, path)
    assert spin(lambda: keyboard.writes)
    keyboard.buttons(199)
    assert spin(lambda: output.events)
    nodes.clear()
    keyboard.sock.shutdown(socket.SHUT_RDWR)
    assert spin(lambda: len(output.events) == 2)
    assert output.events[-1] == ("release", [30])
    assert not service._nodes
