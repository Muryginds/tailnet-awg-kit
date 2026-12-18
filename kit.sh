#!/bin/sh
# tailnet-awg-kit: профиль AWG, проверки и восстановление. Меняет систему только recover (и только Tailscale).
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
usage() {
  printf '%s\n' 'Использование:' \
    '  sh kit.sh setup исходный.conf новый.conf   профиль AWG с исключениями Tailscale (ключи сохраняются)' \
    '  sh kit.sh verify [auto|enN]                проверить всю связку: Tailscale, демон, маршруты, HTTPS, AWG' \
    '  sh kit.sh check                            один HTTPS-запрос к серверу по имени' \
    '  sh kit.sh diagnose                         HTTPS по имени и по IP, маршрут и ping' \
    '  sh kit.sh recover [--reconnect]            по умолчанию без переподключения; флаг разрешает разрыв связи'
}
refuse_root() { { [ "$(id -u)" != 0 ] && [ "${KIT_FORCE_ROOT_CHECK:-}" != 1 ]; } || { printf 'Запускай kit.sh без sudo.\n' >&2; exit 2; }; }
case ${1:-help} in
  setup) shift; refuse_root; exec python3 -I "$ROOT/profile.py" "$@";;
  help|-h|--help) usage; exit 0;;
  check|diagnose|recover|verify) :;;
  *) usage >&2; exit 2;;
esac
refuse_root
conf=${KIT_CONFIG:-${KIT_CONF_DIR:-$ROOT}/local.conf}
HOST=''
if [ -e "$conf" ] || [ -L "$conf" ]; then
  server=$(python3 -I "$ROOT/config.py" read "$conf") || exit 2
  HOST=${server%%:*}; rest=${server#*:}; PORT=${rest%%:*}; PEER_IP=${rest#*:}
  url="https://$HOST:$PORT/"
elif [ "$1" != verify ] || [ -n "${KIT_CONFIG:-}" ]; then
  printf 'Нет local.conf: настрой HTTPS через sh install.sh --server ИМЯ:ПОРТ:TS_IP\n' >&2; exit 2
fi
probe() {
  curl_rc=0
  code=$(curl -q --noproxy '*' -s -o /dev/null --max-time 8 -w '%{http_code}' "$@" "$url") || curl_rc=$?
  printf 'HTTP %s (curl %s)\n' "${code:-000}" "$curl_rc"
  case "$curl_rc:$code" in 0:2??|0:3??) return 0;; *) return 1;; esac
}
connection_failure() {
  # A timeout can also occur during DNS, TLS or while waiting for HTTP.
  [ "$curl_rc:$code" = 7:000 ]
}
ts() {
  if command -v tailscale >/dev/null 2>&1; then tailscale "$@"; else TAILSCALE_BE_CLI=1 /Applications/Tailscale.app/Contents/MacOS/Tailscale "$@"; fi
}
# Passing even --timeout prevents a plain up from reusing saved preferences.
bounded_ts() {
  if command -v tailscale >/dev/null 2>&1; then
    set -- tailscale "$@"
  else
    set -- /Applications/Tailscale.app/Contents/MacOS/Tailscale "$@"
  fi
  TAILSCALE_BE_CLI=1 python3 -I -c 'import subprocess, sys
try:
    result = subprocess.run(sys.argv[1:], timeout=3 if sys.argv[2] == "status" else 30,
                            stdin=subprocess.DEVNULL)
except subprocess.TimeoutExpired:
    sys.exit("Tailscale: истекло время ожидания")
except OSError:
    sys.exit("Не удалось запустить Tailscale CLI")
sys.exit(result.returncode)' "$@"
}
ts_online() {
  snapshot=$(bounded_ts status --json) || return 1
  printf '%s' "$snapshot" | python3 -I -c 'import json, sys
d = json.load(sys.stdin)
sys.exit(0 if d.get("BackendState") == "Running" and d.get("Self", {}).get("Online") is True else 1)' 2>/dev/null
}
label=local.tailnet-kit.relays

