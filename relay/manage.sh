#!/bin/sh
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin; export PATH
fail() { printf '%s\n' "$*" >&2; exit 1; }
usage() { fail 'usage: manage.sh install [auto|enN] [--pf utunN] [--migrate | --adopt-stale] | remove | events-on | events-off | events-status | events-observe'; }
[ "$(uname -s)" = Darwin ] || fail 'macOS required'
unset CDPATH; cd -- "$(dirname "$0")"  # a relative cd must never resolve through CDPATH
label=local.tailnet-kit.relays
old=local.tailscale-awg-bypass
plist=/Library/LaunchDaemons/$label.plist
bin=/Library/PrivilegedHelperTools/$label.py
pb=/usr/libexec/PlistBuddy
# Language: KIT_LANG=en|ru overrides; otherwise a ru_* locale gets Russian, else English.
# Inline rather than sourced: the privileged helper runs under sudo and the test sandbox
# flattens relay/, so sourcing ../tools/msg.sh would not resolve there. Mirrors tools/msg.sh.
_kit_lang=${KIT_LANG:-}
case "${_kit_lang%%_*}" in
  en|ru) L=${_kit_lang%%_*};;
  *) case "${LC_ALL:-}${LC_MESSAGES:-}${LANG:-}" in *[Rr][Uu]_*) L=ru;; *) L=en;; esac;;
esac
msg() {
  _f=$(eval "printf '%s' \"\${msg_${L}_$1:-\$1}\"")
  shift
  if [ $# -eq 0 ]; then printf '%s\n' "$_f"; return 0; fi
  # shellcheck disable=SC2059
  printf "$_f\n" "$@"
}
# shellcheck disable=SC2034
{
msg_en_migrate_tty='The one-time migration needs a terminal'
msg_ru_migrate_tty='Для разовой миграции нужен терминал'
msg_en_adopt_warning='Automatic adoption (advanced users): matching stale routes may belong to someone else. They may be deleted when the service is removed.'
msg_ru_adopt_warning='Автопринятие (для опытных пользователей): чужие устаревшие маршруты могут быть пересозданы и впоследствии удалены.'
msg_en_managed_note='Only the routes the service creates (recommended)'
msg_ru_managed_note='Только свои маршруты (рекомендовано)'
msg_en_replace='Replace %s with %s? The old plist will be kept. [y/n, default n]: '
msg_ru_replace='Заменить %s на %s? Старый plist будет сохранён. [да/нет, по умолчанию нет]: '
msg_en_not_registered='Service is not registered'
msg_ru_not_registered='Служба не зарегистрирована'
msg_en_user_only='Run observer diagnostics as a regular user without sudo.'
msg_ru_user_only='Запустите диагностику наблюдателя от обычного пользователя без sudo.'
msg_en_no_result='Could not confirm a service start within 120 s'
msg_ru_no_result='Не удалось подтвердить запуск службы за 120 с'
msg_en_svc_exit_retry='Service error: exit %s. After boot or a network change retry the check in 5 minutes: sh kit.sh verify %s'
msg_ru_svc_exit_retry='Ошибка службы: exit %s. После загрузки или смены сети повтори проверку через 5 минут: sh kit.sh verify %s'
msg_en_svc_exit='Service error: exit %s'
msg_ru_svc_exit='Ошибка службы: exit %s'
msg_en_pass_service='[PASS] Service: the last run finished successfully'
msg_ru_pass_service='[PASS] Служба: последний запуск завершился успешно'
msg_en_routes_fail='Relay routes were not confirmed. Check the gateway, other VPNs and the output above.'
msg_ru_routes_fail='Не подтверждены маршруты к реле. Проверь шлюз, другие VPN и вывод выше.'
msg_en_pass_routes='[PASS] Checked paths and source addresses to the relays'
msg_ru_pass_routes='[PASS] Проверены пути и исходящие адреса к реле'
}
job_state() {
  if launchctl print "system/$1" >/dev/null 2>&1; then
    printf loaded
  elif [ "$?" = 113 ]; then
    printf absent
  else
    printf 'Cannot determine launchd status: %s\n' "$1" >&2
    return 1
  fi
}
stop_job() {
  state=$(job_state "$1"); [ -n "$state" ] || return 1
  # Block new applies first, then drain the writer already holding the journal.
  # Keep the marker through bootout and cleanup, including failed install rollback.
  if [ "$1" = "$label" ] && { [ "$cmd" = remove ] || [ "$applied" = 1 ] || [ "$state" = loaded ]; }; then
    touch "$lock/stopping" || return 1
    /usr/bin/python3 -I "$bin" --wait-idle || {
      printf '%s\n' 'Cannot confirm idle route writer; files retained. Inspect the job and retry remove.' >&2
      return 1
    }
  fi
  if [ "$state" = loaded ]; then
    launchctl bootout "system/$1" || return 1
    state=$(job_state "$1"); [ -n "$state" ] || return 1
  fi
  [ "$state" = absent ]
}
present() { [ -e "$1" ] || [ -L "$1" ]; }
cmd=${1:-}; [ $# -gt 0 ] && shift
case $cmd in
 events-status|events-observe)
   [ $# = 0 ] || usage
   # These read-only commands use the checkout, never run it as root.
   user_id=$(id -u) || fail "$(msg user_only)"
   case $user_id in ''|0*|*[!0-9]*) fail "$(msg user_only)";; esac
   exec /usr/bin/python3 -I -B events.py "${cmd#events-}" "$L";;
esac
[ "$(id -u)" = 0 ] || fail 'macOS + sudo required'
case $cmd in
 install)
   dev=auto; tun=''
   case ${1:-} in auto|en*) dev=$1; shift;; esac
   adopt=0
   while [ $# -gt 0 ]; do
     case $1 in
       --pf)
         [ -z "$tun" ] && [ $# -ge 2 ] || usage
         tun=$2; case $tun in utun*) ;; *) usage;; esac
         case ${tun#utun} in ''|*[!0-9]*) usage;; esac
         shift 2;;
       --migrate|--adopt-stale)
        if [ "$adopt" != 0 ]; then usage; fi
        if [ "$1" = --migrate ]; then adopt=ask; else adopt=1; fi
        shift;;
       *) usage;;
     esac
   done
   if [ "$adopt" = ask ] && ! [ -t 0 ]; then fail "$(msg migrate_tty)"; fi
   if [ "$dev" != auto ]; then case ${dev#en} in ''|*[!0-9]*) usage;; esac; fi
   ;;
 remove|events-on|events-off) [ $# = 0 ] || usage;;
 *) usage;;
