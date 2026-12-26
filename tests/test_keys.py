import re

import pytest

from peripheral_driver import keys

HEADER = "/usr/include/linux/input-event-codes.h"
MACROS = {
    "ctrl": "LEFTCTRL", "shift": "LEFTSHIFT", "alt": "LEFTALT", "altgr": "RIGHTALT",
    "super": "LEFTMETA", "rightsuper": "RIGHTMETA", "menu": "COMPOSE",
}


def test_codes_match_kernel_header():
    with open(HEADER, encoding="utf-8") as f:
        header = dict(re.findall(r"#define KEY_(\w+)\s+(\d+)\b", f.read()))
    for name, code in keys.CODES.items():
        assert int(header[MACROS.get(name, name.upper())]) == code, name


def test_parse_and_format():
    assert keys.parse("Ctrl + Shift+t") == [29, 42, 20]
    assert keys.parse("control+meta") == [29, 125]
    assert keys.format_keys([29, 42, 20]) == "ctrl+shift+t"


@pytest.mark.parametrize("text", ["", "ctrl+", "ctrl+nope"])
def test_parse_rejects(text):
    with pytest.raises(ValueError):
        keys.parse(text)
