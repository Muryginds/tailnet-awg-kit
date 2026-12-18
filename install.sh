#!/bin/sh
# tailnet-awg-kit: установка в пять шагов. Ничего не делает без ответов пользователя или --yes.
# --dry-run только печатает план. Скрипт не читает ключи и не запускается от root: sudo он просит сам, по шагам.
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
# shellcheck source=tools/msg.sh disable=SC1091
. "$ROOT/tools/msg.sh"
server='' iface=auto awgconf='' yes=0 dry=0 adopt=0
# Catalog variables are looked up by name in msg(); shellcheck cannot see those uses.
# shellcheck disable=SC2034
{
msg_en_usage='Usage: sh install.sh [--server NAME:PORT:TS_IP] [--interface auto|enN] [--awg-conf FILE] [--yes] [--dry-run] [--migrate | --adopt-stale]'
msg_en_usage_opt_server='  --server      optional: your HTTPS server by name, port and Tailscale IPv4'
msg_en_usage_opt_iface='  --interface   physical interface for the daemon (default auto)'
msg_en_usage_opt_awg='  --awg-conf    prepare an AmneziaVPN profile with the Tailscale exclusions from this .conf'
msg_en_usage_opt_default='  Default: repair only the routes the service created (recommended)'
msg_en_usage_opt_migrate='  --migrate     ask once about each matching route; --yes never answers for you'
msg_en_usage_opt_adopt='  --adopt-stale (advanced) also adopt stale routes with the same gateway and interface'
msg_en_usage_opt_yes='  --yes         no prompts (never enables --adopt-stale);  --dry-run  print the plan, change nothing'
msg_ru_usage='Использование: sh install.sh [--server ИМЯ:ПОРТ:TS_IP] [--interface auto|enN] [--awg-conf исходный.conf] [--yes] [--dry-run] [--migrate | --adopt-stale]'
msg_ru_usage_opt_server='  --server      необязательно: HTTPS по имени, порту и IPv4 Tailscale'
msg_ru_usage_opt_iface='  --interface   физический интерфейс для демона (по умолчанию auto)'
msg_ru_usage_opt_awg='  --awg-conf    подготовить профиль AmneziaVPN с исключениями Tailscale из этого .conf'
msg_ru_usage_opt_default='  По умолчанию: исправлять только свои маршруты (рекомендовано)'
msg_ru_usage_opt_migrate='  --migrate     разово спросить о каждом подходящем маршруте; --yes не отвечает за вас'
msg_ru_usage_opt_adopt='  --adopt-stale (для опытных пользователей) автоматически принимать устаревшие маршруты с тем же шлюзом и интерфейсом'
msg_ru_usage_opt_yes='  --yes         не включает --adopt-stale;  --dry-run  ничего не менять, только план'
}
usage() {
  msg usage >&2
  for id in opt_server opt_iface opt_awg opt_default opt_migrate opt_adopt opt_yes; do msg "usage_$id" >&2; done
}
while [ $# -gt 0 ]; do
  case $1 in
    --server) [ $# -ge 2 ] || { usage; exit 2; }; server=$2; shift 2;;
    --interface) [ $# -ge 2 ] || { usage; exit 2; }; iface=$2; shift 2;;
    --awg-conf) [ $# -ge 2 ] || { usage; exit 2; }; awgconf=$2; shift 2;;
    --migrate|--adopt-stale)
        if [ "$adopt" != 0 ]; then usage; exit 2; fi
        if [ "$1" = --migrate ]; then adopt=ask; else adopt=1; fi
        shift;;
    --yes) yes=1; shift;;
    --dry-run) dry=1; shift;;
    -h|--help) usage; exit 0;;
    *) usage; exit 2;;
  esac
done
case $iface in
  auto) :;;
  en*) case ${iface#en} in ''|*[!0-9]*) usage; exit 2;; esac;;
  *) usage; exit 2;;
