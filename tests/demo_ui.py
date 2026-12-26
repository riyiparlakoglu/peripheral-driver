#!/usr/bin/env python3
"""Open the interface with fake devices: python3 tests/demo_ui.py [--lang tr]"""
import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.dirname(os.path.abspath(__file__))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", choices=("en", "tr"), default="en")
    parser.add_argument("--port", type=int, default=8097)
    parser.add_argument("--display", type=int, default=17)
    args = parser.parse_args()

    work = tempfile.mkdtemp(prefix="peripheral-driver-demo-")
    messages = os.path.join(work, args.lang, "LC_MESSAGES")
    os.makedirs(messages)
    if args.lang == "tr":
        subprocess.run(["msgfmt", "-o", os.path.join(messages, "peripheral-driver.mo"),
                        os.path.join(ROOT, "po", "tr.po")], check=True)
    os.environ.update(PERIPHERAL_DRIVER_LOCALEDIR=work, LANGUAGE=args.lang)

    from fakes import FakeBluez, FakeService, fake_devices, start_broadway
    server = start_broadway(args.display, args.port)
    try:
        from gi.repository import Gio, GLib

        from peripheral_driver.ui.app import Application
        from peripheral_driver.ui.window import Window

        def factory(application):
            return Window(FakeBluez(), fake_devices(), FakeService(),
                          os.path.join(work, "config.json"), application=application)

        application = Application(factory, "io.github.riyiparlakoglu.Demo",
                                  Gio.ApplicationFlags.NON_UNIQUE)
        for number in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, number,
                                 lambda: application.quit() or False)
        print(f"http://127.0.0.1:{args.port}  (demo pid {os.getpid()}, "
              f"broadway pid {server.pid})", flush=True)
        application.run([])
    finally:
        server.terminate()
        server.wait(5)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