# --- verify: только чтение, без sudo; владение может быть не подтверждено.
fail=0
warned=0
pass() { printf '[PASS] %s\n' "$*"; }
failed() { printf '[FAIL] %s\n' "$*"; fail=$((fail + 1)); }
warn() { warned=1; printf '[WARN] %s\n' "$*"; }
skip() { printf '[SKIP] %s\n' "$*"; }
iface_of() { route -n get "$1" 2>/dev/null | awk '/interface:/{print $2}'; }
field() { printf '%s\n' "$1" | tr ' ' '\n' | sed -n "s/^$2=\([0-9]*\).*/\1/p"; }
awg_state() {
  case "${KIT_AWG:-}" in on|off) printf '%s' "$KIT_AWG"; return;; esac
  # A split full-tunnel profile emits several broad prefixes, not necessarily /1.
  # This is evidence of a VPN, not proof of its vendor or identity.
  if netstat -rn -f inet 2>/dev/null | awk '
    $4 ~ /^utun[0-9]+$/ && $3 ~ /U/ && ($1=="default" || $1 ~ /\/[0-3]$/) {f=1}
    END {exit !f}'; then printf on; else printf off; fi
}

dns_answer() {
  answer=$(dig +short +time=2 +tries=1 "$@" example.com A 2>/dev/null) || return 1
  printf '%s\n' "$answer" | awk -F '[.]' '
    NF == 4 {
      for (i = 1; i <= 4; i++)
        if ($i !~ /^(0|[1-9][0-9]?[0-9]?)$/ || $i > 255) next
      ok = 1
    }
    END {exit !ok}'
}

verify_peer() {
  pass "local.conf: HOST=$HOST PORT=$PORT PEER_IP=$PEER_IP"
  peer_dev=$(iface_of "$PEER_IP")
  case $peer_dev in
    utun[0-9]*)
      self_ip=$(printf '%s' "$status" | python3 -I -c 'import json,sys,ipaddress
for addr in json.load(sys.stdin)["Self"]["TailscaleIPs"]:
    ip = ipaddress.ip_interface(addr).ip
    if ip.version == 4:
        print(ip)' 2>/dev/null) || self_ip=''
      if [ -n "$self_ip" ] && ifconfig "$peer_dev" 2>/dev/null | awk -v ip="$self_ip" '$1=="inet" && $2==ip {ok=1} END{exit !ok}'; then
        pass "Маршрут к $PEER_IP: через $peer_dev (Tailscale)"
      else
        failed "На $peer_dev не подтверждён локальный IPv4 Tailscale"
      fi;;
    *) failed "Маршрут к $PEER_IP через Tailscale не найден (${peer_dev:-нет интерфейса})";;
  esac
  if probe >/dev/null; then
    pass "HTTPS по имени $HOST:$PORT: HTTP $code"
  else
    failed "HTTPS по имени $HOST:$PORT: HTTP ${code:-000}, curl $curl_rc — сравни результаты sh kit.sh diagnose"
  fi
  if pin=$(python3 -I "$ROOT/config.py" pin "${KIT_HOSTS_FILE:-/etc/hosts}" "$HOST" "$PEER_IP"); then
    if [ "$pin" = present ]; then pass '/etc/hosts: имя закреплено'; else warn '/etc/hosts: имя не закреплено, используется DNS'; fi
  else
    failed '/etc/hosts: не удалось подтвердить соответствие имени и адреса'
  fi
}

