#!/bin/sh
# tailnet-awg-kit: удаление. Сверяет план для hosts, снимает автозапуск kit, подтверждённую запись hosts и службу маршрутов.
# Ничего не делает без подтверждения системы: --dry-run только печатает план. Скрипт не запускается от root.
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
# shellcheck source=tools/msg.sh disable=SC1091
. "$ROOT/tools/msg.sh"
# Catalog variables are looked up by name in msg(); shellcheck cannot see those uses.
# shellcheck disable=SC2034
{
msg_en_usage='Usage: sh uninstall.sh [--dry-run]'
msg_en_usage_dry='  --dry-run   print what would be removed from the hosts file and the service command; change nothing'
msg_en_usage_what='Removes the optional kit job, the verified hosts entry, then the optional network observer, the relay service and its routes.'
msg_en_no_sudo='Run it without sudo: the script asks for the administrator password itself.'
msg_en_err_macos='macOS only.'
msg_en_err_hosts_missing='Hosts file not found: %s'
msg_en_err_symlink='%s is a symlink: edit it manually. Nothing was changed.'
msg_en_err_manage_missing='relay/manage.sh not found next to this script: %s'
msg_en_nothing='Nothing to remove in %s.'
msg_en_would_remove='Would remove from %s:'
msg_en_would_run='Would run: sudo KIT_LANG=%s sh relay/manage.sh remove'
msg_en_observer='The relay manager also removes the optional network observer if installed.'
msg_en_would_run_autostart='Would run: sudo KIT_LANG=%s sh awg-autostart.sh remove'
msg_en_autostart_absent='The autostart job is already absent.'
msg_en_autostart_unknown='The autostart state is not confirmed; removal would run: sudo KIT_LANG=%s sh awg-autostart.sh remove'
msg_en_autostart_failed='Could not remove the autostart job; the relay route service is not touched. Retry: sudo KIT_LANG=%s sh awg-autostart.sh remove'
msg_en_removing='Removing the marked lines from %s (sudo).'
msg_en_removed='Removed %s line(s) from %s.'
msg_en_err_verify='Cannot safely remove the entry in %s. Inspect the marker and local.conf manually.'
msg_en_next='Next: the relay route service and its routes are removed (sudo).'
msg_ru_usage='Использование: sh uninstall.sh [--dry-run]'
msg_ru_usage_dry='  --dry-run   показать, что будет убрано из файла hosts и какая команда службы выполнится; ничего не менять'
msg_ru_usage_what='Убирает автозапуск kit, проверенную запись в hosts, затем наблюдатель сети (если установлен), службу обходных маршрутов и её маршруты.'
msg_ru_no_sudo='Запускай без sudo: скрипт сам попросит пароль администратора там, где нужно.'
msg_ru_err_macos='Только macOS.'
msg_ru_err_hosts_missing='Файл hosts не найден: %s'
msg_ru_err_symlink='%s — символическая ссылка: правь его вручную. Ничего не изменено.'
msg_ru_err_manage_missing='relay/manage.sh не найден рядом со скриптом: %s'
msg_ru_nothing='В %s нечего удалять.'
msg_ru_would_remove='БУДЕТ: убрать из %s:'
msg_ru_would_run='БУДЕТ: sudo KIT_LANG=%s sh relay/manage.sh remove'
msg_ru_observer='Менеджер службы также удаляет наблюдатель сети, если он установлен.'
msg_ru_would_run_autostart='БУДЕТ: sudo KIT_LANG=%s sh awg-autostart.sh remove'
msg_ru_autostart_absent='Автозапуск уже отсутствует.'
msg_ru_autostart_unknown='Состояние автозапуска не подтверждено; при удалении будет выполнено: sudo KIT_LANG=%s sh awg-autostart.sh remove'
msg_ru_autostart_failed='Не удалось удалить автозапуск; служба обходных маршрутов не тронута. Повтори: sudo KIT_LANG=%s sh awg-autostart.sh remove'
msg_ru_removing='Убираю помеченные строки из %s (sudo).'
msg_ru_removed='Убрано строк: %s (файл %s).'
msg_ru_err_verify='Не удалось безопасно удалить запись из %s. Проверь маркер и local.conf вручную.'
msg_ru_next='Дальше: удаляются служба обходных маршрутов и её маршруты (sudo).'
}
usage() { msg usage; msg usage_dry; msg usage_what; }
[ "$(uname -s)" = Darwin ] || { msg err_macos >&2; exit 1; }
[ "$(id -u)" != 0 ] || { msg no_sudo >&2; exit 1; }
dry=0
case ${1:-} in
  '') :;;
  --dry-run) dry=1;;
  -h|--help) usage; exit 0;;
  *) usage >&2; exit 2;;
esac
[ $# -le 1 ] || { usage >&2; exit 2; }
hosts=/etc/hosts
manage=$ROOT/relay/manage.sh
if [ "${KIT_TEST:-}" = 1 ]; then
  hosts=${KIT_HOSTS_FILE:?}
  manage=${KIT_MANAGE:?}
fi
conf=${KIT_CONF_DIR:-$ROOT}/local.conf
[ -f "$hosts" ] || { msg err_hosts_missing "$hosts" >&2; exit 1; }
[ -L "$hosts" ] && { msg err_symlink "$hosts" >&2; exit 1; }
[ -f "$manage" ] || { msg err_manage_missing "$manage" >&2; exit 1; }
# Preview never creates a sibling of /etc/hosts or requests elevation.
plan=$(/usr/bin/python3 -I "$ROOT/config.py" unpin-plan "$hosts" "$conf" "$dry") || {
  msg err_verify "$hosts" >&2; exit 4
}
# Validate the hosts plan first, but preserve it if the optional job cannot be removed.
[ -f "$ROOT/awg-autostart.sh" ] || { msg autostart_failed "$KIT_LANG_CODE" >&2; exit 4; }
if [ "$dry" = 1 ]; then
  if sh "$ROOT/awg-autostart.sh" check-absent >/dev/null 2>&1; then state=0; else state=$?; fi
  case $state in 0) msg autostart_absent;; 3) msg would_run_autostart "$KIT_LANG_CODE";; *) msg autostart_unknown "$KIT_LANG_CODE";; esac
else
  # Pass the chosen language explicitly, independent of the sudo environment policy.
  sudo "KIT_LANG=$KIT_LANG_CODE" sh "$ROOT/awg-autostart.sh" remove || { msg autostart_failed "$KIT_LANG_CODE" >&2; exit 4; }
fi
if [ -z "$plan" ]; then
  msg nothing "$hosts"
elif [ "$dry" = 1 ]; then
  msg would_remove "$hosts"
  printf '%s\n' "$plan"
else
  msg removing "$hosts"
  count=$(sudo /usr/bin/python3 -I "$ROOT/config.py" unpin-apply "$hosts" "$plan") || {
    msg err_verify "$hosts" >&2; exit 4
  }
  msg removed "$count" "$hosts"
fi
msg observer
if [ "$dry" = 1 ]; then
  msg would_run "$KIT_LANG_CODE"
  exit 0
fi
msg next
exec sudo "KIT_LANG=$KIT_LANG_CODE" sh "$manage" remove
