import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.path[:0] = [os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                os.path.dirname(os.path.abspath(__file__))]

from fakes import FakeBluez, fake_devices  # noqa: E402

from peripheral_driver import __version__, cli  # noqa: E402


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    bluez = FakeBluez()
    devices = fake_devices()
    with mock.patch.object(cli, "_bluez", lambda: bluez), \
            mock.patch.object(cli, "_added", set), \
            mock.patch("peripheral_driver.hidraw.find_nodes", devices.find_nodes), \
            mock.patch("peripheral_driver.device.open_devices", devices.open_devices), \
            mock.patch("peripheral_driver.ui.backend.accessible", lambda path: True), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), bluez


class CliTest(unittest.TestCase):
    def test_list(self):
        code, out, bluez = run("list")
        self.assertEqual(code, 0)
        self.assertIn("MX Keys", out)
        self.assertEqual(bluez.calls, [])

    def test_diagnose_only_reads(self):
        code, out, bluez = run("diagnose")
        self.assertEqual(code, 0)
        self.assertIn("Keyboard K380", out)
        self.assertEqual(bluez.calls, [])

    def test_version(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(["--version"])
        self.assertIn(__version__, out.getvalue())


if __name__ == "__main__":
    unittest.main()
