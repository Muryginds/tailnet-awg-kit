#!/bin/sh
# Installed (not sourced) by the manager. No user-controlled search path.
set -eu
[ "$#" = 0 ] || exit 2
exec /usr/bin/python3 -I -B /Library/PrivilegedHelperTools/local.tailnet-kit.awg-autostart.py --boot
