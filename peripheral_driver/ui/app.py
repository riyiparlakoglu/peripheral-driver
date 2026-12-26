from gi.repository import Adw, Gio

APP_ID = "io.github.riyiparlakoglu.PeripheralDriver"


def create_window(application):
    from ..bluez import Bluez
    from ..device import open_devices
    from ..hidraw import find_nodes
    from .backend import Devices, Service
    from .window import Window

    return Window(Bluez(), Devices(find_nodes, open_devices), Service(), application=application)


class Application(Adw.Application):
    def __init__(self, factory=create_window, application_id=APP_ID,
                 flags=Gio.ApplicationFlags.DEFAULT_FLAGS):
        super().__init__(application_id=application_id, flags=flags)
        self.factory = factory

    def do_activate(self):
        window = self.get_active_window() or self.factory(self)
        window.present()


def main():
    return Application().run([])