esac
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
if [ "$(id -u)" = 0 ] || [ "${KIT_FORCE_ROOT_CHECK:-}" = 1 ]; then
  say 'Запускай без sudo: скрипт сам попросит пароль администратора там, где нужно.' >&2; exit 1
fi
[ "$(uname -s)" = Darwin ] || { say 'Только macOS.' >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { say 'Нужен curl.' >&2; exit 1; }
/usr/bin/python3 -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || { say 'Нужен /usr/bin/python3 >= 3.8.' >&2; exit 1; }
TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
ts() { if command -v tailscale >/dev/null 2>&1; then tailscale "$@"; else TAILSCALE_BE_CLI=1 "$TS" "$@"; fi; }
ts status --json 2>/dev/null | /usr/bin/python3 -I -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("BackendState")=="Running" else 1)' || {
  say 'Tailscale не запущен или нет входа: открой приложение, войди и повтори.' >&2; exit 1; }

say 'tailnet-awg-kit: Tailscale + AmneziaVPN на одном Mac'
say 'Шаги: необязательный HTTPS → имя сервера → AmneziaVPN → служба → проверка.'
conf="${KIT_CONF_DIR:-$ROOT}/local.conf"
hosts=${KIT_HOSTS_FILE:-/etc/hosts}
unset KIT_CONFIG
service_present() {
  if launchctl print system/local.tailnet-kit.relays >/dev/null 2>&1; then
    return 0
  else
    rc=$?
    [ "$rc" = 113 ] && return 1
    say "Не удалось определить состояние службы: launchctl print (код $rc)." >&2
    exit 2
  fi
}
if [ "$dry" = 0 ] && service_present && [ "$adopt" != 0 ]; then
  say 'Служба уже установлена. Для смены режима нужна переустановка. Ничего не изменено.' >&2; exit 2
fi
if [ "$adopt" = ask ] && [ "$dry" = 0 ] && ! [ -t 0 ]; then
  say 'Для разовой миграции нужен терминал' >&2; exit 2
fi
say '1/5 HTTPS — необязательно для SSH, NAS и других приложений'
if [ -z "$server" ] && [ "$yes" = 0 ] && [ -t 0 ] && ask 'Настроить проверку своего HTTPS-сервера?'; then
  printf '  Имя: '; IFS= read -r h || exit 2
  printf '  Порт: '; IFS= read -r p || exit 2
  printf '  Tailscale IPv4: '; IFS= read -r i || exit 2
  server="$h:$p:$i"
