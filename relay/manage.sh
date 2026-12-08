#!/bin/sh
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin; export PATH
fail() { printf '%s\n' "$*" >&2; exit 1; }
usage() { fail 'usage: manage.sh install [auto|enN] [--pf utunN] | remove'; }
[ "$(uname -s)" = Darwin ] && [ "$(id -u)" = 0 ] || fail 'macOS + sudo required'
cd "$(dirname "$0")"
label=local.tailnet-kit.relays
old=local.tailscale-awg-bypass
plist=/Library/LaunchDaemons/$label.plist
bin=/Library/PrivilegedHelperTools/$label.py
pb=/usr/libexec/PlistBuddy
loaded() { launchctl print "system/$1" >/dev/null 2>&1; }
present() { [ -e "$1" ] || [ -L "$1" ]; }
cmd=${1:-}; [ $# -gt 0 ] && shift
case $cmd in
 install)
   dev=auto; tun=''
   case ${1:-} in auto|en*) dev=$1; shift;; esac
   if [ $# -gt 0 ]; then
     [ $# = 2 ] && [ "$1" = --pf ] || usage
     tun=$2; case $tun in utun*) ;; *) usage;; esac
     case ${tun#utun} in ''|*[!0-9]*) usage;; esac
   fi
   if [ "$dev" != auto ]; then case ${dev#en} in ''|*[!0-9]*) usage;; esac; fi
   if present "/Library/LaunchDaemons/$old.plist" || loaded "$old"; then fail 'Legacy daemon present; refusing installation'; fi;;
 remove) [ $# = 0 ] || usage;;
 *) usage;;
esac
# Serialize install/remove. A stale lock after power loss requires inspection.
lock=/var/run/$label.manage
mkdir -m 700 "$lock" || fail "Inspect active/stale lock: $lock"
new=0; pf_owned=0
cleanup() {
  rc=$?; trap - EXIT HUP INT TERM
  if [ "$new" = 1 ]; then
    if loaded "$label"; then launchctl bootout "system/$label" || exit 1; fi
    if [ "$pf_owned" = 1 ]; then /sbin/pfctl -a "$label" -f /dev/null || exit 1; fi
    rm -f "$plist" "$bin"
  fi
  rm -f "$lock/job"; rmdir "$lock"; exit "$rc"
}
trap cleanup EXIT; trap 'exit 1' HUP INT TERM
if [ "$cmd" = remove ]; then
  if ! present "$plist" && ! present "$bin" && ! loaded "$label"; then exit 0; fi
  [ ! -L "$plist" ] && [ ! -L "$bin" ] && cmp -s sync.py "$bin" &&
    [ "$("$pb" -c 'Print :TailnetKitFormat' "$plist")" = 1 ] || fail 'Unrecognized or partial install; inspect manually'
  if loaded "$label"; then launchctl bootout "system/$label"; fi
  if [ "$("$pb" -c 'Print :ProgramArguments:5' "$plist" 2>/dev/null || :)" = --pf ]; then
    /sbin/pfctl -a "$label" -f /dev/null
  fi
  rm -f "$plist" "$bin"; exit 0
fi
cp job.plist "$lock/job"
"$pb" -c "Set :ProgramArguments:4 $dev" "$lock/job"
set -- "$dev"
if [ -n "$tun" ]; then
  "$pb" -c 'Add :ProgramArguments:5 string --pf' -c "Add :ProgramArguments:6 string $tun" "$lock/job"
  set -- "$@" --pf "$tun"
fi
if present "$plist" || present "$bin" || loaded "$label"; then
  [ ! -L "$plist" ] && [ ! -L "$bin" ] && cmp -s "$lock/job" "$plist" && cmp -s sync.py "$bin" && loaded "$label" || fail 'Different or partial install; inspect before retry'
  exit 0
fi
/usr/bin/python3 -I sync.py "$@" >/dev/null
if [ -n "$tun" ]; then
  # Do not adopt existing rules, translations, child anchors, or tables.
  for kind in rules nat Tables Anchors; do
    entries=$(/sbin/pfctl -a "$label" -s "$kind") || fail 'Cannot inspect private anchor'
    [ -z "$entries" ] || fail 'Private anchor occupied'
  done
  /sbin/pfctl -sr | grep -Fx "anchor \"$label\" all" >/dev/null || fail 'Dedicated top-level filter hook required'
  pf_owned=1
fi
new=1
install -o root -g wheel -m 0644 sync.py "$bin"
install -o root -g wheel -m 0644 "$lock/job" "$plist"
/usr/bin/python3 -I "$bin" --apply "$@"
launchctl bootstrap system "$plist"
new=0