verify() {
  printf 'Проверка tailnet-awg-kit\n'
  status=$(ts status --json 2>/dev/null || printf '{}')
  if printf '%s' "$status" | python3 -I -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("BackendState")=="Running" and d.get("Self",{}).get("Online") and not d.get("Health") else 1)' 2>/dev/null; then
    pass 'Tailscale: запущен, онлайн, без предупреждений'
  else
    health=$(printf '%s' "$status" | python3 -I -c 'import json,sys; print("; ".join(json.load(sys.stdin).get("Health") or []))' 2>/dev/null || :)
    failed "Tailscale не запущен или offline${health:+ — $health} — открой Tailscale из меню macOS и дождись исчезновения Starting"
  fi
  if launch=$(launchctl print "system/$label" 2>/dev/null); then
    if printf '%s\n' "$launch" | grep -qE '^[[:space:]]*last exit code = 0[[:space:]]*$'; then
      pass "Демон $label: загружен, последний запуск exit 0"
    else
      failed "Демон $label: последний запуск с ошибкой или ещё не завершён. После загрузки дождись сети и повтори проверку через 5 минут. Если сбой повторится: launchctl print system/$label"
    fi
  else
    rc=$?
    if [ "$rc" = 113 ]; then
      failed "Демон $label не загружен — проверь установку перед повтором: sudo sh relay/manage.sh install $iface"
    else
      failed "Состояние службы неизвестно (launchctl: $rc). Проверь launchctl print system/$label; не переустанавливай службу вслепую."
    fi
  fi
  if [ "${KIT_TEST:-}" = 1 ] && [ -n "${KIT_SYNC:-}" ]; then  # test seam, never honored in production
    plan=$("$KIT_SYNC" "$iface" 2>/dev/null) || plan=''
  else
    plan=$(python3 -I "$ROOT/relay/sync.py" "$iface" 2>/dev/null) || plan=''
  fi
  # Journal notices can include retired relays; never add them to route counts.
  pending=$(printf '%s\n' "$plan" | awk '/^pending=/ {n++; if ($0 ~ /^pending=(0|[1-9][0-9]*)$/) value=substr($0,9)}
    END {if (n==1 && length(value)) print value; else print "unknown"}')
  case $pending in
    unknown) skip 'pending=unknown: закрытый журнал не удалось проверить';;
    0) printf '%s\n' 'Журнал маршрутов: pending=0';;
    *) warn "pending=$pending: проверь записи перед удалением службы (docs/wiki/routes.ru.md)";;
  esac
  routes_ok=0
  counts=$(printf '%s\n' "$plan" | grep -E '^healthy=' | tail -1)
  total=$(printf '%s\n' "$plan" | sed -n 's/^[^:]*: \([0-9]*\) IPv4 relay addresses.*/\1/p' | head -1)
  schema='^healthy=[0-9]+ stale-owned=[0-9]+ stale-unmanaged=[0-9]+ stale-unverified=[0-9]+ conflicts=[0-9]+ unknown=[0-9]+ absent=[0-9]+ other-path=[0-9]+$'
  if [ -z "$total" ] || [ "$total" = 0 ] || ! printf '%s\n' "$counts" | grep -Eq "$schema"; then
    failed "План демона не получен — /usr/bin/python3 -I relay/sync.py $iface (нужны Tailscale.app и вход в Tailscale)"
  else
    bad=$(printf '%s\n' "$counts" | tr ' ' '\n' | awk -F= '$1!="healthy"&&$2>0{printf "%s=%s ",$1,$2}')
    healthy=$(field "$counts" healthy)
    if [ -n "$bad" ] || [ "$healthy" != "$total" ]; then
      failed "Маршруты к реле: ${bad:-healthy=$healthy из $total}. Проверь вывод: /usr/bin/python3 -I relay/sync.py $iface"
      case $bad in
        *other-path=*|*absent=*) warn 'После загрузки или смены сети повтори проверку через 5 минут. Если ошибка осталась, проверь шлюз, интерфейс и другие VPN.';;
      esac
      case $bad in
        *absent=*) warn 'Без sudo netstat может не видеть все записи. Сравни вывод службы и диагностики, не удаляй маршруты вручную.';;
      esac
      case $bad in
        *stale-owned=*) warn "Только для своих маршрутов: sudo /usr/bin/python3 -I relay/sync.py --apply $iface";;
        *stale-*) warn 'Владелец маршрута не подтверждён. Проверь другие VPN и прежние установки.';;
      esac
    else
      routes_ok=1
      pass "Маршруты к реле: $healthy из $total с ожидаемым путём и исходящим адресом"
    fi
  fi
  if [ -n "$HOST" ]; then verify_peer; else skip 'HTTPS и маршрут к устройству: сервер не настроен, доступ к приложению не проверен'; fi
  vpn=$(awg_state)
  if [ "$vpn" = on ]; then
    for target in 192.200.0.105 199.165.136.1; do
      path=$(iface_of "$target")
      case $path in
        en[0-9]*) pass "AWG: $target идёт через $path";;
        *) failed "AWG: проверь исключения 192.200.0.0/24 и 199.165.136.0/24 ($target: ${path:-нет маршрута})";;
      esac
    done
    if dns_answer @1.1.1.1 || dns_answer; then
      pass 'DNS: получен ответ, путь запроса не подтверждён'
    else
      warn 'DNS не отвечает — если «нет интернета» только по именам, это DNS профиля AWG, а не маршруты'
    fi
  else
    skip 'AWG не подтверждён: проверки туннеля пропущены — включи AWG и повтори sh kit.sh verify'
  fi
  if report=$(ts netcheck 2>/dev/null) && printf '%s\n' "$report" | grep -Eq 'UDP: true[[:space:]]*$'; then
    pass 'netcheck: получен UDP-ответ'
  else
    warn 'netcheck: UDP не подтверждён. Доступность HTTPS-реле по этому результату определить нельзя.'
    if [ "$vpn" = on ] && [ "$routes_ok" = 1 ]; then
      warn 'Проверь KillSwitch AmneziaVPN (включая Soft): он может блокировать реле даже при исправных маршрутах. Без него при обрыве VPN трафик может идти напрямую.'
    fi
  fi
  printf '\n'
  if [ "$fail" != 0 ]; then
    printf 'verify: FAILED (%s) — выполни подсказки выше и повтори\n' "$fail"
  elif [ "$warned" = 1 ]; then
    printf 'verify: OK WITH WARNINGS\n'
  else
    printf 'verify: OK\n'
  fi
  [ "$fail" = 0 ]
}

