#!/bin/sh
set -eu
[ "$(uname -s)" = Darwin ] && [ "$(id -u)" = 0 ] || { printf 'macOS + sudo required\n'; exit 1; }
label=local.tailnet-kit.relays
plist=/Library/LaunchDaemons/$label.plist
bin=/Library/PrivilegedHelperTools/$label.py
cd "$(dirname "$0")"
case ${1:-} in
 install)
   dev=${2:?specify physical interface}; case $dev in en*) ;; *) exit 2;; esac
   [ ! -e /Library/LaunchDaemons/local.tailscale-awg-bypass.plist ] || { printf 'Old daemon installed: refusing parallel installation.\n'; exit 1; }
   [ ! -e "$plist" ] && [ ! -e "$bin" ] || { printf 'Already installed or partial installation; inspect before retry.\n'; exit 1; }
   /usr/bin/python3 -I sync.py "$dev"
   /usr/bin/install -o root -g wheel -m 0644 sync.py "$bin"
   /usr/bin/install -o root -g wheel -m 0644 job.plist "$plist"
   /usr/libexec/PlistBuddy -c "Set :ProgramArguments:4 $dev" "$plist"
   /bin/launchctl bootstrap system "$plist";;
 remove)
   if /bin/launchctl print "system/$label" >/dev/null 2>&1; then /bin/launchctl bootout "system/$label"; fi
   /bin/rm -f "$plist" "$bin";;
 *) exit 2;;
esac
