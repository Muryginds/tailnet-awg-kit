#!/bin/sh
# tailnet-awg-kit: профиль AWG, проверки и восстановление. Меняет систему только recover (и только Tailscale).
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
# shellcheck source=tools/msg.sh disable=SC1091
. "$ROOT/tools/msg.sh"
# Catalog variables are looked up by name in msg(); shellcheck cannot see those uses.
# shellcheck disable=SC2034
{
msg_en_v6_control_en='IPv6 control sample: en interface'
msg_ru_v6_control_en='IPv6, управление: интерфейс en'
msg_en_v6_control_tunnel='IPv6 control sample: tunnel instead of en'
msg_ru_v6_control_tunnel='IPv6, управление: туннель вместо en'
msg_en_v6_control_unknown='IPv6 control sample: path not confirmed'
msg_ru_v6_control_unknown='IPv6, управление: маршрут не подтверждён'
msg_en_v6_log_en='IPv6 logging sample: en interface'
msg_ru_v6_log_en='IPv6, журналы: интерфейс en'
msg_en_v6_log_tunnel='IPv6 logging sample: tunnel instead of en'
msg_ru_v6_log_tunnel='IPv6, журналы: туннель вместо en'
msg_en_v6_log_unknown='IPv6 logging sample: path not confirmed'
msg_ru_v6_log_unknown='IPv6, журналы: маршрут не подтверждён'
msg_en_v6_map_unknown='DERP: IPv6 map unavailable or invalid'
msg_ru_v6_map_unknown='DERP: карта IPv6 недоступна или некорректна'
msg_en_v6_derp_empty='DERP: no explicit IPv6 relay address'
msg_ru_v6_derp_empty='DERP: в карте нет явного IPv6-адреса реле'
msg_en_v6_tcp_match='TCP6 connection to a mapped DERP address and port; process not identified'
msg_ru_v6_tcp_match='Есть TCP6-соединение с адресом и портом из карты DERP; процесс неизвестен'
msg_en_v6_tcp_unknown='DERP: no usable TCP6 observations'
msg_ru_v6_tcp_unknown='DERP: нет пригодных данных о TCP6-соединениях'
msg_en_v6_tcp_unseen='DERP: no TCP6 match observed in this snapshot'
msg_ru_v6_tcp_unseen='DERP: в снимке TCP6 нет совпадения с картой'
msg_en_v6_derp_en='IPv6 relay sample: en interface'
msg_ru_v6_derp_en='IPv6, одно реле: интерфейс en'
msg_en_v6_derp_tunnel='IPv6 relay sample: tunnel; check if intended'
msg_ru_v6_derp_tunnel='IPv6, одно реле: туннель, проверьте, ожидаем ли этот путь'
msg_en_v6_derp_unknown='IPv6 relay sample: path not confirmed'
msg_ru_v6_derp_unknown='IPv6, одно реле: маршрут не подтверждён'
msg_en_v6_dual='netcheck confirmed IPv4 and IPv6'
msg_ru_v6_dual='netcheck подтвердил IPv4 и IPv6'
msg_en_v6_only='netcheck confirmed IPv6 but not IPv4'
msg_ru_v6_only='netcheck подтвердил IPv6, но не IPv4'
msg_en_v6_v4only='netcheck confirmed IPv4 but not IPv6'
msg_ru_v6_v4only='netcheck подтвердил IPv4, но не IPv6'
msg_en_v6_neither='netcheck confirmed neither IPv4 nor IPv6'
msg_ru_v6_neither='netcheck не подтвердил ни IPv4, ни IPv6'
msg_en_v6_unknown='IPv6: netcheck failed or its report is invalid'
msg_ru_v6_unknown='IPv6: ошибка netcheck или некорректный отчёт'
msg_en_usage='Usage: sh kit.sh'
msg_en_usage_setup='  sh kit.sh setup SOURCE.conf NEW.conf        AmneziaVPN profile with the Tailscale exclusions (keys are kept)'
msg_en_usage_doctor='  sh kit.sh doctor [--json] [--ipv6] [auto|enN]               strict checks with endpoint advice; no repairs'
msg_ru_usage_doctor='  sh kit.sh doctor [--json] [--ipv6] [auto|enN]               строгая проверка и подсказки для сервера, без исправлений'
msg_en_doctor_config='doctor: configure the HTTPS server in local.conf before testing the endpoint.'
msg_ru_doctor_config='doctor: для проверки приложения укажи сервер в local.conf.'
msg_en_doctor_name='doctor: check system name resolution and /etc/hosts against local.conf.'
msg_ru_doctor_name='doctor: сверь системное разрешение имени и /etc/hosts с local.conf.'
msg_en_doctor_path='doctor: check the peer route and Tailscale interface before retrying HTTPS.'
msg_ru_doctor_path='doctor: перед повторной проверкой HTTPS проверь маршрут к устройству и интерфейс Tailscale.'
msg_en_doctor_mixed='doctor: different results by name and with the pinned IP. Compare IPv4/IPv6 paths and retry.'
msg_ru_doctor_mixed='doctor: результаты по имени и по заданному IP различаются. Сравни пути IPv4/IPv6 и повтори проверку.'
msg_en_doctor_app='doctor: check the peer connection, port, application or TLS. No single cause confirmed.'
msg_ru_doctor_app='doctor: проверь связь с устройством, порт, приложение и TLS. Однозначной причины нет.'
msg_en_doctor_v4_tunnel='doctor: both HTTPS probes answered; login not tested. netcheck confirmed only IPv4; both IPv6 sample routes use tunnel interfaces. If expected, use doctor without --ipv6. Otherwise check the network and VPN policy.'
msg_ru_doctor_v4_tunnel='doctor: оба ответа HTTPS получены, вход не проверялся. netcheck подтвердил только IPv4, оба контрольных маршрута IPv6 идут через туннельные интерфейсы. Если это ожидаемо, используйте doctor без --ipv6. Иначе проверьте сеть и политику VPN.'
msg_en_doctor_reply='doctor: HTTPS endpoint responded on both paths. Login was not tested.'
msg_ru_doctor_reply='doctor: получены оба ответа HTTPS. Вход в приложение не проверялся.'
msg_en_system_pass='System IPv4 lookup matches the configured peer'
msg_ru_system_pass='Система разрешает имя в ожидаемый IPv4 устройства'
msg_en_system_fail='System IPv4 lookup failed, timed out or returned an unexpected address'
msg_ru_system_fail='Системная проверка имени не завершилась или вернула не тот IPv4'
msg_en_direct_pass='Pinned HTTPS: HTTP %s (first response only)'
msg_ru_direct_pass='HTTPS с заданным IP: HTTP %s (только первый ответ)'
msg_en_direct_fail='Pinned HTTPS failed: HTTP %s, curl %s'
msg_ru_direct_fail='Ошибка HTTPS с заданным IP: HTTP %s, curl %s'
msg_en_netstat_unknown='netstat failed: tunnel state unknown'
msg_ru_netstat_unknown='Ошибка netstat: состояние туннеля неизвестно'
msg_en_usage_verify='  sh kit.sh verify [--json] [--ipv6] [--strict|--end-to-end] [auto|enN]     check everything: Tailscale, the daemon, routes, HTTPS, AmneziaVPN'
msg_en_usage_check='  sh kit.sh check                            one HTTPS request to the server by name'
msg_en_usage_diagnose='  sh kit.sh diagnose                        HTTPS by name and by IP, route and ping (prints your addresses — redact before posting)'
msg_en_usage_recover='  sh kit.sh recover [--reconnect]            by default without reconnecting; the flag allows the connection to drop'
msg_en_refuse_root='Run kit.sh without sudo.'
msg_en_no_conf='No local.conf: set up HTTPS with sh install.sh --server NAME:PORT:TS_IP'
msg_en_ts_timeout='Tailscale: timed out'
msg_en_ts_cli_unavailable='Could not start the Tailscale CLI'
msg_en_verify_header='Checking tailnet-awg-kit'
msg_en_ts_pass='Tailscale: running, online, no warnings'
msg_en_ts_fail_offline='Tailscale is not running or is offline, or reports a warning — open Tailscale from the macOS menu bar. If you see Starting, wait for it to disappear. Check warnings in the app.'
msg_en_daemon_pass='Daemon %s: loaded, last run exit 0'
msg_en_daemon_fail_exit='Daemon %s: the last run ended with an error or has not finished yet. After loading, wait for the network and run the check again in 5 minutes. If it fails again: launchctl print system/%s'
msg_en_daemon_not_loaded='Daemon %s is not loaded — check the installation before trying again: sudo KIT_LANG=%s sh relay/manage.sh install %s'
msg_en_daemon_unknown='The state of the daemon is unknown (launchctl: %s). Check launchctl print system/%s; do not reinstall the daemon blindly.'
msg_en_pending_unknown='pending=unknown: the private journal could not be checked'
msg_en_awg_service_pass='AmneziaVPN service: loaded and running'
msg_en_awg_service_warn='AmneziaVPN service is not loaded (possible Error 103). Check background permission for Privacy Technologies OU. If using kit autostart, check sh awg-autostart.sh status. See the wiki FAQ.'
msg_en_awg_service_skip='AmneziaVPN service: vendor plist not found; skipped'
msg_en_awg_service_unknown='AmneziaVPN service: running state not confirmed; check the app and launchd.'
msg_en_journal_pending_zero='Route journal: pending=0'
msg_en_pending_hint='pending=%s: check the entries before removing the daemon (docs/wiki/routes.md)'
msg_en_plan_missing='The daemon returned no route plan — run /usr/bin/python3 -I relay/sync.py %s (needs Tailscale.app and a Tailscale login)'
msg_en_routes_detail='healthy=%s of %s'
msg_en_routes_fail='Relay routes: %s. Check the output of /usr/bin/python3 -I relay/sync.py %s'
msg_en_hint_wait_5min='After loading or a network change, run the check again in 5 minutes. If the error stays, check the gateway, the interface and other VPNs.'
msg_en_hint_absent_no_sudo='Without sudo, netstat may not see every entry. Compare the output of the daemon and of the diagnostics; do not delete routes by hand.'
msg_en_hint_stale_owned='Only for routes the daemon created: sudo /usr/bin/python3 -I relay/sync.py --apply %s'
msg_en_hint_stale_other='The owner of the route is not confirmed. Check other VPNs and earlier installations.'
msg_en_routes_pass='Relay routes: %s of %s with the expected path and source address'
msg_en_https_skip='HTTPS and the route to the device: the server is not configured, access to the app was not checked'
msg_en_awg_pass='AmneziaVPN: %s goes through %s'
msg_en_awg_fail='AmneziaVPN: check the exclusions for 192.200.0.0/24 and 199.165.136.0/24 (%s: %s)'
msg_en_no_route='no route'
msg_en_awg_skip='AmneziaVPN is not confirmed: tunnel checks skipped — turn on AmneziaVPN and run sh kit.sh verify again'
msg_en_dns_pass='DNS: an answer was received, the path of the request is not confirmed'
msg_en_dns_warn='DNS does not answer — if "there is no Internet" only by names, it is the DNS setting of the AmneziaVPN profile, not the routes'
msg_en_netcheck_pass='netcheck: a UDP answer was received'
msg_en_netcheck_warn='netcheck: UDP is not confirmed. This result cannot tell whether HTTPS relays are reachable.'
msg_en_killswitch_warn='Check the KillSwitch of AmneziaVPN (including Soft): it can block the relays even when the routes are correct. Without it, traffic may go directly when the VPN drops.'
msg_en_verify_ok='verify: OK'
msg_en_verify_warn='verify: OK WITH WARNINGS'
msg_en_verify_failed='verify: FAILED (%s) — follow the hints above and run it again'
msg_en_conf_pass='local.conf: HOST=%s PORT=%s PEER_IP=%s'
msg_en_peer_pass='Route to %s: through %s (Tailscale)'
msg_en_peer_unconfirmed='The local Tailscale IPv4 is not confirmed on %s'
msg_en_no_iface='no interface'
msg_en_peer_missing='No route to %s through Tailscale (%s)'
msg_en_https_pass='HTTPS by name %s:%s: HTTP %s'
msg_en_https_fail='HTTPS by name %s:%s: HTTP %s, curl %s — compare with the results of sh kit.sh diagnose'
msg_en_hosts_pass='/etc/hosts: the name is pinned'
msg_en_hosts_warn='/etc/hosts: the name is not pinned, DNS is used'
msg_en_hosts_fail='/etc/hosts: could not confirm that the name and the address match'
msg_en_diag_privacy='Warning: Before sharing, redact device names, IP addresses and route details.'
msg_en_diag_target='Server from local.conf: %s:%s, address %s'
msg_en_diag_https_no_dns='HTTPS without DNS:'
msg_en_diag_route_ping='Route and ping (the output is private):'
msg_en_recover_other_error='A DNS, TLS, HTTP or other error: the VPN is not changed.'
msg_en_recover_ip_inconclusive='The check by IP does not confirm a connection failure. The VPN is not changed.'
msg_en_recover_hint='Check the server. Only locally, if dropping the connection is safe: sh kit.sh recover --reconnect'
msg_en_recover_ts_offline='Could not confirm that Tailscale is online. Check the Mac menu bar; the VPN is not changed.'
msg_en_recover_reconnecting='Reconnecting the local Tailscale; AmneziaVPN is not changed.'
msg_en_recover_down_failed='Could not confirm that Tailscale is off. Check Tailscale in the Mac menu bar.'
msg_en_recover_up_failed='Turn on Tailscale in the Mac menu bar. The settings are not reset.'
msg_en_recover_still_offline='Tailscale is not online yet. Check the connection in the Mac menu bar.'
msg_ru_usage='Использование:'
msg_ru_usage_setup='  sh kit.sh setup исходный.conf новый.conf   профиль AWG с исключениями Tailscale (ключи сохраняются)'
msg_ru_usage_verify='  sh kit.sh verify [--json] [--ipv6] [--strict|--end-to-end] [auto|enN]     проверить всю связку: Tailscale, демон, маршруты, HTTPS, AWG'
msg_ru_usage_check='  sh kit.sh check                            один HTTPS-запрос к серверу по имени'
msg_ru_usage_diagnose='  sh kit.sh diagnose                         HTTPS по имени и по IP, маршрут и ping (выводит ваши адреса — скрой их перед публикацией)'
msg_ru_usage_recover='  sh kit.sh recover [--reconnect]            по умолчанию без переподключения; флаг разрешает разрыв связи'
msg_ru_refuse_root='Запускай kit.sh без sudo.'
msg_ru_no_conf='Нет local.conf: настрой HTTPS через sh install.sh --server ИМЯ:ПОРТ:TS_IP'
msg_ru_ts_timeout='Tailscale: истекло время ожидания'
msg_ru_ts_cli_unavailable='Не удалось запустить Tailscale CLI'
msg_ru_verify_header='Проверка tailnet-awg-kit'
msg_ru_ts_pass='Tailscale: запущен, онлайн, без предупреждений'
msg_ru_ts_fail_offline='Tailscale не запущен, offline или сообщает о проблеме — открой Tailscale из меню macOS. Если видишь Starting, дождись его исчезновения. Проверь предупреждения в приложении.'
msg_ru_daemon_pass='Демон %s: загружен, последний запуск exit 0'
msg_ru_daemon_fail_exit='Демон %s: последний запуск с ошибкой или ещё не завершён. После загрузки дождись сети и повтори проверку через 5 минут. Если сбой повторится: launchctl print system/%s'
msg_ru_daemon_not_loaded='Демон %s не загружен — проверь установку перед повтором: sudo KIT_LANG=%s sh relay/manage.sh install %s'
msg_ru_daemon_unknown='Состояние службы неизвестно (launchctl: %s). Проверь launchctl print system/%s; не переустанавливай службу вслепую.'
msg_ru_pending_unknown='pending=unknown: закрытый журнал не удалось проверить'
msg_ru_awg_service_pass='Служба AmneziaVPN: загружена и работает'
msg_ru_awg_service_warn='Служба AmneziaVPN не загружена (возможна Error 103). Проверьте разрешение на работу Privacy Technologies OU в фоне. Если включали автозапуск kit, проверьте sh awg-autostart.sh status. См. FAQ в вики.'
msg_ru_awg_service_skip='Служба AmneziaVPN: файл plist не найден, проверка пропущена'
msg_ru_awg_service_unknown='Служба AmneziaVPN: работа не подтверждена. Проверьте приложение и launchd.'
msg_ru_journal_pending_zero='Журнал маршрутов: pending=0'
msg_ru_pending_hint='pending=%s: проверь записи перед удалением службы (docs/wiki/routes.ru.md)'
msg_ru_plan_missing='План демона не получен — /usr/bin/python3 -I relay/sync.py %s (нужны Tailscale.app и вход в Tailscale)'
msg_ru_routes_detail='healthy=%s из %s'
msg_ru_routes_fail='Маршруты к реле: %s. Проверь вывод: /usr/bin/python3 -I relay/sync.py %s'
msg_ru_hint_wait_5min='После загрузки или смены сети повтори проверку через 5 минут. Если ошибка осталась, проверь шлюз, интерфейс и другие VPN.'
msg_ru_hint_absent_no_sudo='Без sudo netstat может не видеть все записи. Сравни вывод службы и диагностики, не удаляй маршруты вручную.'
msg_ru_hint_stale_owned='Только для своих маршрутов: sudo /usr/bin/python3 -I relay/sync.py --apply %s'
msg_ru_hint_stale_other='Владелец маршрута не подтверждён. Проверь другие VPN и прежние установки.'
msg_ru_routes_pass='Маршруты к реле: %s из %s с ожидаемым путём и исходящим адресом'
msg_ru_https_skip='HTTPS и маршрут к устройству: сервер не настроен, доступ к приложению не проверен'
msg_ru_awg_pass='AWG: %s идёт через %s'
msg_ru_awg_fail='AWG: проверь исключения 192.200.0.0/24 и 199.165.136.0/24 (%s: %s)'
msg_ru_no_route='нет маршрута'
msg_ru_awg_skip='AWG не подтверждён: проверки туннеля пропущены — включи AWG и повтори sh kit.sh verify'
msg_ru_dns_pass='DNS: получен ответ, путь запроса не подтверждён'
msg_ru_dns_warn='DNS не отвечает — если «нет интернета» только по именам, это DNS профиля AWG, а не маршруты'
msg_ru_netcheck_pass='netcheck: получен UDP-ответ'
msg_ru_netcheck_warn='netcheck: UDP не подтверждён. Доступность HTTPS-реле по этому результату определить нельзя.'
msg_ru_killswitch_warn='Проверь KillSwitch AmneziaVPN (включая Soft): он может блокировать реле даже при исправных маршрутах. Без него при обрыве VPN трафик может идти напрямую.'
msg_ru_verify_ok='verify: OK'
msg_ru_verify_warn='verify: OK WITH WARNINGS'
msg_ru_verify_failed='verify: FAILED (%s) — выполни подсказки выше и повтори'
msg_ru_conf_pass='local.conf: HOST=%s PORT=%s PEER_IP=%s'
msg_ru_peer_pass='Маршрут к %s: через %s (Tailscale)'
msg_ru_peer_unconfirmed='На %s не подтверждён локальный IPv4 Tailscale'
msg_ru_no_iface='нет интерфейса'
msg_ru_peer_missing='Маршрут к %s через Tailscale не найден (%s)'
msg_ru_https_pass='HTTPS по имени %s:%s: HTTP %s'
msg_ru_https_fail='HTTPS по имени %s:%s: HTTP %s, curl %s — сравни результаты sh kit.sh diagnose'
msg_ru_hosts_pass='/etc/hosts: имя закреплено'
msg_ru_hosts_warn='/etc/hosts: имя не закреплено, используется DNS'
msg_ru_hosts_fail='/etc/hosts: не удалось подтвердить соответствие имени и адреса'
msg_ru_diag_privacy='Внимание! Перед публикацией скройте имена устройств, IP-адреса и сведения о маршрутах.'
msg_ru_diag_target='Сервер из local.conf: %s:%s, адрес %s'
msg_ru_diag_https_no_dns='HTTPS без DNS:'
msg_ru_diag_route_ping='Маршрут и ping (вывод приватный):'
msg_ru_recover_other_error='Ошибка DNS, TLS, HTTP или другая ошибка: VPN не меняю.'
msg_ru_recover_ip_inconclusive='Проверка по IP не подтверждает сбой соединения. VPN не меняю.'
msg_ru_recover_hint='Проверь сервер. Только локально, если разрыв связи безопасен: sh kit.sh recover --reconnect'
msg_ru_recover_ts_offline='Не удалось подтвердить, что Tailscale онлайн. Проверь меню Mac; VPN не меняю.'
msg_ru_recover_reconnecting='Переподключение локального Tailscale; AmneziaWG не меняется.'
msg_ru_recover_down_failed='Не удалось подтвердить отключение. Проверь Tailscale в меню Mac.'
msg_ru_recover_up_failed='Включи Tailscale в меню Mac. Настройки не сбрасываю.'
msg_ru_recover_still_offline='Tailscale ещё не онлайн. Проверь подключение в меню Mac.'
}
usage() {
  msg usage
  for id in setup verify doctor check diagnose recover; do msg "usage_$id"; done
}
refuse_root() { { [ "$(id -u)" != 0 ] && [ "${KIT_FORCE_ROOT_CHECK:-}" != 1 ]; } || { msg refuse_root >&2; exit 2; }; }
case ${1:-help} in
  setup) shift; refuse_root; exec python3 -I "$ROOT/profile.py" "$@";;
  help|-h|--help) usage; exit 0;;
  check|diagnose|recover|verify|doctor) :;;
  *) usage >&2; exit 2;;
