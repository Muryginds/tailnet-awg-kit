#!/bin/sh
# tailnet-awg-kit: установка в пять шагов. Ничего не делает без ответов пользователя или --yes.
# --dry-run только печатает план. Скрипт не читает ключи и не запускается от root: sudo он просит сам, по шагам.
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
server='' iface=auto awgconf='' yes=0 dry=0
usage() {
  printf '%s\n' 'Использование: sh install.sh [--server ИМЯ:ПОРТ:TS_IP] [--interface auto|enN] [--awg-conf исходный.conf] [--yes] [--dry-run]' \
    '  --server      имя, порт и Tailscale IPv4 сервера (иначе спросит)' \
    '  --interface   физический интерфейс для демона (по умолчанию auto)' \
    '  --awg-conf    подготовить профиль AWG с исключениями Tailscale из этого .conf' \
    '  --yes         отвечать «да» на все вопросы;  --dry-run  ничего не менять, только план' >&2
}
while [ $# -gt 0 ]; do
  case $1 in
    --server) server=${2:?}; shift 2;;
    --interface) iface=${2:?}; shift 2;;
    --awg-conf) awgconf=${2:?}; shift 2;;
    --yes) yes=1; shift;;
    --dry-run) dry=1; shift;;
    -h|--help) usage; exit 0;;
    *) usage; exit 2;;
  esac
done
say() { printf '%s\n' "$*"; }
plan_or_run() {  # $1 = что будет сделано; остальные аргументы — команда
  what=$1; shift
  if [ "$dry" = 1 ]; then printf '  БУДЕТ: %s\n' "$what"; else printf '  Делаю: %s\n' "$what"; "$@"; fi
}
ask() {  # вопрос; --yes отвечает «да»; без терминала — «нет»
  [ "$yes" = 1 ] && return 0
  [ -t 0 ] || { printf '  (пропущено, нет терминала: %s; используй --yes)\n' "$1"; return 1; }
  printf '  %s [да/нет, по умолчанию нет]: ' "$1"; IFS= read -r r || r=''
  case "$r" in да|Да|y|Y|yes|YES) return 0;; *) return 1;; esac
}
# --- preflight -----------------------------------------------------------------------
if { [ "$(id -u)" = 0 ] || [ "${KIT_FORCE_ROOT_CHECK:-}" = 1 ]; } && [ "${INSTALL_FORCE_ROOT:-}" != 1 ]; then
  say 'Запускай без sudo: скрипт сам попросит пароль администратора там, где нужно.' >&2; exit 1
fi
[ "$(uname -s)" = Darwin ] || { say 'Только macOS.' >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { say 'Нужен curl.' >&2; exit 1; }
/usr/bin/python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || { say 'Нужен /usr/bin/python3 >= 3.8.' >&2; exit 1; }
TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
ts() { if command -v tailscale >/dev/null 2>&1; then tailscale "$@"; else TAILSCALE_BE_CLI=1 "$TS" "$@"; fi; }
ts status --json 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("BackendState")=="Running" else 1)' || {
  say 'Tailscale не запущен или нет входа: открой приложение, войди и повтори.' >&2; exit 1; }

say 'tailnet-awg-kit: Tailscale + AmneziaVPN на одном Mac'
say 'Шаги: адрес сервера → /etc/hosts → исключения для AmneziaVPN → демон обхода реле → проверка.'
say ''
# --- 1. Адрес сервера ----------------------------------------------------------------
if [ -z "$server" ]; then
  say 'Какой сервер в твоей сети Tailscale должен быть всегда доступен (например, домашний Mac mini с Hermes)?'
  say 'Нужны имя, порт и Tailscale IPv4 сервера. Посмотреть: tailscale status'
  [ -t 0 ] || { say 'Нет --server и нет терминала.' >&2; exit 2; }
  printf '  Имя (например server.tail1234.ts.net): '; IFS= read -r h || exit 2
  printf '  Порт (например 9443): '; IFS= read -r p || exit 2
  printf '  Tailscale IPv4 сервера (например 100.100.1.2): '; IFS= read -r i || exit 2
  server="$h:$p:$i"