esac
# Serialize install/remove. A stale lock after power loss requires inspection.
lock=/var/run/$label.manage
applied=0; new=0; pf_owned=0; backup=''; was_loaded=0; migrating=0; mine=0
legacy=/Library/LaunchDaemons/$old.plist
# A signal before the full cleanup trap is armed must not leave the lock behind;
# only a lock this process created may be removed here.
trap '[ "$mine" = 1 ] && rm -rf "$lock"; exit 1' HUP INT TERM
mkdir -m 700 "$lock" || fail "Inspect active/stale lock: $lock"
mine=1
audit() {
  msg="$(date '+%Y-%m-%d %H:%M:%S%z') $*"
  printf '%s\n' "$msg" >&2
  (umask 077; printf '%s\n' "$msg" >> /var/log/local.tailnet-kit.install.log)
}
cleanup() {
  rc=$?; trap - EXIT; trap '' HUP INT TERM; set +e
  safe=1; problem=0
  if [ "$new" = 1 ]; then
    stop_job "$label" || safe=0
    if [ "$safe" = 1 ]; then
      if [ "$pf_owned" = 1 ]; then /sbin/pfctl -a "$label" -f /dev/null || problem=1; fi
      if [ "$applied" = 1 ]; then /usr/bin/python3 -I "$bin" --cleanup-owned || problem=1; fi
      if [ "$problem" = 0 ]; then rm -f "$plist" "$bin" || problem=1; fi
    else
      problem=1
    fi
  fi
  # A retained replacement plist can start at the next boot. Never leave two.
  if [ "$migrating" = 1 ] && [ "$safe:$problem" = 1:0 ]; then
    audit "rollback: restoring $old from $backup" || :
    restored=1
    if ! present "$legacy"; then cp -p "$backup/$old.plist" "$legacy" || restored=0; fi
    if [ "$restored:$was_loaded" = 1:1 ]; then
      previous=$(job_state "$old"); [ -n "$previous" ] || restored=0
      if [ "$previous" = absent ]; then launchctl bootstrap system "$legacy" || restored=0; fi
    fi
    if [ "$restored" = 1 ]; then audit "rollback: restored $old (previous loaded=$was_loaded)" || :; else problem=1; fi
  fi
  rm -f "$lock/job" "$lock/stopping" "$lock/events.py" "$lock/sync.py" "$lock/job.plist"
  rmdir "$lock" || problem=1
  if [ "$problem" = 1 ]; then audit "manual recovery required: backup=$backup; inspect both jobs" || :; rc=1; fi
  exit "$rc"
}
trap cleanup EXIT; trap 'exit 1' HUP INT TERM
# Pin the bytes executed and published by this manager, not a second read of
# the checkout. Refresh with shasum -a 256 relay/events.py on observer edits.
observer_sha=b044988d975aba359173fae25b823f95272f4ba4b7518a55e941cbbc5a61636d
run_observer() {
  for file in events.py sync.py job.plist; do
    if [ "$file" != events.py ] && [ "$1" = disable ]; then continue; fi
    if [ ! -f "$file" ] || [ -L "$file" ]; then fail "Invalid source: $file"; fi
    install -o root -g wheel -m 0644 "$file" "$lock/$file"
  done
  actual=$(env -i PATH=/usr/bin:/bin /usr/bin/shasum -a 256 < "$lock/events.py")
  [ "${actual%% *}" = "$observer_sha" ] || fail 'events.py does not match manage.sh'
  /usr/bin/python3 -I -B "$lock/events.py" "$1" "$L"
}
case $cmd in
 events-on) run_observer enable; exit 0;;
 events-off) run_observer disable; exit 0;;
