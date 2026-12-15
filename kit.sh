#!/bin/sh
# tailnet-awg-kit: профиль AWG, проверки и восстановление. Меняет систему только recover (и только Tailscale).
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
usage() {
  printf '%s\n' 'Использование:' \
    '  sh kit.sh setup исходный.conf новый.conf   профиль AWG с исключениями Tailscale (ключи сохраняются)' \
    '  sh kit.sh verify                           проверить всю связку: Tailscale, демон, маршруты, HTTPS, AWG' \
    '  sh kit.sh check                            один HTTPS-запрос к серверу по имени' \
    '  sh kit.sh diagnose                         HTTPS по имени и по IP, маршрут и ping' \
    '  sh kit.sh recover                          при отсутствии ответа переподключить только Tailscale'
}
case ${1:-help} in
 setup) shift; exec python3 "$ROOT/profile.py" "$@";;
 help|-h|--help) usage; exit 0;;
 check|diagnose|recover|verify) :;;
 *) usage >&2; exit 2;;
esac
[ -r "${KIT_CONFIG:-$ROOT/local.conf}" ] || { printf 'Нет local.conf: запусти sh install.sh (или скопируй local.conf.example и заполни адрес сервера).\n' >&2; exit 2; }
# shellcheck disable=SC1090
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
label=local.tailnet-kit.relays

# --- verify: только чтение. Под sudo журнал демона виден точно.
# Внешние команды берутся из PATH: при "sudo sh kit.sh verify" PATH сбрасывается в secure_path.
fail=0
pass() { printf '[PASS] %s\n' "$*"; }
failed() { printf '[FAIL] %s\n' "$*"; fail=$((fail + 1)); }
warn() { printf '[WARN] %s\n' "$*"; }
skip() { printf '[SKIP] %s\n' "$*"; }
iface_of() { route -n get "$1" 2>/dev/null | awk '/interface:/{print $2}'; }
field() { printf '%s\n' "$1" | tr ' ' '\n' | sed -n "s/^$2=\([0-9]*\).*/\1/p"; }
awg_state() {
  case "${KIT_AWG:-}" in on|off) printf '%s' "$KIT_AWG"; return;; esac
  if netstat -rn -f inet 2>/dev/null | awk '$1=="0/1"||$1=="128.0/1"{f=1} END{exit !f}'; then printf on; else printf off; fi
}

verify() {
  printf 'Проверка tailnet-awg-kit: сервер %s:%s, Tailscale IP %s\n\n' "$HOST" "$PORT" "$PEER_IP"
  pass "local.conf: HOST=$HOST PORT=$PORT PEER_IP=$PEER_IP"
  status=$(ts status --json 2>/dev/null || printf '{}')
  if printf '%s' "$status" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("BackendState")=="Running" and d.get("Self",{}).get("Online") and not d.get("Health") else 1)' 2>/dev/null; then
    pass 'Tailscale: запущен, онлайн, без предупреждений'
  else
    health=$(printf '%s' "$status" | python3 -c 'import json,sys; print("; ".join(json.load(sys.stdin).get("Health") or []))' 2>/dev/null || :)
    failed "Tailscale не запущен или offline${health:+ — $health} — открой Tailscale из меню macOS и дождись исчезновения Starting"
  fi
  if launch=$(launchctl print "system/$label" 2>/dev/null); then
    if printf '%s\n' "$launch" | grep -q 'last exit code = 0'; then
      pass "Демон $label: загружен, последний запуск exit 0"
    else
      failed "Демон $label: последний запуск с ошибкой — sudo launchctl print system/$label; вручную: sudo /usr/bin/python3 -I relay/sync.py --apply auto"
    fi
  else
    failed "Демон $label не установлен — sudo sh relay/manage.sh install auto"
  fi
  if [ -n "${KIT_SYNC:-}" ]; then plan=$("$KIT_SYNC" auto 2>/dev/null || :); else plan=$(python3 -I "$ROOT/relay/sync.py" auto 2>/dev/null || :); fi
  counts=$(printf '%s\n' "$plan" | grep -E '^healthy=' | tail -1)
  total=$(printf '%s\n' "$plan" | sed -n 's/^[^:]*: \([0-9]*\) IPv4 relay addresses.*/\1/p' | head -1)
  if [ -z "$counts" ] || [ -z "$total" ]; then
    failed 'План демона не получен — /usr/bin/python3 -I relay/sync.py auto (нужны Tailscale.app и вход в Tailscale)'
  else
    bad=$(printf '%s\n' "$counts" | tr ' ' '\n' | awk -F= '$1!="healthy"&&$1!="stale-unverified"&&$2>0{printf "%s=%s ",$1,$2}')
    healthy=$(field "$counts" healthy); unver=$(field "$counts" stale-unverified)
    if [ -n "$bad" ] || [ "$healthy" != "$total" ]; then
      failed "Маршруты к реле не в порядке: ${bad:-healthy=$healthy из $total} — демон чинит их сам за 5 минут; принудительно: sudo /usr/bin/python3 -I relay/sync.py --apply auto"
    elif [ "${unver:-0}" != 0 ] && [ "$(id -u)" != 0 ]; then
      warn "Журнал демона закрыт обычному пользователю: запусти sudo sh kit.sh verify для точной сверки (stale-unverified=$unver)"
      pass "Маршруты к реле: healthy=$healthy из $total, чужих и потерянных нет"
    else
      pass "Маршруты к реле: $healthy из $total здоровые, чужих и потерянных нет"
    fi
  fi
  case $(iface_of "$PEER_IP") in
    utun*) pass "Маршрут к $PEER_IP: через $(iface_of "$PEER_IP") (Tailscale)";;
    ?*) failed "Маршрут к $PEER_IP идёт через $(iface_of "$PEER_IP"), а не через Tailscale — проверь, что Tailscale подключён";;
    *) failed "Маршрут к $PEER_IP отсутствует — проверь, что Tailscale подключён";;
  esac
  code=$(curl -q --noproxy '*' -s -o /dev/null --max-time 8 -w '%{http_code}' "$url") || code=000
  case "$code" in
    2??|3??) pass "HTTPS по имени $HOST:$PORT: HTTP $code";;
    *) failed "HTTPS по имени $HOST:$PORT: HTTP $code — если по IP отвечает (sh kit.sh diagnose), дело в DNS: закрепи имя в /etc/hosts строкой «$PEER_IP ${HOST}»";;
  esac
  ip_re=$(printf '%s' "$PEER_IP" | sed 's/\./[.]/g'); host_re=$(printf '%s' "$HOST" | sed 's/\./[.]/g')
  # ip, затем ноль или более «слово + пробелы», затем имя; хвост — пробел или конец строки
  if grep -qE "^[[:space:]]*${ip_re}[[:space:]]+([^[:space:]]+[[:space:]]+)*${host_re}([[:space:]]|$)" "${KIT_HOSTS_FILE:-/etc/hosts}" 2>/dev/null; then
    pass '/etc/hosts: имя сервера закреплено (под AWG MagicDNS недоступен, это обход)'
  else
    warn "/etc/hosts: имя $HOST не закреплено — под AWG сервис по имени не откроется; добавь «$PEER_IP ${HOST}»"
  fi
  if [ "$(awg_state)" = on ]; then
    case $(iface_of 192.200.0.105) in
      en*) pass 'AWG включён: control plane Tailscale идёт через физический интерфейс';;
      *) failed 'AWG включён, но 192.200.0.105 идёт в туннель — добавь 192.200.0.0/24 и 199.165.136.0/24 в исключения AWG (Settings → Split tunneling → Except sites) или в профиль';;
    esac
    if [ -n "$(dig +short +time=2 +tries=1 @1.1.1.1 example.com 2>/dev/null)" ] || [ -n "$(dig +short +time=2 +tries=1 example.com 2>/dev/null)" ]; then
      pass 'AWG включён: DNS через туннель отвечает'
    else
      warn 'AWG включён, DNS не отвечает — если «нет интернета» только по именам, это DNS профиля AWG, а не маршруты'
    fi
  else
    skip 'AWG выключен: проверки туннеля пропущены — включи AWG и повтори sh kit.sh verify'
  fi
  if ts netcheck 2>/dev/null | grep -q 'UDP: true'; then pass 'netcheck: UDP до реле Tailscale работает'; else warn 'netcheck не получил UDP-ответа от реле — возможна блокировка провайдером; связка работает через HTTPS-реле'; fi
  printf '\n'
  if [ "$fail" = 0 ]; then printf 'verify: OK\n'; else printf 'verify: FAILED (%s) — выполни подсказки выше и повтори\n' "$fail"; fi
  [ "$fail" = 0 ]
}

case ${1:-check} in
 check) probe;;
 verify) verify;;
 diagnose) printf 'DNS + HTTPS: '; probe || :; printf 'HTTPS без DNS: '; probe --resolve "$HOST:$PORT:$PEER_IP" || :; printf 'Маршрут и ping (вывод приватный):\n'; /sbin/route -n get "$PEER_IP"; ts ping --c 2 "$PEER_IP";;
 recover) if probe; then exit 0; fi
   [ "$code" = 000 ] || { printf 'Сервер уже ответил; VPN не меняю.\n' >&2; exit 1; }
   printf 'Переподключение локального Tailscale; AmneziaWG не меняется.\n'; ts down; ts up --timeout=30s || { printf 'Проверь Tailscale в меню Mac; автоматического сброса настроек не будет.\n' >&2; exit 1; }; i=0; while [ "$i" -lt 6 ]; do probe && exit 0; i=$((i+1)); sleep 2; done; exit 1;;
esac