fi
if [ -n "$server" ]; then
  HOST=${server%%:*}; rest=${server#*:}; PORT=${rest%%:*}; PEER_IP=${rest#*:}
  /usr/bin/python3 -I "$ROOT/config.py" validate "$HOST" "$PORT" "$PEER_IP" || exit 2
  pin=$(/usr/bin/python3 -I "$ROOT/config.py" pin "$hosts" "$HOST" "$PEER_IP") || exit 2
  plan_or_run "записать $conf (0600): HOST=$HOST PORT=$PORT PEER_IP=$PEER_IP" \
    /usr/bin/python3 -I "$ROOT/config.py" save "$conf" "$HOST" "$PORT" "$PEER_IP"
  export KIT_CONFIG="$conf"
  say '2/5 /etc/hosts — необязательный обход проблем с DNS'
  if [ "$pin" = present ]; then
    say '  уже закреплено'
  elif ask "Добавить «$PEER_IP ${HOST}» в /etc/hosts (sudo)?"; then
    line="# tailnet-awg-kit: имя сервера для работы под AmneziaVPN
$PEER_IP $HOST"
    if [ "$dry" = 1 ]; then
      say "  БУДЕТ: добавить запись в $hosts"
    else
      if [ "$hosts" = /etc/hosts ]; then
        printf '\n%s\n' "$line" | sudo /usr/bin/tee -a /etc/hosts >/dev/null
      else
        printf '\n%s\n' "$line" >> "$hosts"
      fi
      pin=$(/usr/bin/python3 -I "$ROOT/config.py" pin "$hosts" "$HOST" "$PEER_IP") || exit 4
      [ "$pin" = present ] || { say '[FAIL] /etc/hosts'; exit 4; }
    fi
  fi
elif [ -e "$conf" ] || [ -L "$conf" ]; then
  /usr/bin/python3 -I "$ROOT/config.py" read "$conf" >/dev/null || exit 2
  export KIT_CONFIG="$conf"
  say 'Использую прежний local.conf. 2/5 /etc/hosts не меняю.'
else
  say 'HTTPS не настроен. 2/5 /etc/hosts не меняю.'
fi
say ''
# --- 3. Исключения AmneziaVPN --------------------------------------------------------
say '3/5 AmneziaVPN — диапазоны Tailscale должны идти мимо туннеля'
say '  100.64.0.0/10   fd7a:115c:a1e0::/48   192.200.0.0/24   199.165.136.0/24'
say '  2606:b740:49::/48   2606:b740:1::/48   (IPv6: управление и журналы)'
if [ -n "$awgconf" ]; then
  out="${awgconf%.*}-split.conf"
  plan_or_run "подготовить $out из $awgconf (ключи и сервер сохраняются)" sh "$ROOT/kit.sh" setup "$awgconf" "$out"
  say "  импортируй $out в AmneziaVPN вместо старого профиля и переподключи"
elif ask 'Показать, куда внести диапазоны в приложении AmneziaVPN?'; then
  say '  Settings → Split tunneling → Sites → режим «все сайты через VPN, кроме выбранных» (Except sites)'
  say '  → добавить диапазоны выше → переподключить AWG.'
  say '  Альтернатива — профиль с исключениями: sh kit.sh setup исходный.conf новый.conf'
fi
say ''
# --- 4. Демон ------------------------------------------------------------------------
say '4/5 Демон обходных маршрутов к реле Tailscale — каждые 5 минут, чинит маршруты после смены IP'
set -- "$iface"
if [ "$adopt" = 1 ]; then
  say '  Автопринятие (для опытных пользователей): подходящие устаревшие маршруты могут быть чужими. При удалении службы они могут быть удалены.'
  set -- "$@" --adopt-stale
elif [ "$adopt" = ask ]; then
  say '  Разовая миграция: каждый маршрут потребует подтверждения. Затем только свои (рекомендовано).'
  set -- "$@" --migrate
else
  say '  Только свои маршруты (рекомендовано). Автопринятие: --adopt-stale (для опытных пользователей).'
fi
if service_present; then
  say '  Служба уже установлена. Выбор режима к ней не применён. Для обновления сначала удали её из каталога установленной версии:'
  say "  sudo sh relay/manage.sh remove → git pull → sudo sh relay/manage.sh install $*"
  if [ "$adopt" != 0 ] && [ "$dry" = 0 ]; then exit 2; fi
elif ask "Установить демон (sudo, интерфейс $iface)?"; then
  plan_or_run "sudo sh relay/manage.sh install $*" sudo sh "$ROOT/relay/manage.sh" install "$@"
else
  say '  пропущено: без демона маршруты к реле не обходят AWG и не чинятся после DHCP'
fi
say ''
# --- 5. Проверка ---------------------------------------------------------------------
say '5/5 Проверка'
if ! plan_or_run "sh kit.sh verify $iface" sh "$ROOT/kit.sh" verify "$iface"; then
  say "Проверка не пройдена. Изменения могли сохраниться. После исправления повтори: sh kit.sh verify $iface" >&2
  exit 4
fi
if [ "$dry" = 1 ]; then
  say 'Это план: установка и проверки результата не выполнялись.'
else
  say "Обязательные проверки пройдены. После импорта профиля или включения AWG повтори: sh kit.sh verify $iface"
fi
