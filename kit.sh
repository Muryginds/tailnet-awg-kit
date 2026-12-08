#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
case ${1:-help} in
 setup) shift; exec python3 "$ROOT/profile.py" "$@";;
 help|-h|--help) printf '%s\n' 'Настройка: sh kit.sh setup исходный.conf новый.conf' 'Диагностика: sh kit.sh check|diagnose|recover'; exit 0;;
 check|diagnose|recover) :;;
 *) exit 2;;
esac
[ -r "${KIT_CONFIG:-$ROOT/local.conf}" ] || { printf 'Для диагностики скопируй local.conf.example в local.conf и заполни адрес сервера.\n' >&2; exit 2; }
. "${KIT_CONFIG:-$ROOT/local.conf}"
: "${HOST:?}" "${PORT:?}" "${PEER_IP:?}"
url="https://$HOST:$PORT/"
probe() {
  code=$(curl -q --noproxy '*' -s -o /dev/null --max-time 8 -w '%{http_code}' "$@" "$url") || code=000
  printf 'HTTP %s\n' "$code"
  case "$code" in 2??|3??) return 0;; *) return 1;; esac
}
ts() {
  if command -v tailscale >/dev/null 2>&1; then tailscale "$@"; else TAILSCALE_BE_CLI=1 /Applications/Tailscale.app/Contents/MacOS/Tailscale "$@"; fi
}
case ${1:-check} in
 check) probe;;
 diagnose) printf 'DNS + HTTPS: '; probe || :; printf 'HTTPS без DNS: '; probe --resolve "$HOST:$PORT:$PEER_IP" || :; printf 'Маршрут и ping (вывод приватный):\n'; /sbin/route -n get "$PEER_IP"; ts ping --c 2 "$PEER_IP";;
 recover) if probe; then exit 0; fi
   [ "$code" = 000 ] || { printf 'Сервер уже ответил; VPN не меняю.\n' >&2; exit 1; }
   printf 'Переподключение локального Tailscale; AmneziaWG не меняется.\n'; ts down; ts up --timeout=30s || { printf 'Проверь Tailscale в меню Mac; автоматического сброса настроек не будет.\n' >&2; exit 1; }; i=0; while [ "$i" -lt 6 ]; do probe && exit 0; i=$((i+1)); sleep 2; done; exit 1;;
 *) printf 'Использование: sh kit.sh check|diagnose|recover\n' >&2; exit 2;;
esac
