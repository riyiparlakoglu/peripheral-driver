import json
import os
import tempfile

from . import keys


class ConfigError(Exception):
    pass


def default_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "peripheral-driver", "config.json")


def _check(condition, message):
    if not condition:
        raise ConfigError(message)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _check_action(action):
    _check(isinstance(action, dict), "action must be an object")
    kind = action.get("type")
    if kind == "key":
        _check(isinstance(action.get("keys"), str), "key action needs keys")
        try:
            keys.parse(action["keys"])
        except ValueError as error:
            raise ConfigError(str(error)) from None
    elif kind == "command":
        argv = action.get("argv")
        _check(isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv),
               "command action needs a list of strings in argv")
    elif kind == "app":
        _check(isinstance(action.get("id"), str) and action["id"], "app action needs an id")
    else:
        _check(kind == "default", f"unknown action type: {kind!r}")


def _check_device(settings):
    _check(isinstance(settings, dict), "device settings must be an object")
    for name in ("fn_keys", "wheel_inverted"):
        _check(isinstance(settings.get(name, False), bool), f"{name} must be true or false")
    dpi = settings.get("dpi", 1)
    _check(_is_int(dpi) and 0 < dpi <= 0xFFFF, "dpi out of range")
    smartshift = settings.get("smartshift", {})
    _check(isinstance(smartshift, dict)
           and set(smartshift) <= {"mode", "auto_disengage", "torque"}
           and all(v is None or (_is_int(v) and 0 <= v <= 255) for v in smartshift.values()),
           "invalid smartshift")
    buttons = settings.get("buttons", {})
    _check(isinstance(buttons, dict), "buttons must be an object")
    for action in buttons.values():
        _check_action(action)


def load(path=None):
    """Return {"devices": {key: settings}} with integer button cids."""
    path = path or default_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"devices": {}}
    except (OSError, ValueError) as error:
        raise ConfigError(f"{path}: {error}") from None
    _check(isinstance(data, dict) and isinstance(data.setdefault("devices", {}), dict),
           f"{path}: not a peripheral-driver configuration")
    for settings in data["devices"].values():
        _check_device(settings)
        if "buttons" in settings:
            try:
                settings["buttons"] = {int(c): a for c, a in settings["buttons"].items()}
            except ValueError:
                raise ConfigError(f"{path}: button ids must be numbers") from None
    return data


def save(data, path=None):
    path = path or default_path()
    # Refuses to replace a file it cannot read, so a hand edit is never lost.
    load(path)
    for settings in data.get("devices", {}).values():
        _check_device(settings)
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise
