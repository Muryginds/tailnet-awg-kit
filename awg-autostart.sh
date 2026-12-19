#!/bin/sh
# tailnet-awg-kit: автозапуск службы AmneziaVPN после загрузки (лечение Error 103, если resetbtm не вариант).
# install/remove — от root (sudo sh awg-autostart.sh install); status — без прав. Ничего кроме своей задачи не трогает.
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
# shellcheck source=tools/msg.sh disable=SC1091
. "$ROOT/tools/msg.sh"
label=local.tailnet-kit.awg-autostart
helper_dir=/Library/PrivilegedHelperTools
launchd_dir=/Library/LaunchDaemons
helper="$helper_dir/$label.sh"
plist="$launchd_dir/$label.plist"
job="$ROOT/relay/awg-autostart-job.sh"
# Catalog variables are looked up by name in msg(); shellcheck cannot see those uses.
# shellcheck disable=SC2034
{
msg_en_usage='Usage: sudo sh awg-autostart.sh install | remove;  sh awg-autostart.sh status'
msg_en_usage_what='The autostart job re-loads the AmneziaVPN service after a reboot when macOS keeps it disallowed (Error 103). It runs as root every 60 seconds and does nothing else.'
msg_en_need_root='Run it as: sudo sh awg-autostart.sh install (or remove)'
msg_en_err_macos='macOS only.'
msg_en_no_job='relay/awg-autostart-job.sh not found next to this script.'
msg_en_installed='Autostart job installed: the AmneziaVPN service is re-loaded within a minute after a reboot.'
msg_en_removed='Autostart job removed. The AmneziaVPN service and its files are not touched.'
msg_en_status_loaded='Autostart job: loaded'
msg_en_status_not_loaded='Autostart job: not loaded'
msg_ru_usage='Использование: sudo sh awg-autostart.sh install | remove;  sh awg-autostart.sh status'
msg_ru_usage_what='Задача автозапуска поднимает службу AmneziaVPN после перезагрузки, если macOS держит её запрещённой (Error 103). Работает от root каждые 60 секунд и больше ничего не делает.'
msg_ru_need_root='Запускай так: sudo sh awg-autostart.sh install (или remove)'
msg_ru_err_macos='Только macOS.'
msg_ru_no_job='relay/awg-autostart-job.sh не найден рядом со скриптом.'
msg_ru_installed='Автозапуск установлен: служба AmneziaVPN поднимается в течение минуты после загрузки.'
msg_ru_removed='Автозапуск удалён. Служба AmneziaVPN и её файлы не тронуты.'
msg_ru_status_loaded='Автозапуск: загружен'
msg_ru_status_not_loaded='Автозапуск: не загружен'
}
usage() { msg usage; msg usage_what; }
[ "$(uname -s)" = Darwin ] || { msg err_macos >&2; exit 1; }
case ${1:-} in
  install)
    [ "$(id -u)" = 0 ] || { msg need_root >&2; exit 1; }
    [ -f "$job" ] || { msg no_job >&2; exit 1; }
    mkdir -p "$helper_dir" "$launchd_dir"
    /usr/bin/install -m 755 -o root -g wheel "$job" "$helper"
    tmp=$launchd_dir/.$label.plist.tmp
    {
      printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">' '<plist version="1.0">' '<dict>'
      printf '%s\n' '<key>Label</key>' "<string>$label</string>"
      printf '%s\n' '<key>ProgramArguments</key>' '<array>' '<string>/bin/sh</string>' "<string>$helper</string>" '</array>'
      printf '%s\n' '<key>RunAtLoad</key>' '<true/>' '<key>StartInterval</key>' '<integer>60</integer>'
      printf '%s\n' '</dict>' '</plist>'
    } >"$tmp"
    /usr/bin/install -m 644 -o root -g wheel "$tmp" "$plist"
    rm -f "$tmp"
    launchctl bootout "system/$label" 2>/dev/null || true  # replaces an older copy of the job
    launchctl bootstrap system "$plist"
    msg installed
    ;;
  remove)
    [ "$(id -u)" = 0 ] || { msg need_root >&2; exit 1; }
    launchctl bootout "system/$label" 2>/dev/null || true
    rm -f "$plist" "$helper"
    msg removed
    ;;
  status)
    if launchctl print "system/$label" >/dev/null 2>&1; then msg status_loaded; else msg status_not_loaded; fi
    ;;
  -h|--help) usage; exit 0;;
  *) usage >&2; exit 2;;
esac
