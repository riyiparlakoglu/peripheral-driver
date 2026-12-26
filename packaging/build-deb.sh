#!/bin/sh
# Builds dist/peripheral-driver_VERSION_all.deb. Needs dpkg-deb and msgfmt.
set -eu
umask 022

cd "$(dirname "$0")/.."
id=io.github.riyiparlakoglu.PeripheralDriver
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' peripheral_driver/__init__.py)
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
chmod 755 "$root"

lib=$root/usr/lib/python3/dist-packages/peripheral_driver
install -d "$lib/ui"
install -m 644 peripheral_driver/*.py "$lib"
install -m 644 peripheral_driver/ui/*.py "$lib/ui"

install -d "$root/usr/bin"
cat > "$root/usr/bin/peripheral-driver" <<'EOF'
#!/usr/bin/python3
import sys

from peripheral_driver.cli import main

sys.exit(main())
EOF
chmod 755 "$root/usr/bin/peripheral-driver"

install -Dm 644 data/70-peripheral-driver.rules "$root/usr/lib/udev/rules.d/70-peripheral-driver.rules"
install -Dm 644 data/peripheral-driver.service "$root/usr/lib/systemd/user/peripheral-driver.service"
install -Dm 644 "data/$id.desktop" "$root/usr/share/applications/$id.desktop"
install -Dm 644 "data/$id.metainfo.xml" "$root/usr/share/metainfo/$id.metainfo.xml"
install -Dm 644 "data/$id.svg" "$root/usr/share/icons/hicolor/scalable/apps/$id.svg"
install -Dm 644 README.txt "$root/usr/share/doc/peripheral-driver/README.txt"
printf 'License: GPL-3.0-or-later\nFull text: /usr/share/common-licenses/GPL-3\n' \
    > "$root/usr/share/doc/peripheral-driver/copyright"

for po in po/*.po; do
    lang=$(basename "$po" .po)
    install -d "$root/usr/share/locale/$lang/LC_MESSAGES"
    msgfmt -o "$root/usr/share/locale/$lang/LC_MESSAGES/peripheral-driver.mo" "$po"
done

install -d "$root/DEBIAN"
cat > "$root/DEBIAN/control" <<EOF
Package: peripheral-driver
Version: $version
Architecture: all
Maintainer: $(git config user.name) <$(git config user.email)>
Section: utils
Priority: optional
Depends: python3 (>= 3.12), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.5), bluez, udev
Description: Pair and set up your Logitech keyboard and mouse
 Pairs Bluetooth keyboards, removes leftover pairings and changes button
 actions, function keys and pointer speed.
EOF
cat > "$root/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
    py3compile -p peripheral-driver || true
    udevadm control --reload || true
    udevadm trigger --subsystem-match=hidraw || true
    udevadm trigger --subsystem-match=misc --sysname-match=uinput || true
    # $2 is the version being replaced, empty on a first install.
    if [ -n "$2" ]; then
        for dir in /run/user/[0-9]*; do
            user=${dir##*/}@
            systemctl --user --machine="$user" daemon-reload || true
            systemctl --user --machine="$user" try-restart peripheral-driver.service || true
        done
    fi
fi
EOF
cat > "$root/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = remove ]; then
    for dir in /run/user/[0-9]*; do
        systemctl --user --machine="${dir##*/}@" stop peripheral-driver.service || true
    done
fi
py3clean -p peripheral-driver || true
EOF
chmod 755 "$root/DEBIAN/postinst" "$root/DEBIAN/prerm"

mkdir -p dist
dpkg-deb --root-owner-group --build "$root" "dist/peripheral-driver_${version}_all.deb"