esac
# Converge only from an unambiguous observer state. Never start, remove or
# replace a relay underneath an orphaned or foreign observer.
observer=local.tailnet-kit.events
observer_state=$(job_state "$observer") || exit 1
if present "/Library/PrivilegedHelperTools/$observer.py" || present "/Library/LaunchDaemons/$observer.plist" || [ "$observer_state" = loaded ]; then
  if [ "$cmd" = remove ]; then
    run_observer disable
  else
    run_observer status
  fi
fi
current=$(job_state "$label") || exit 1
if [ "$cmd" = remove ]; then
  if ! present "$plist" && ! present "$bin" && [ "$current" = absent ]; then exit 0; fi
  [ ! -L "$plist" ] && [ ! -L "$bin" ] && cmp -s sync.py "$bin" &&
    [ "$("$pb" -c 'Print :TailnetKitFormat' "$plist")" = 2 ] || fail 'Unrecognized or partial install; inspect manually'
  stop_job "$label" || fail "Cannot confirm stop: $label; files retained"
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
if [ "$adopt" = 1 ]; then
  msg adopt_warning >&2
  index=5; if [ -n "$tun" ]; then index=7; fi
  "$pb" -c "Add :ProgramArguments:$index string --adopt-stale" "$lock/job"
else
  msg managed_note
fi
check_failed() { printf '[FAIL] %s\n' "$*" >&2; exit 4; }
check_install() {
  # RunAtLoad is asynchronous. Registration alone does not prove a successful run.
  # The default job can spend 3 x 20 seconds in backoff alone.
  tries=120
  while :; do
    status=$(launchctl print "system/$label") || check_failed "$(msg not_registered)"
    code=$(printf '%s\n' "$status" | awk '$1=="last" && $2=="exit" && $3=="code" && $4=="=" && $5~/^[0-9]+$/ {print $5}')
    case $code in
      0) break;;
      '') [ "$tries" -gt 0 ] || check_failed "$(msg no_result)";;
      *)
        if [ "$new" = 0 ]; then
          check_failed "$(msg svc_exit_retry "$code" "$dev")"
        fi
        check_failed "$(msg svc_exit "$code")";;
    esac
    tries=$((tries - 1)); sleep 1
  done
  msg pass_service
  /usr/bin/python3 -I "$bin" --check-routes "$dev" || check_failed "$(msg routes_fail)"
  msg pass_routes
}
previous=$(job_state "$old") || exit 1
if present "$plist" || present "$bin" || [ "$current" = loaded ]; then
  # shellcheck disable=SC2015  # the trailing fail is the intended else-branch
  [ ! -L "$plist" ] && [ ! -L "$bin" ] && cmp -s "$lock/job" "$plist" && cmp -s sync.py "$bin" && [ "$current" = loaded ] || fail 'Different or partial install; inspect before retry'
  if present "$legacy" || [ "$previous" = loaded ]; then fail 'Both installations exist; inspect before replacing either'; fi
  if [ "$adopt" = ask ]; then fail 'Already installed: the one-time --migrate runs only on a fresh install. To migrate, remove first, then install --migrate'; fi
  check_install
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
if present "$legacy" || [ "$previous" = loaded ]; then
  [ -f "$legacy" ] && [ ! -L "$legacy" ] && [ "$("$pb" -c 'Print :Label' "$legacy")" = "$old" ] || fail 'Cannot safely back up legacy job; nothing changed'
  if ! [ -t 0 ]; then audit "cancelled: no terminal for replacement of $old"; exit 1; fi
  printf '%s' "$(msg replace "$old" "$label")" >&2
  # Match install.sh: trim outer spaces/tabs, never accept a partial read.
  read -r reply || reply=''
  case "$reply" in да|Да|дА|ДА|[yY]|[yY][eE][sS]) :;; *) audit "cancelled: kept $old"; exit 1;; esac
  backup=$(mktemp -d "/var/db/$label.backup.XXXXXXXX")
  cp -p "$legacy" "$backup/$old.plist"
  previous=$(job_state "$old") || exit 1
  if [ "$previous" = loaded ]; then was_loaded=1; fi
  audit "confirmed: $old backup=$backup previous_loaded=$was_loaded"
  if [ "$was_loaded" = 1 ]; then stop_job "$old" || fail "Cannot confirm stop: $old"; migrating=1; audit "stopped $old"; fi
  migrating=1  # the legacy job is stopped (or was never loaded): a failure from here must restore it
  rm "$legacy"; audit "removed legacy startup plist; helper and old network rules retained"
fi
new=1
install -o root -g wheel -m 0644 sync.py "$bin"
install -o root -g wheel -m 0644 "$lock/job" "$plist"
applied=1
# Route ownership policies are valid only on --apply, never on the read-only plan.
if [ "$adopt" = 1 ]; then set -- "$@" --adopt-stale; fi
if [ "$adopt" = ask ]; then set -- "$@" --migrate; fi
/usr/bin/python3 -I "$bin" --apply "$@"
launchctl bootstrap system "$plist"
check_install
if [ "$migrating" = 1 ]; then audit "installed and loaded $label; replaced $old; backup=$backup"; fi
new=0; migrating=0
