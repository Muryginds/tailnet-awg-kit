#!/bin/sh
# tailnet-awg-kit: удаление. Снимает только помеченную запись kit в /etc/hosts, затем службу и её маршруты.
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
msg_en_usage_what="Removes the kit's hosts entry (marked # tailnet-awg-kit), then the relay route service and its routes."
msg_en_no_sudo='Run it without sudo: the script asks for the administrator password itself.'
msg_en_err_macos='macOS only.'
msg_en_err_hosts_missing='Hosts file not found: %s'
msg_en_err_symlink='%s is a symlink: edit it manually. Nothing was changed.'
msg_en_err_manage_missing='relay/manage.sh not found next to this script: %s'
msg_en_nothing='Nothing to remove in %s.'
msg_en_would_remove='Would remove from %s:'
msg_en_would_run='Would run: sudo sh relay/manage.sh remove'
msg_en_removing='Removing the marked lines from %s (sudo).'
msg_en_removed='Removed %s line(s) from %s.'
msg_en_err_verify='The marker is still present in %s. Inspect the file manually.'
msg_en_next='Next: the relay route service and its routes are removed (sudo).'
msg_ru_usage='Использование: sh uninstall.sh [--dry-run]'
msg_ru_usage_dry='  --dry-run   показать, что будет убрано из файла hosts и какая команда службы выполнится; ничего не менять'
msg_ru_usage_what="Убирает запись kit в hosts (с маркером # tailnet-awg-kit), затем службу обходных маршрутов и её маршруты."
msg_ru_no_sudo='Запускай без sudo: скрипт сам попросит пароль администратора там, где нужно.'
msg_ru_err_macos='Только macOS.'
msg_ru_err_hosts_missing='Файл hosts не найден: %s'
msg_ru_err_symlink='%s — символическая ссылка: правь его вручную. Ничего не изменено.'
msg_ru_err_manage_missing='relay/manage.sh не найден рядом со скриптом: %s'
msg_ru_nothing='В %s нечего удалять.'
msg_ru_would_remove='БУДЕТ: убрать из %s:'
msg_ru_would_run='БУДЕТ: sudo sh relay/manage.sh remove'
msg_ru_removing='Убираю помеченные строки из %s (sudo).'
msg_ru_removed='Убрано строк: %s (файл %s).'
msg_ru_err_verify='Маркер всё ещё есть в %s. Проверь файл вручную.'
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
hosts=${KIT_HOSTS_FILE:-/etc/hosts}
if [ "${KIT_TEST:-}" = 1 ] && [ -n "${KIT_MANAGE:-}" ]; then manage=$KIT_MANAGE; else manage="$ROOT/relay/manage.sh"; fi
[ -f "$hosts" ] || { msg err_hosts_missing "$hosts" >&2; exit 1; }
[ -L "$hosts" ] && { msg err_symlink "$hosts" >&2; exit 1; }
[ -f "$manage" ] || { msg err_manage_missing "$manage" >&2; exit 1; }
# install.sh appends: an empty line, a comment starting with "# tailnet-awg-kit:", the pin line.
# Drop exactly that (the empty line only when the comment follows it); a trailing
# "# tailnet-awg-kit" comment on a line removes that line as well. Everything else stays.
new=$(mktemp "${hosts}.kit.XXXXXX")
trap 'rm -f "$new"' EXIT
trap 'exit 2' HUP INT TERM
awk '
  function flush() { while (nb > 0) { print ""; nb-- } }
  /^[[:space:]]*$/ { nb++; next }
  /^[[:space:]]*# tailnet-awg-kit:/ { nb = 0; skip = 1; next }
  skip && /^[[:space:]]*[0-9a-fA-F.:]+[[:space:]]+[^[:space:]]+/ { skip = 0; next }
  { skip = 0 }
  /[[:space:]]# tailnet-awg-kit[[:space:]]*$/ { next }
  { flush(); print }
  END { flush() }
' "$hosts" >"$new"
if cmp -s "$hosts" "$new"; then
  msg nothing "$hosts"
else
  if [ "$dry" = 1 ]; then
    msg would_remove "$hosts"
    diff "$hosts" "$new" | grep '^<' | sed 's/^< /  /' || true
    msg would_run
    exit 0
  fi
  msg removing "$hosts"
  count=$(diff "$hosts" "$new" | grep -c '^<' || true)
  sudo /usr/bin/install -m 644 -o root -g wheel "$new" "$hosts"
  if grep -q 'tailnet-awg-kit' "$hosts"; then msg err_verify "$hosts" >&2; exit 4; fi
  msg removed "$count" "$hosts"
fi
msg next
exec sudo sh "$manage" remove