case ${1:-check} in
 check) probe;;
 verify)
   iface=${2:-auto}
   case $iface in
     auto) :;;
     en*) case ${iface#en} in ''|*[!0-9]*) usage >&2; exit 2;; esac;;
     *) usage >&2; exit 2;;
   esac
   verify;;
 diagnose) printf 'DNS + HTTPS: '; probe || :; printf 'HTTPS без DNS: '; probe --resolve "$HOST:$PORT:$PEER_IP" || :; printf 'Маршрут и ping (вывод приватный):\n'; /sbin/route -n get "$PEER_IP"; ts ping --c 2 "$PEER_IP";;
 recover)
   if [ "$#" -gt 2 ] || { [ "$#" = 2 ] && [ "$2" != --reconnect ]; }; then usage >&2; exit 2; fi
   if probe; then exit 0; fi
   connection_failure || { printf 'Ошибка DNS, TLS, HTTP или другая ошибка: VPN не меняю.\n' >&2; exit 1; }
   if probe --resolve "$HOST:$PORT:$PEER_IP" || ! connection_failure; then
     printf 'Проверка по IP не подтверждает сбой соединения. VPN не меняю.\n' >&2; exit 1
   fi
   if [ "${2:-}" != --reconnect ] || [ -n "${SSH_CONNECTION+x}${SSH_CLIENT+x}${SSH_TTY+x}" ]; then
     printf 'Проверь сервер. Только локально, если разрыв связи безопасен: sh kit.sh recover --reconnect\n' >&2; exit 1
   fi
   ts_online || { printf 'Не удалось подтвердить, что Tailscale онлайн. Проверь меню Mac; VPN не меняю.\n' >&2; exit 1; }
   printf 'Переподключение локального Tailscale; AmneziaWG не меняется.\n'
   bounded_ts down || { printf 'Не удалось подтвердить отключение. Проверь Tailscale в меню Mac.\n' >&2; exit 1; }
   bounded_ts up || { printf 'Включи Tailscale в меню Mac. Настройки не сбрасываю.\n' >&2; exit 1; }
   tries=5
   until ts_online; do
     [ "$tries" -gt 0 ] || { printf 'Tailscale ещё не онлайн. Проверь подключение в меню Mac.\n' >&2; exit 1; }
     tries=$((tries - 1)); sleep 2
   done
   i=0
   while [ "$i" -lt 6 ]; do probe && exit 0; i=$((i+1)); sleep 2; done
   exit 1;;
esac
