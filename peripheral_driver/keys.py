def _row(first, names):
    return {name: code for code, name in enumerate(names.split(), first)}


CODES = {
    **_row(1, "esc 1 2 3 4 5 6 7 8 9 0 minus equal backspace tab q w e r t y u i o p "
              "leftbrace rightbrace enter ctrl a s d f g h j k l semicolon apostrophe grave "
              "shift backslash z x c v b n m comma dot slash rightshift kpasterisk alt space "
              "capslock f1 f2 f3 f4 f5 f6 f7 f8 f9 f10 numlock scrolllock"),
    **_row(86, "102nd f11 f12"),
    **_row(97, "rightctrl"),
    **_row(99, "sysrq altgr"),
    **_row(102, "home up pageup left right end down pagedown insert delete"),
    **_row(113, "mute volumedown volumeup"),
    "pause": 119,
    "super": 125,
    "rightsuper": 126,
    "menu": 127,
    "calc": 140,
    "sleep": 142,
    "mail": 155,
    "bookmarks": 156,
    "computer": 157,
    "back": 158,
    "forward": 159,
    "nextsong": 163,
    "playpause": 164,
    "previoussong": 165,
    "stopcd": 166,
    "homepage": 172,
    "refresh": 173,
    **_row(183, "f13 f14 f15 f16 f17 f18 f19 f20 f21 f22 f23 f24"),
    "search": 217,
    "brightnessdown": 224,
    "brightnessup": 225,
    "micmute": 248,
}

ALIASES = {
    "control": "ctrl", "leftctrl": "ctrl", "leftshift": "shift", "leftalt": "alt",
    "meta": "super", "win": "super", "escape": "esc", "return": "enter", "del": "delete",
    "ins": "insert", "pgup": "pageup", "pgdn": "pagedown", "print": "sysrq",
}

NAMES = {code: name for name, code in CODES.items()}


def parse(text):
    codes = []
    for part in text.split("+"):
        name = part.strip().lower()
        name = ALIASES.get(name, name)
        if name not in CODES:
            raise ValueError(f"unknown key: {part.strip()!r}")
        if CODES[name] not in codes:
            codes.append(CODES[name])
    return codes


def format_keys(codes):
    try:
        return "+".join(NAMES[code] for code in codes)
    except KeyError as error:
        raise ValueError(f"unknown key code: {error.args[0]}") from None