esac
refuse_root
conf=${KIT_CONFIG:-${KIT_CONF_DIR:-$ROOT}/local.conf}
HOST=''
if [ -e "$conf" ] || [ -L "$conf" ]; then
  server=$(python3 -I "$ROOT/config.py" read "$conf") || exit 2
  HOST=${server%%:*}; rest=${server#*:}; PORT=${rest%%:*}; PEER_IP=${rest#*:}
  url="https://$HOST:$PORT/"
elif { [ "$1" != verify ] && [ "$1" != doctor ]; } || [ -n "${KIT_CONFIG:-}" ]; then
  msg no_conf >&2; exit 2
fi
probe() {
  curl_rc=0
  code=$(curl -q --noproxy '*' -s -o /dev/null --max-time 8 -w '%{http_code}' "$@" "$url") || curl_rc=$?
  printf 'HTTP %s (curl %s)\n' "${code:-000}" "$curl_rc"
  case "$curl_rc:$code" in 0:[23][0-9][0-9]) return 0;; *) return 1;; esac
}
connection_failure() {
  # A timeout can also occur during DNS, TLS or while waiting for HTTP.
  [ "$curl_rc:$code" = 7:000 ]
}
# Never search PATH or the application bundle for a test command, even from Python.
if [ "${KIT_TEST:-}" = 1 ]; then
  case ${KIT_TEST_TS:-} in /*) ts_cli=$KIT_TEST_TS;; *) msg ts_cli_unavailable >&2; exit 2;; esac
  [ -f "$ts_cli" ] && [ -x "$ts_cli" ] && [ ! -L "$ts_cli" ] || { msg ts_cli_unavailable >&2; exit 2; }
elif command -v tailscale >/dev/null 2>&1; then
  ts_cli=tailscale
else
  ts_cli=/Applications/Tailscale.app/Contents/MacOS/Tailscale
fi
# Passing even --timeout prevents a plain up from reusing saved preferences.
# The two messages travel as the last arguments: the catalog is read by the shell, not by Python.
bounded_ts() {
  set -- "$ts_cli" "$@"
  TAILSCALE_BE_CLI=1 python3 -I -c 'import subprocess, sys
command, messages = sys.argv[1:-2], sys.argv[-2:]
try:
    result = subprocess.run(command, timeout=3 if command[1:2] == ["status"] else 30,
                            stdin=subprocess.DEVNULL)
except subprocess.TimeoutExpired:
    sys.exit(messages[0])
except OSError:
    sys.exit(messages[1])
sys.exit(result.returncode)' "$@" "$(msg ts_timeout)" "$(msg ts_cli_unavailable)"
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
# Each helper takes a catalog id followed by its printf arguments.
event() {
  level=$1; shift
  if [ "$json" = 1 ]; then
    # Only emit fixed catalog IDs, never interpolated values, paths or client output.
    events="$events$level:$1
"
  else
    printf '[%s] %s\n' "$level" "$(msg "$@")"
  fi
}
pass() { event PASS "$@"; }
failed() { event FAIL "$@"; fail=$((fail + 1)); }
warn() { warned=1; event WARN "$@"; }
skip() { event SKIP "$@"; }
json_report() {
  printf '%s' "$events" | python3 -I -c '
import sys, json
checks = [dict(zip(("status", "id"), line.split(":"))) for line in sys.stdin.read().splitlines()]
print(json.dumps(dict(schema=1, mode=sys.argv[1], ok=sys.argv[2]=="0", checks=checks,
                      advice=sys.argv[3] or None)))' "$mode" "$fail" "$advice"
}
required_if_strict() {
  fallback=$1; shift
  if [ "$strict" = 1 ]; then failed "$@"; else "$fallback" "$@"; fi
}
iface_of() {
  response=$(route -n get "$1" 2>/dev/null) || return 0
  printf '%s\n' "$response" | awk -v strict="$strict" '$1=="interface:"{n++; dev=$2}
    strict && $1=="flags:" && /[<,[:space:]](REJECT|BLACKHOLE|CONDEMNED|DEAD)([>,[:space:]]|$)/ {bad=1}
    END {if(!bad && n==1 && dev ~ /^(utun|en)[0-9]+$/) print dev}'
}
field() { printf '%s\n' "$1" | tr ' ' '\n' | sed -n "s/^$2=\([0-9]*\).*/\1/p"; }
awg_state() {
  case "${KIT_AWG:-}" in on|off) printf '%s' "$KIT_AWG"; return;; esac
  # A split full-tunnel profile emits several broad prefixes, not necessarily /1.
  # This is evidence of a VPN, not proof of its vendor or identity.
  table=$(netstat -rn -f inet 2>/dev/null) || { printf unknown; return; }
  if printf '%s\n' "$table" | awk '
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

