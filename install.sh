#!/bin/sh
# tailnet-awg-kit: установка в пять шагов. Ничего не делает без ответов пользователя или --yes.
# --dry-run только печатает план. Скрипт не читает ключи и не запускается от root: sudo он просит сам, по шагам.
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
# shellcheck source=tools/msg.sh disable=SC1091
. "$ROOT/tools/msg.sh"
server='' iface=auto pf='' awgconf='' yes=0 dry=0 adopt=0 autostart=0
# Catalog variables are looked up by name in msg(); shellcheck cannot see those uses.
# shellcheck disable=SC2034
{
msg_en_usage='Usage: sh install.sh [--server NAME:PORT:TS_IP] [--interface auto|enN] [--pf utunN] [--awg-conf FILE] [--yes] [--dry-run] [--awg-autostart] [--migrate | --adopt-stale]'
msg_en_usage_opt_server='  --server      optional: your HTTPS server by name, port and Tailscale IPv4'
msg_en_usage_opt_pf='  --pf utunN    advanced: dedicated PF anchor on the Tailscale tunnel'
msg_en_usage_opt_iface='  --interface   physical interface for the daemon (default auto)'
msg_en_usage_opt_awg='  --awg-conf    prepare an AmneziaVPN profile with the Tailscale exclusions from this .conf'
msg_en_usage_opt_default='  Default: repair only the routes the service created (recommended)'
msg_en_usage_opt_migrate='  --migrate     ask once about each matching route; --yes never answers for you'
msg_en_usage_opt_adopt='  --adopt-stale (advanced) also adopt stale routes with the same gateway and interface'
msg_en_usage_opt_yes='  --yes         no prompts (never enables --adopt-stale);  --dry-run  print the plan, change nothing'
msg_en_usage_opt_autostart='  --awg-autostart  advanced: optional root job, one attempt at boot (see FAQ)'
msg_en_q_autostart='Advanced, personal Mac only: install a root job to try starting AmneziaVPN service once at boot? Only if background activity is allowed. Recommended: no.'
msg_en_autostart_cmd='sudo KIT_LANG=%s sh awg-autostart.sh install'
msg_ru_usage='Использование: sh install.sh [--server ИМЯ:ПОРТ:TS_IP] [--interface auto|enN] [--pf utunN] [--awg-conf исходный.conf] [--yes] [--dry-run] [--awg-autostart] [--migrate | --adopt-stale]'
msg_ru_usage_opt_server='  --server      необязательно: HTTPS по имени, порту и IPv4 Tailscale'
msg_ru_usage_opt_pf='  --pf utunN    для опытных пользователей: отдельный якорь PF на туннеле Tailscale'
msg_ru_usage_opt_iface='  --interface   физический интерфейс для демона (по умолчанию auto)'
msg_ru_usage_opt_awg='  --awg-conf    подготовить профиль AmneziaVPN с исключениями Tailscale из этого .conf'
msg_ru_usage_opt_default='  По умолчанию: исправлять только свои маршруты (рекомендовано)'
msg_ru_usage_opt_migrate='  --migrate     разово спросить о каждом подходящем маршруте; --yes не отвечает за вас'
msg_ru_usage_opt_adopt='  --adopt-stale (для опытных пользователей) автоматически принимать устаревшие маршруты с тем же шлюзом и интерфейсом'
msg_ru_usage_opt_yes='  --yes         не включает --adopt-stale;  --dry-run  ничего не менять, только план'
msg_ru_usage_opt_autostart='  --awg-autostart  для опытных: отдельная задача root, одна попытка при загрузке (см. FAQ)'
msg_ru_q_autostart='Для опытных, только на личном Mac: установить задачу root для однократного запуска службы AmneziaVPN при загрузке? Только если фоновая работа разрешена. Рекомендуется: нет.'
msg_ru_autostart_cmd='sudo KIT_LANG=%s sh awg-autostart.sh install'
msg_en_would_do='  WOULD: %s'
msg_en_doing='  Doing: %s'
msg_en_no_tty='  (skipped, no terminal: %s; use --yes)'
msg_en_ask_prompt='  %s [y/n, default n]: '
msg_en_no_sudo='Run it without sudo: the script asks for the administrator password itself.'
msg_en_err_macos='macOS only.'
msg_en_err_curl='curl is required.'
msg_en_err_python='/usr/bin/python3 3.8 or newer is required.'
msg_en_ts_timeout='Tailscale status timed out.'
msg_ru_ts_timeout='Истекло время ожидания статуса Tailscale.'
msg_en_err_ts='Tailscale is not running or not signed in: open the app, sign in and retry.'
msg_en_title='tailnet-awg-kit: Tailscale + AmneziaVPN on one Mac'
msg_en_steps='Steps: optional HTTPS → server name → AmneziaVPN → service → verification.'
msg_en_err_service_state='Cannot determine the service state: launchctl print (code %s).'
msg_en_err_installed='The service is already installed. Changing the mode needs a reinstall. Nothing was changed.'
msg_en_err_migrate_tty='The one-time migration needs a terminal.'
msg_en_step1='1/5 HTTPS — optional; skip it for SSH, NAS and other apps'
msg_en_q_https='Set up a check of your own HTTPS server?'
msg_en_prompt_name='  Name: '
msg_en_prompt_port='  Port: '
msg_en_prompt_ip='  Tailscale IPv4: '
msg_en_save_conf='write %s (0600): HOST=%s PORT=%s PEER_IP=%s'
msg_en_step2='2/5 /etc/hosts — an optional workaround for DNS problems'
msg_en_hosts_present='  already pinned'
msg_en_q_hosts='Add «%s %s» to /etc/hosts (sudo)?'
msg_en_hosts_would='  WOULD: add an entry to %s'
msg_en_hosts_fail='[FAIL] /etc/hosts'
msg_en_reuse_conf='Reusing the existing local.conf. 2/5 /etc/hosts is left unchanged.'
msg_en_no_https='HTTPS is not set up. 2/5 /etc/hosts is left unchanged.'
msg_en_step3='3/5 AmneziaVPN — the Tailscale ranges must bypass the tunnel'
msg_en_ranges_v4='  100.64.0.0/10   fd7a:115c:a1e0::/48   192.200.0.0/24   199.165.136.0/24'
msg_en_ranges_v6='  2606:b740:49::/48   2606:b740:1::/48   (IPv6: control plane and logs)'
msg_en_prepare_profile='prepare %s from %s (keys and server are kept)'
msg_en_awg_import='  import %s into AmneziaVPN instead of the old profile and reconnect'
msg_en_q_show_awg='Show where to add the ranges in the AmneziaVPN app?'
msg_en_awg_where1='  Settings → Split tunneling → Sites → mode "all sites through the VPN, except selected" (Except sites)'
msg_en_awg_where2='  → add the ranges above → reconnect the VPN.'
msg_en_awg_where3='  Alternative — a profile with the exclusions: sh kit.sh setup original.conf new.conf'
msg_en_step4='4/5 Relay route daemon — at boot, on changes to monitored network files and every 5 minutes it repairs the routes to the Tailscale relays after an IP change'
msg_en_adopt_warning='  Automatic adoption (advanced users): matching stale routes may belong to someone else. They may be deleted when the service is removed.'
msg_en_migrate_note='  One-time migration: each route asks for confirmation. Then only the routes the service creates (recommended).'
msg_en_managed_note='  Only the routes the service creates (recommended). Automatic adoption: --adopt-stale (advanced users).'
msg_en_installed_elsewhere='  Service already installed. Mode unchanged. See the FAQ before updating from the matching version.'
msg_en_update_cmds='  Preview a Git upgrade if supported: sh upgrade.sh --dry-run. For ZIP or older versions see the wiki.'
msg_en_legacy='  Cannot verify the optional job. For the pre-release 60-second job see remove-legacy in the new FAQ. Do not run the old remover.'
msg_en_q_install='Install the daemon (sudo, interface %s)?'
msg_en_install_cmd='sudo KIT_LANG=%s sh relay/manage.sh install %s'
msg_en_skipped_daemon='  skipped: without the daemon the relay routes do not bypass the VPN and are not repaired after DHCP'
msg_en_step5='5/5 Verification'
msg_en_verify_cmd='sh kit.sh verify %s'
msg_en_verify_failed='Verification failed. Changes may have been kept. After fixing it, retry: sh kit.sh verify %s'
msg_en_plan_only='This is a plan: nothing was installed and no result checks ran.'
msg_en_finished='Required checks passed. After importing the profile or enabling the VPN, retry: sh kit.sh verify %s'
msg_en_next_title='Next steps:'
msg_en_next1='  1. Open AmneziaVPN → Settings → Split tunneling → Sites → mode "all sites through the VPN, except selected" → add the ranges from step 3/5 above one by one → reconnect the VPN. With the VPN on, check both lines [PASS] AmneziaVPN: (192.200.0.105 and 199.165.136.1) in step 3 below. These probes do not verify all six ranges.'
msg_en_next2='  2. Connect Tailscale from the menu bar if it is off.'
msg_en_next3='  3. Run: sh kit.sh verify %s'
msg_en_next4='  4. Try your app by Tailscale IP first, then by name.'
msg_ru_would_do='  БУДЕТ: %s'
msg_ru_doing='  Делаю: %s'
msg_ru_no_tty='  (пропущено, нет терминала: %s; используй --yes)'
msg_ru_ask_prompt='  %s [да/нет, по умолчанию нет]: '
msg_ru_no_sudo='Запускай без sudo: скрипт сам попросит пароль администратора там, где нужно.'
msg_ru_err_macos='Только macOS.'
msg_ru_err_curl='Нужен curl.'
msg_ru_err_python='Нужен /usr/bin/python3 >= 3.8.'
msg_ru_err_ts='Tailscale не запущен или нет входа: открой приложение, войди и повтори.'
msg_ru_title='tailnet-awg-kit: Tailscale + AmneziaVPN на одном Mac'
msg_ru_steps='Шаги: необязательный HTTPS → имя сервера → AmneziaVPN → служба → проверка.'
msg_ru_err_service_state='Не удалось определить состояние службы: launchctl print (код %s).'
msg_ru_err_installed='Служба уже установлена. Для смены режима нужна переустановка. Ничего не изменено.'
msg_ru_err_migrate_tty='Для разовой миграции нужен терминал'
msg_ru_step1='1/5 HTTPS — необязательно для SSH, NAS и других приложений'
msg_ru_q_https='Настроить проверку своего HTTPS-сервера?'
msg_ru_prompt_name='  Имя: '
msg_ru_prompt_port='  Порт: '
msg_ru_prompt_ip='  Tailscale IPv4: '
msg_ru_save_conf='записать %s (0600): HOST=%s PORT=%s PEER_IP=%s'
msg_ru_step2='2/5 /etc/hosts — необязательный обход проблем с DNS'
msg_ru_hosts_present='  уже закреплено'
msg_ru_q_hosts='Добавить «%s %s» в /etc/hosts (sudo)?'
msg_ru_hosts_would='  БУДЕТ: добавить запись в %s'
msg_ru_hosts_fail='[FAIL] /etc/hosts'
msg_ru_reuse_conf='Использую прежний local.conf. 2/5 /etc/hosts не меняю.'
msg_ru_no_https='HTTPS не настроен. 2/5 /etc/hosts не меняю.'
msg_ru_step3='3/5 AmneziaVPN — диапазоны Tailscale должны идти мимо туннеля'
msg_ru_ranges_v4='  100.64.0.0/10   fd7a:115c:a1e0::/48   192.200.0.0/24   199.165.136.0/24'
msg_ru_ranges_v6='  2606:b740:49::/48   2606:b740:1::/48   (IPv6: управление и журналы)'
msg_ru_prepare_profile='подготовить %s из %s (ключи и сервер сохраняются)'
msg_ru_awg_import='  импортируй %s в AmneziaVPN вместо старого профиля и переподключи'
msg_ru_q_show_awg='Показать, куда внести диапазоны в приложении AmneziaVPN?'
msg_ru_awg_where1='  Settings → Split tunneling → Sites → режим «все сайты через VPN, кроме выбранных» (Except sites)'
msg_ru_awg_where2='  → добавить диапазоны выше → переподключить AWG.'
msg_ru_awg_where3='  Альтернатива — профиль с исключениями: sh kit.sh setup исходный.conf новый.conf'
msg_ru_step4='4/5 Демон обходных маршрутов к реле Tailscale — при загрузке, при изменении отслеживаемых сетевых файлов и каждые 5 минут, чинит маршруты после смены IP'
msg_ru_adopt_warning='  Автопринятие (для опытных пользователей): подходящие устаревшие маршруты могут быть чужими. При удалении службы они могут быть удалены.'
msg_ru_migrate_note='  Разовая миграция: каждый маршрут потребует подтверждения. Затем только свои (рекомендовано).'
msg_ru_managed_note='  Только свои маршруты (рекомендовано). Автопринятие: --adopt-stale (для опытных пользователей).'
msg_ru_installed_elsewhere='  Служба уже установлена. Режим не изменён. Перед обновлением из каталога установленной версии сверьтесь с FAQ.'
msg_ru_update_cmds='  Для Git, если поддерживается: sh upgrade.sh --dry-run. Для ZIP и старых версий см. вики.'
msg_ru_legacy='  Не удалось проверить автозапуск. Для тестовой задачи с интервалом 60 секунд см. remove-legacy в новом FAQ. Не запускайте старый скрипт удаления.'
msg_ru_q_install='Установить демон (sudo, интерфейс %s)?'
msg_ru_install_cmd='sudo KIT_LANG=%s sh relay/manage.sh install %s'
msg_ru_skipped_daemon='  пропущено: без демона маршруты к реле не обходят AWG и не чинятся после DHCP'
msg_ru_step5='5/5 Проверка'
msg_ru_verify_cmd='sh kit.sh verify %s'
msg_ru_verify_failed='Проверка не пройдена. Изменения могли сохраниться. После исправления повтори: sh kit.sh verify %s'
msg_ru_plan_only='Это план: установка и проверки результата не выполнялись.'
msg_ru_finished='Обязательные проверки пройдены. После импорта профиля или включения AWG повтори: sh kit.sh verify %s'
msg_ru_next_title='Дальше:'
msg_ru_next1='  1. Открой AmneziaVPN → Settings → Split tunneling → Sites → режим «все сайты через VPN, кроме выбранных» → добавь по одному диапазоны из пункта 3/5 выше → переподключи VPN. При включённом VPN в шаге 3 ниже проверь обе строки [PASS] AWG: (192.200.0.105 и 199.165.136.1). Эти проверки не охватывают все шесть диапазонов.'
msg_ru_next2='  2. Включи Tailscale в меню macOS, если выключен.'
msg_ru_next3='  3. Выполни: sh kit.sh verify %s'
msg_ru_next4='  4. Открой своё приложение сначала по IP Tailscale, потом по имени.'
}
usage() {
  msg usage >&2
  for id in opt_server opt_iface opt_pf opt_awg opt_default opt_autostart opt_migrate opt_adopt opt_yes; do msg "usage_$id" >&2; done
}
while [ $# -gt 0 ]; do
  case $1 in
    --server|--interface|--pf|--awg-conf)
        case ${2-} in ''|-*) usage; exit 2;; esac
        case $1 in
          --server) server=$2;;
          --interface) iface=$2;;
          --pf)
            [ -z "$pf" ] || { usage; exit 2; }
            case $2 in utun*) pf=$2;; *) usage; exit 2;; esac
            case ${pf#utun} in ''|*[!0-9]*) usage; exit 2;; esac;;
          --awg-conf) awgconf=$2;;
        esac
        shift 2;;
    --migrate|--adopt-stale)
        if [ "$adopt" != 0 ]; then usage; exit 2; fi
        if [ "$1" = --migrate ]; then adopt=ask; else adopt=1; fi
        shift;;
    --yes) yes=1; shift;;
    --dry-run) dry=1; shift;;
    --awg-autostart) autostart=1; shift;;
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
  if [ "$dry" = 1 ]; then msg would_do "$what"; else msg doing "$what"; "$@"; fi
}
ask() {  # вопрос; --yes отвечает «да»; без терминала — «нет»
  [ "$yes" = 1 ] && return 0
  [ -t 0 ] || { msg no_tty "$1" >&2; return 1; }
  # Default IFS trims outer spaces/tabs. Literal Cyrillic works even in the C locale.
  printf '%s' "$(msg ask_prompt "$1")"; read -r r || r=''
  case "$r" in да|Да|дА|ДА|[yY]|[yY][eE][sS]) return 0;; *) return 1;; esac
}
# --- preflight -----------------------------------------------------------------------
if [ "$(id -u)" = 0 ] || [ "${KIT_FORCE_ROOT_CHECK:-}" = 1 ]; then
  say "$(msg no_sudo)" >&2; exit 1
fi
[ "$(uname -s)" = Darwin ] || { say "$(msg err_macos)" >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { say "$(msg err_curl)" >&2; exit 1; }
/usr/bin/python3 -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || { say "$(msg err_python)" >&2; exit 1; }
TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
if [ "${KIT_TEST:-}" = 1 ]; then
  case ${KIT_TEST_TS:-} in /*) TS=$KIT_TEST_TS;; *) msg err_ts >&2; exit 1;; esac
  [ -f "$TS" ] && [ -x "$TS" ] && [ ! -L "$TS" ] || { msg err_ts >&2; exit 1; }
elif command -v tailscale >/dev/null 2>&1; then TS=tailscale; fi
TAILSCALE_BE_CLI=1 /usr/bin/python3 -I -c '
import json, subprocess, sys
try:
    r = subprocess.run([sys.argv[1], "status", "--json"], timeout=3,
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if r.returncode or json.loads(r.stdout).get("BackendState") != "Running":
        sys.exit(sys.argv[2])
except subprocess.TimeoutExpired:
    sys.exit(sys.argv[3])
except (OSError, ValueError, AttributeError):
    sys.exit(sys.argv[2])' "$TS" "$(msg err_ts)" "$(msg ts_timeout)" || exit 1

say "$(msg title)"
say "$(msg steps)"
conf="${KIT_CONF_DIR:-$ROOT}/local.conf"
hosts=${KIT_HOSTS_FILE:-/etc/hosts}
unset KIT_CONFIG
service_present() {
  if launchctl print system/local.tailnet-kit.relays >/dev/null 2>&1; then
    return 0
  else
    rc=$?
    [ "$rc" = 113 ] && return 1
    say "$(msg err_service_state "$rc")" >&2
    exit 2
  fi
}
if [ "$dry" = 0 ] && service_present && { [ "$adopt" != 0 ] || [ -n "$pf" ]; }; then
  say "$(msg err_installed)" >&2; exit 2
fi
if [ "$adopt" = ask ] && [ "$dry" = 0 ] && ! [ -t 0 ]; then
  say "$(msg err_migrate_tty)" >&2; exit 2
fi
sh "$ROOT/awg-autostart.sh" check-compatible || { msg legacy >&2; exit 2; }
if [ "$autostart" = 1 ] || { [ "$yes" = 0 ] && [ -t 0 ] && ask "$(msg q_autostart)"; }; then
  autostart=1
  sh "$ROOT/awg-autostart.sh" install --dry-run >/dev/null || exit 2
fi
if [ -n "$awgconf" ]; then
  out="${awgconf%.[cC][oO][nN][fF]}-split.conf"
  /usr/bin/python3 -I "$ROOT/profile.py" --check "$awgconf" "$out" || exit 2
fi
say "$(msg step1)"
if [ -z "$server" ] && [ "$yes" = 0 ] && [ -t 0 ] && ask "$(msg q_https)"; then
  printf '%s' "$(msg prompt_name)"; IFS= read -r h || exit 2
  printf '%s' "$(msg prompt_port)"; IFS= read -r p || exit 2
  printf '%s' "$(msg prompt_ip)"; IFS= read -r i || exit 2
  server="$h:$p:$i"
fi
if [ -n "$server" ]; then
  HOST=${server%%:*}; rest=${server#*:}; PORT=${rest%%:*}; PEER_IP=${rest#*:}
  /usr/bin/python3 -I "$ROOT/config.py" validate "$HOST" "$PORT" "$PEER_IP" || exit 2
  pin=$(/usr/bin/python3 -I "$ROOT/config.py" pin-plan "$hosts" "$HOST" "$PEER_IP") || exit 2
  plan_or_run "$(msg save_conf "$conf" "$HOST" "$PORT" "$PEER_IP")" \
    /usr/bin/python3 -I "$ROOT/config.py" save "$conf" "$HOST" "$PORT" "$PEER_IP"
  export KIT_CONFIG="$conf"
  say "$(msg step2)"
  if [ "$pin" = present ]; then
    say "$(msg hosts_present)"
  elif ask "$(msg q_hosts "$PEER_IP" "$HOST")"; then
    line="# tailnet-awg-kit: имя сервера для работы под AmneziaVPN
$PEER_IP $HOST"
    if [ "$dry" = 1 ]; then
      msg hosts_would "$hosts"
    else
      if [ "$hosts" = /etc/hosts ]; then
        printf '\n%s\n' "$line" | sudo /usr/bin/tee -a /etc/hosts >/dev/null
      else
        printf '\n%s\n' "$line" >> "$hosts"
      fi
      pin=$(/usr/bin/python3 -I "$ROOT/config.py" pin "$hosts" "$HOST" "$PEER_IP") || exit 4
      [ "$pin" = present ] || { say "$(msg hosts_fail)"; exit 4; }
    fi
  fi
elif [ -e "$conf" ] || [ -L "$conf" ]; then
  /usr/bin/python3 -I "$ROOT/config.py" read "$conf" >/dev/null || exit 2
  export KIT_CONFIG="$conf"
  say "$(msg reuse_conf)"
else
  say "$(msg no_https)"
fi
say ''
# --- 3. Исключения AmneziaVPN --------------------------------------------------------
say "$(msg step3)"
say "$(msg ranges_v4)"
say "$(msg ranges_v6)"
if [ -n "$awgconf" ]; then
  plan_or_run "$(msg prepare_profile "$out" "$awgconf")" sh "$ROOT/kit.sh" setup "$awgconf" "$out"
  say "$(msg awg_import "$out")"
elif ask "$(msg q_show_awg)"; then
  say "$(msg awg_where1)"
  say "$(msg awg_where2)"
  say "$(msg awg_where3)"
fi
if [ "$autostart" = 1 ]; then
  plan_or_run "$(msg autostart_cmd "$KIT_LANG_CODE")" sudo "KIT_LANG=$KIT_LANG_CODE" sh "$ROOT/awg-autostart.sh" install
fi
say ''
# --- 4. Демон ------------------------------------------------------------------------
say "$(msg step4)"
set -- "$iface"
if [ -n "$pf" ]; then set -- "$@" --pf "$pf"; fi
if [ "$adopt" = 1 ]; then
  say "$(msg adopt_warning)"
  set -- "$@" --adopt-stale
elif [ "$adopt" = ask ]; then
  say "$(msg migrate_note)"
  set -- "$@" --migrate
else
  say "$(msg managed_note)"
fi
if service_present; then
  say "$(msg installed_elsewhere)"
  say "$(msg update_cmds)"
  if [ "$dry" = 0 ] && { [ "$adopt" != 0 ] || [ -n "$pf" ]; }; then exit 2; fi
elif ask "$(msg q_install "$iface")"; then
  plan_or_run "$(msg install_cmd "$KIT_LANG_CODE" "$*")" sudo "KIT_LANG=$KIT_LANG_CODE" sh "$ROOT/relay/manage.sh" install "$@"
else
  say "$(msg skipped_daemon)"
fi
say ''
# --- 5. Проверка ---------------------------------------------------------------------
say "$(msg step5)"
if ! plan_or_run "$(msg verify_cmd "$iface")" sh "$ROOT/kit.sh" verify "$iface"; then
  say "$(msg verify_failed "$iface")" >&2
  exit 4
fi
if [ "$dry" = 1 ]; then
  say "$(msg plan_only)"
else
  say "$(msg finished "$iface")"
fi
say "$(msg next_title)"
say "$(msg next1)"
say "$(msg next2)"
say "$(msg next3 "$iface")"
say "$(msg next4)"
