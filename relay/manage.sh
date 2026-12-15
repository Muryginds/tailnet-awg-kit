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
   ;;
 remove) [ $# = 0 ] || usage;;
 *) usage;;
esac
# Serialize install/remove. A stale lock after power loss requires inspection.
lock=/var/run/$label.manage
mkdir -m 700 "$lock" || fail "Inspect active/stale lock: $lock"
applied=0; new=0; pf_owned=0; backup=''; was_loaded=0; migrating=0
legacy=/Library/LaunchDaemons/$old.plist
audit() {
  msg="$(date '+%Y-%m-%d %H:%M:%S%z') $*"
  printf '%s\n' "$msg" >&2
  (umask 077; printf '%s\n' "$msg" >> /var/log/local.tailnet-kit.install.log)
}
cleanup() {
  rc=$?; trap - EXIT; trap '' HUP INT TERM; set +e
  safe=1; problem=0
  if [ "$new" = 1 ]; then
    if loaded "$label"; then launchctl bootout "system/$label" || safe=0; fi
    if loaded "$label"; then safe=0; fi
    if [ "$safe" = 1 ]; then
      if [ "$pf_owned" = 1 ]; then /sbin/pfctl -a "$label" -f /dev/null || problem=1; fi
      if [ "$applied" = 1 ]; then /usr/bin/python3 -I "$bin" --cleanup-owned || problem=1; fi
      if [ "$problem" = 0 ]; then rm -f "$plist" "$bin" || problem=1; fi
    else
      problem=1
    fi
  fi
  if [ "$migrating" = 1 ] && [ "$safe" = 1 ]; then
    audit "rollback: restoring $old from $backup" || :
    restored=1
    if ! present "$legacy"; then cp -p "$backup/$old.plist" "$legacy" || restored=0; fi
    if [ "$restored:$was_loaded" = 1:1 ] && ! loaded "$old"; then launchctl bootstrap system "$legacy" || restored=0; fi
    if [ "$restored" = 1 ]; then audit "rollback: restored $old (previous loaded=$was_loaded)" || :; else problem=1; fi
  fi
  rm -f "$lock/job"; rmdir "$lock" || problem=1
  if [ "$problem" = 1 ]; then audit "manual recovery required: backup=$backup; inspect both jobs" || :; rc=1; fi
  exit "$rc"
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
  /usr/bin/python3 -I "$bin" --cleanup-owned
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
  # shellcheck disable=SC2015  # the trailing fail is the intended else-branch
  [ ! -L "$plist" ] && [ ! -L "$bin" ] && cmp -s "$lock/job" "$plist" && cmp -s sync.py "$bin" && loaded "$label" || fail 'Different or partial install; inspect before retry'
  if present "$legacy" || loaded "$old"; then fail 'Both installations exist; inspect before replacing either'; fi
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
if present "$legacy" || loaded "$old"; then
  [ -f "$legacy" ] && [ ! -L "$legacy" ] && [ "$("$pb" -c 'Print :Label' "$legacy")" = "$old" ] || fail 'Cannot safely back up legacy job; nothing changed'
  if ! [ -t 0 ]; then audit "cancelled: no terminal for replacement of $old"; exit 1; fi
  printf 'Заменить %s на %s? Старый plist будет сохранён. [да/нет, по умолчанию нет]: ' "$old" "$label" >&2
  reply=''; IFS= read -r reply || reply=''
  case "$reply" in да|Да|yes|YES|y|Y) :;; *) audit "cancelled: kept $old"; exit 1;; esac
  backup=$(mktemp -d "/var/db/$label.backup.XXXXXXXX")
  cp -p "$legacy" "$backup/$old.plist"
  loaded "$old" && was_loaded=1
  audit "confirmed: $old backup=$backup previous_loaded=$was_loaded"
  migrating=1
  if [ "$was_loaded" = 1 ]; then launchctl bootout "system/$old"; audit "stopped $old"; fi
  rm "$legacy"; audit "removed legacy startup plist; helper and old network rules retained"
fi
new=1
install -o root -g wheel -m 0644 sync.py "$bin"
install -o root -g wheel -m 0644 "$lock/job" "$plist"
applied=1
/usr/bin/python3 -I "$bin" --apply "$@"
launchctl bootstrap system "$plist"
loaded "$label" || fail "New job not registered"
if [ "$migrating" = 1 ]; then audit "installed and loaded $label; replaced $old; backup=$backup"; fi
new=0; migrating=0