# verify is often pasted into issues: it shows the server name and the Tailscale address only in a masked
# form (first 9 characters, first and last octet). diagnose shows them in full; the usage says so.
mask_host() { h=$1; if [ "${#h}" -gt 9 ]; then printf '%s***' "$(printf '%s' "$h" | cut -c1-9)"; else printf '***'; fi; }
mask_ip() { o1=${1%%.*}; rest=${1#*.}; o3=${rest#*.}; o4=${o3#*.}; printf '%s.***.***.%s' "$o1" "$o4"; }

system_match() {
  # The helper is killed on timeout; never send the configured name to dig.
  python3 -I -c '
import os, subprocess, sys
if os.environ.get("KIT_TEST") == "1":
    ips = os.environ.get("KIT_TEST_RESOLVED", "").split()
else:
    lookup = """import socket, sys
for addr in socket.getaddrinfo(sys.argv[1], None, socket.AF_INET, socket.SOCK_STREAM):
    print(addr[4][0])"""
    try:
        ips = subprocess.check_output([sys.executable, "-I", "-c", lookup, sys.argv[1]],
                                      text=True, timeout=5, stderr=subprocess.DEVNULL).split()
    except (OSError, subprocess.SubprocessError):
        sys.exit(1)
sys.exit(set(ips) != {sys.argv[2]})' "$HOST" "$PEER_IP" 2>/dev/null
}

verify_peer() {
  pass conf_pass "$(mask_host "$HOST")" "$PORT" "$(mask_ip "$PEER_IP")"
  peer_ok=0
  peer_dev=$(iface_of "$PEER_IP")
  case $peer_dev in
    utun[0-9]*)
      self_ip=$(printf '%s' "$status" | python3 -I -c 'import json,sys,ipaddress
for addr in json.load(sys.stdin)["Self"]["TailscaleIPs"]:
    ip = ipaddress.ip_interface(addr).ip
    if ip.version == 4:
        print(ip)' 2>/dev/null) || self_ip=''
      if [ -n "$self_ip" ] && details=$(ifconfig "$peer_dev" 2>/dev/null) &&
         printf '%s\n' "$details" | awk -v ip="$self_ip" '$1=="inet" && $2==ip {ok=1} END{exit !ok}'; then
        peer_ok=1
        pass peer_pass "$(mask_ip "$PEER_IP")" "$peer_dev"
      else
        failed peer_unconfirmed "$peer_dev"
      fi;;
    *) failed peer_missing "$(mask_ip "$PEER_IP")" "${peer_dev:-$(msg no_iface)}";;
  esac
  named_ok=0
  if probe >/dev/null; then
    named_ok=1
    pass https_pass "$(mask_host "$HOST")" "$PORT" "$code"
  else
    failed https_fail "$(mask_host "$HOST")" "$PORT" "${code:-000}" "$curl_rc"
  fi
  if [ "$endpoint" = 1 ]; then
    lookup_ok=0 pinned_ok=0
    if system_match; then lookup_ok=1; pass system_pass; else failed system_fail; fi
    if probe --resolve "$HOST:$PORT:$PEER_IP" >/dev/null; then
      pinned_ok=1
      pass direct_pass "$code"
    else
      failed direct_fail "${code:-000}" "$curl_rc"
    fi
  fi
  if pin=$(python3 -I "$ROOT/config.py" pin "${KIT_HOSTS_FILE:-/etc/hosts}" "$HOST" "$PEER_IP"); then
    if [ "$pin" = present ]; then pass hosts_pass; else warn hosts_warn; fi
  else
    failed hosts_fail
  fi
}

doctor_hint() {
  if [ -z "$HOST" ]; then advice=doctor_config
  elif [ "$peer_ok" = 0 ]; then advice=doctor_path
  elif [ "$lookup_ok" = 0 ]; then advice=doctor_name
  elif [ "$named_ok" != "$pinned_ok" ]; then advice=doctor_mixed
  elif [ "$named_ok" = 0 ]; then advice=doctor_app
  elif [ "$v4_tunnel" = 1 ]; then advice=doctor_v4_tunnel
  else advice=doctor_reply; fi
  if [ "$json" = 0 ]; then msg "$advice"; fi
}

ipv6_paths() {
  # Inspect sockets before netcheck opens its own connections. Never pass
  # external strings to msg (catalog lookup), even on malformed output.
  map6=$(bounded_ts debug derp-map 2>/dev/null) || map6=''
  observed=$(printf '%s' "$map6" | python3 -I "$ROOT/tools/ipv6.py" paths 2>/dev/null) || observed=''
  IFS=' ' read -r control logging tcp relay <<EOF
$observed
EOF
  case $control in
    en) pass v6_control_en;;
    tunnel) failed v6_control_tunnel;;
    *) failed v6_control_unknown;;
  esac
  case $logging in
    en) pass v6_log_en;;
    tunnel) failed v6_log_tunnel;;
    *) failed v6_log_unknown;;
  esac
  case $tcp in
    match) pass v6_tcp_match;;
    unseen) skip v6_tcp_unseen;;
    unknown) warn v6_tcp_unknown;;
    empty) skip v6_derp_empty; return;;
    *) warn v6_map_unknown; return;;
  esac
  case $relay in
    en) pass v6_derp_en;;
    tunnel) warn v6_derp_tunnel;;
    *) warn v6_derp_unknown;;
  esac
}

