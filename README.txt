Peripheral Driver
=================

Pairs and sets up your Logitech keyboard and mouse on Linux.

It can

  - pair a Bluetooth keyboard and keep it paired
  - find and remove leftover pairings of the same keyboard
  - tell why a keyboard does not connect
  - switch the top row between F1-F12 and media keys
  - make buttons copy, paste, switch windows, open applications and more
  - change pointer speed and wheel settings

Written for Ubuntu 24.04. Devices are reached over Bluetooth or a
Logi Bolt receiver. Older Unifying receivers are not supported.


Install

  ./packaging/build-deb.sh
  sudo apt install ./dist/peripheral-driver_0.2.0_all.deb

Start Peripheral Driver from the application menu. The first setting you
change also starts a small service that applies your settings at every login.


Command line

  peripheral-driver list        show devices
  peripheral-driver diagnose    check Bluetooth connections


Permissions

The package lets the logged-in user talk to Logitech devices and create a
virtual keyboard. Any program you run can then do the same, including
reading what is typed on a Logitech Bluetooth keyboard.


Tests

  python3 -m pytest


License: GPL-3.0-or-later. Not affiliated with Logitech.
