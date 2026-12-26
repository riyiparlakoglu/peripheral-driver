import gettext
import os

DOMAIN = "peripheral-driver"

_translation = gettext.translation(DOMAIN, os.environ.get("PERIPHERAL_DRIVER_LOCALEDIR"), fallback=True)
_ = _translation.gettext