ipv6_netcheck() {
  udp_ok=0
  if report=$(bounded_ts netcheck --format=json 2>/dev/null) &&
     result=$(printf '%s' "$report" | python3 -I "$ROOT/tools/ipv6.py" netcheck 2>/dev/null); then
    case $result in
      'dual '[01]) pass v6_dual;;
      'only '[01]) warn v6_only;;
      'v4only '[01])
        failed v6_v4only
        if [ "$control" = tunnel ] && [ "$logging" = tunnel ]; then v4_tunnel=1; fi;;
      'neither '[01]) failed v6_neither;;
      *) failed v6_unknown; return;;
    esac
    udp_ok=${result#* }
  else
    failed v6_unknown
  fi
}

verify() {
  if [ "$json" = 0 ]; then msg verify_header; fi
  status=$(bounded_ts status --json 2>/dev/null || printf '{}')
  if printf '%s' "$status" | python3 -I -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("BackendState")=="Running" and d.get("Self",{}).get("Online") is True and not d.get("Health") else 1)' 2>/dev/null; then
    pass ts_pass
  else
    # Health is free-form private text; even a single line can name other peers.
    failed ts_fail_offline
  fi
  if launch=$(launchctl print "system/$label" 2>/dev/null); then
    if printf '%s\n' "$launch" | grep -qE '^[[:space:]]*last exit code = 0[[:space:]]*$'; then
      pass daemon_pass "$label"
    else
      failed daemon_fail_exit "$label" "$label"
    fi
  else
    rc=$?
    if [ "$rc" = 113 ]; then
      failed daemon_not_loaded "$label" "$KIT_LANG_CODE" "$iface"
    else
      failed daemon_unknown "$rc" "$label"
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
    unknown) skip pending_unknown;;
    0) if [ "$json" = 1 ]; then pass journal_pending_zero; else msg journal_pending_zero; fi;;
    *) warn pending_hint "$pending";;
  esac
  # AmneziaVPN's app talks to its own system service; after a reboot macOS may leave that
  # service unloaded (the app shows Error 103) until it is allowed to run in the background.
  if [ "${KIT_TEST:-}" = 1 ] && [ -n "${KIT_AWG_PLIST:-}" ]; then awg_plist=$KIT_AWG_PLIST; else awg_plist=/Library/LaunchDaemons/AmneziaVPN.plist; fi
  if [ -e "$awg_plist" ]; then
    if awg_info=$(launchctl print system/AmneziaVPN-service 2>/dev/null); then
      if [ "$(printf '%s\n' "$awg_info" | awk -F ' = ' '$1 == "\tstate" {print $2}')" = running ]; then
        pass awg_service_pass
      else
        required_if_strict warn awg_service_unknown
      fi
    elif [ "$?" = 113 ]; then
      required_if_strict warn awg_service_warn
    else
      required_if_strict warn awg_service_unknown
    fi
  else
    required_if_strict skip awg_service_skip
  fi
  routes_ok=0
  counts=$(printf '%s\n' "$plan" | grep -E '^healthy=' | tail -1)
  total=$(printf '%s\n' "$plan" | sed -n 's/^[^:]*: \([0-9]*\) IPv4 relay addresses.*/\1/p' | head -1)
  schema='^healthy=[0-9]+ stale-owned=[0-9]+ stale-unmanaged=[0-9]+ stale-unverified=[0-9]+ conflicts=[0-9]+ unknown=[0-9]+ absent=[0-9]+ other-path=[0-9]+$'
  if [ -z "$total" ] || [ "$total" = 0 ] || ! printf '%s\n' "$counts" | grep -Eq "$schema"; then
    failed plan_missing "$iface"
  else
    bad=$(printf '%s\n' "$counts" | tr ' ' '\n' | awk -F= '$1!="healthy"&&$2>0{printf "%s=%s ",$1,$2}')
    healthy=$(field "$counts" healthy)
    if [ -n "$bad" ] || [ "$healthy" != "$total" ]; then
      detail=$bad
      [ -n "$detail" ] || detail=$(msg routes_detail "$healthy" "$total")
      failed routes_fail "$detail" "$iface"
      case $bad in
        *other-path=*|*absent=*) warn hint_wait_5min;;
      esac
      case $bad in
        *absent=*) warn hint_absent_no_sudo;;
      esac
      case $bad in
        *stale-owned=*) warn hint_stale_owned "$iface";;
        *stale-*) warn hint_stale_other;;
      esac
    else
      routes_ok=1
      pass routes_pass "$healthy" "$total"
    fi
  fi
  if [ -n "$HOST" ]; then verify_peer
  elif [ "$endpoint" = 1 ]; then failed https_skip
  else skip https_skip; fi
  vpn=$(awg_state)
  if [ "$vpn" = on ]; then
    for target in 192.200.0.105 199.165.136.1; do
      path=$(iface_of "$target")
      case $path in
        en[0-9]*) pass awg_pass "$target" "$path";;
        *) failed awg_fail "$target" "${path:-$(msg no_route)}";;
      esac
    done
    if dns_answer @1.1.1.1 || dns_answer; then
      pass dns_pass
    else
      warn dns_warn
    fi
  else
    if [ "$vpn" = unknown ]; then required_if_strict warn netstat_unknown
    else required_if_strict skip awg_skip; fi
  fi
  udp_ok=0
  v4_tunnel=0
  if [ "$ipv6" = 1 ]; then
    ipv6_paths
    ipv6_netcheck
  elif report=$(bounded_ts netcheck 2>/dev/null) && printf '%s\n' "$report" | grep -Eq 'UDP: true[[:space:]]*$'; then
    udp_ok=1
  fi
  if [ "$udp_ok" = 1 ]; then
    pass netcheck_pass
  else
    warn netcheck_warn
    if [ "$vpn" = on ] && [ "$routes_ok" = 1 ]; then
      warn killswitch_warn
    fi
  fi
  if [ "$action" = doctor ]; then doctor_hint; fi
  if [ "$json" = 1 ]; then
    json_report || return 2
  elif [ "$fail" != 0 ]; then
    msg verify_failed "$fail"
  elif [ "$warned" = 1 ]; then
    msg verify_warn
  else
    msg verify_ok
  fi
  [ "$fail" = 0 ]
}