fi
HOST=${server%%:*}; rest=${server#*:}; PORT=${rest%%:*}; PEER_IP=${rest#*:}
printf '%s' "$HOST" | grep -qE '^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+$' || { usage; exit 2; }
printf '%s' "$PORT" | grep -qE '^[0-9]{1,5}$' && [ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || { usage; exit 2; }
printf '%s' "$PEER_IP" | grep -qE '^100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}$' || { usage; exit 2; }

say '1/5 local.conf — адрес сервера для проверок (без ключей)'
conf="${KIT_CONF_DIR:-$ROOT}/local.conf"
plan_or_run "записать $conf (0600): HOST=$HOST PORT=$PORT PEER_IP=$PEER_IP" \
  sh -c 'umask 077; printf "HOST=%s\nPORT=%s\nPEER_IP=%s\n" "$1" "$2" "$3" > "$4" && chmod 600 "$4"' sh "$HOST" "$PORT" "$PEER_IP" "$conf"
export KIT_CONFIG="$conf"
say ''
# --- 2. /etc/hosts -------------------------------------------------------------------
say '2/5 /etc/hosts — под AWG MagicDNS Tailscale недоступен, закрепляем имя за Tailscale-IP'
hosts=${KIT_HOSTS_FILE:-/etc/hosts}
ip_re=$(printf '%s' "$PEER_IP" | sed 's/\./[.]/g'); host_re=$(printf '%s' "$HOST" | sed 's/\./[.]/g')
if grep -qE "^[[:space:]]*${ip_re}[[:space:]]+([^[:space:]]+[[:space:]]+)*${host_re}([[:space:]]|$)" "$hosts" 2>/dev/null; then
  say '  уже закреплено'
elif ask "Добавить «$PEER_IP ${HOST}» в /etc/hosts (нужен пароль администратора)?"; then
  line="# tailnet-awg-kit: имя сервера для работы под AmneziaVPN
$PEER_IP $HOST"
  if [ "$hosts" = /etc/hosts ]; then
    plan_or_run 'добавить две строки в /etc/hosts через sudo' sh -c 'printf "%s\n" "$1" | sudo sh -c "cat >> /etc/hosts"' sh "$line"
  else
    plan_or_run "добавить две строки в $hosts" sh -c 'printf "%s\n" "$1" >> "$2"' sh "$line" "$hosts"
  fi
else
  say '  пропущено: без этого под AWG сервис по имени не откроется'
fi
say ''
# --- 3. Исключения AmneziaVPN --------------------------------------------------------
say '3/5 AmneziaVPN — четыре диапазона Tailscale должны идти мимо туннеля'
say '  100.64.0.0/10   fd7a:115c:a1e0::/48   192.200.0.0/24   199.165.136.0/24'
if [ -n "$awgconf" ]; then
  out="${awgconf%.*}-split.conf"
  plan_or_run "подготовить $out из $awgconf (ключи и сервер сохраняются)" sh "$ROOT/kit.sh" setup "$awgconf" "$out"
  say "  импортируй $out в AmneziaVPN вместо старого профиля и переподключи"
elif ask 'Показать, куда внести диапазоны в приложении AmneziaVPN?'; then
  say '  Settings → Split tunneling → Sites → режим «все сайты через VPN, кроме выбранных» (Except sites)'
  say '  → добавить четыре диапазона → переподключить AWG.'
  say '  Альтернатива — профиль с исключениями: sh kit.sh setup исходный.conf новый.conf'
fi
say ''
# --- 4. Демон ------------------------------------------------------------------------
say '4/5 Демон обходных маршрутов к реле Tailscale — каждые 5 минут, чинит маршруты после смены IP'
if launchctl print system/local.tailnet-kit.relays >/dev/null 2>&1; then
  say '  уже установлен. Обновление — из каталога установленной версии:'
  say '  sudo sh relay/manage.sh remove → git pull → sudo sh relay/manage.sh install auto'
elif ask "Установить демон (sudo, интерфейс $iface)?"; then
  plan_or_run "sudo sh relay/manage.sh install $iface" sudo sh "$ROOT/relay/manage.sh" install "$iface"
else
  say '  пропущено: без демона маршруты к реле не обходят AWG и не чинятся после DHCP'
fi
say ''
# --- 5. Проверка ---------------------------------------------------------------------
say '5/5 Проверка'
plan_or_run "sh kit.sh verify" sh "$ROOT/kit.sh" verify || say '  есть замечания — см. подсказки выше; после ручных шагов (AWG, профиль) повтори sh kit.sh verify'
say ''
say 'Готово. Если что-то отвалилось позже: sh kit.sh verify; подробнее — в README.'