case ${1:-check} in
 check) probe;;
 verify|doctor)
   action=$1
   shift
   strict=0 endpoint=0 ipv6=0 iface='' json=0 events='' advice='' mode=$action
   if [ "$action" = doctor ]; then strict=1 endpoint=1; fi
   for arg do
     case $arg in
       --ipv6) [ "$ipv6" = 0 ] || { usage >&2; exit 2; }; ipv6=1;;
       --json) [ "$json" = 0 ] || { usage >&2; exit 2; }; json=1;;
       --strict|--end-to-end)
         mode=${arg#--}
         [ "$endpoint" = 0 ] || { usage >&2; exit 2; }
         endpoint=1
         if [ "$arg" = --strict ]; then strict=1; fi;;
       auto|en*) [ -z "$iface" ] || { usage >&2; exit 2; }; iface=$arg;;
       *) usage >&2; exit 2;;
     esac
   done
   iface=${iface:-auto}
   case $iface in
     auto) :;;
     en*) case ${iface#en} in ''|*[!0-9]*) usage >&2; exit 2;; esac;;
     *) usage >&2; exit 2;;
   esac
   verify;;
 diagnose)
   msg diag_privacy
   msg diag_target "$HOST" "$PORT" "$PEER_IP"
   printf 'DNS + HTTPS: '; probe || :
   printf '%s ' "$(msg diag_https_no_dns)"; probe --resolve "$HOST:$PORT:$PEER_IP" || :
   msg diag_route_ping
   route -n get "$PEER_IP" || :
   bounded_ts ping --c 2 "$PEER_IP";;
 recover)
   if [ "$#" -gt 2 ] || { [ "$#" = 2 ] && [ "$2" != --reconnect ]; }; then usage >&2; exit 2; fi
   if probe; then exit 0; fi
   connection_failure || { msg recover_other_error >&2; exit 1; }
   if probe --resolve "$HOST:$PORT:$PEER_IP" || ! connection_failure; then
     msg recover_ip_inconclusive >&2; exit 1
   fi
   if [ "${2:-}" != --reconnect ] || [ -n "${SSH_CONNECTION+x}${SSH_CLIENT+x}${SSH_TTY+x}" ]; then
     msg recover_hint >&2; exit 1
   fi
   ts_online || { msg recover_ts_offline >&2; exit 1; }
   msg recover_reconnecting
   bounded_ts down || { msg recover_down_failed >&2; exit 1; }
   bounded_ts up || { msg recover_up_failed >&2; exit 1; }
   tries=5
   until ts_online; do
     [ "$tries" -gt 0 ] || { msg recover_still_offline >&2; exit 1; }
     tries=$((tries - 1)); sleep 2
   done
   i=0
   while [ "$i" -lt 6 ]; do probe && exit 0; i=$((i+1)); sleep 2; done
   exit 1;;
esac
