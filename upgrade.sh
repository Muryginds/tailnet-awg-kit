#!/bin/sh
# tailnet-awg-kit: обновление из этого каталога в безопасном порядке.
# git fetch и проверка → удаление службы её же файлами → fast-forward → sh install.sh --yes.
# --dry-run показывает план без записи. Профиль проверяется локально, без вывода ключей.
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd -P)
# shellcheck source=tools/msg.sh disable=SC1091
. "$ROOT/tools/msg.sh"
dry=0 mode='' reconfigure=0 iface='' pf=''
# Catalog variables are looked up by name in msg(); shellcheck cannot see those uses.
# shellcheck disable=SC2034
{
msg_en_events='Cannot rule out the network observer. Check sh relay/manage.sh events-status. Disable it with events-off before upgrading, then re-enable if needed.'
msg_ru_events='Не исключено наличие наблюдателя сети. Проверьте sh relay/manage.sh events-status. Перед обновлением отключите его через events-off, затем при необходимости включите снова.'
msg_en_usage='Usage: sh upgrade.sh [--dry-run] [install.sh options]'
msg_en_usage_desc='  Fetch and check the upstream commit, remove the service with its own files, fast-forward, then run sh install.sh --yes.'
msg_en_usage_opt_dry='  --dry-run   show the detected state and the plan; change nothing'
msg_en_no_mac='macOS only.'
msg_en_no_sudo='Run without sudo: the script asks for the administrator password itself, in step 1.'
msg_en_migrate_tty='The one-time migration needs a terminal.'
msg_en_bad_profile='Check --awg-conf: the input must be readable and the new -split.conf must not already exist.'
msg_en_bad_conf='Cannot replace local.conf. Check the file type and directory permissions.'
msg_en_not_git='This directory is not a git checkout: update the files the way you did the first time, or clone again and run sh install.sh.'
msg_en_dirty='Uncommitted changes in this directory: commit them or set them aside with git stash first. Nothing was changed.'
msg_en_state_identical='Installed service: found, installed from this directory.'
msg_en_autostart='Cannot confirm absence of the optional job. Check sh awg-autostart.sh status and see the FAQ. For the old 60-second job, run sh awg-autostart.sh remove-legacy --dry-run only from a separate copy of the new version.'
msg_ru_autostart='Не подтверждено отсутствие автозапуска. Проверьте вывод sh awg-autostart.sh status и прочитайте FAQ. Для старой задачи с интервалом 60 секунд запускайте sh awg-autostart.sh remove-legacy --dry-run только из отдельной копии новой версии.'
msg_en_job_present='Optional job found. From this checkout, with local backup access, preview sh awg-autostart.sh remove --dry-run. Only if successful, to keep the job after upgrading:
sudo KIT_LANG=%s sh awg-autostart.sh remove && sh upgrade.sh && sh install.sh --awg-autostart'
msg_ru_job_present='Обнаружен автозапуск. Локально, с запасным доступом, из этого каталога проверьте sh awg-autostart.sh remove --dry-run. Только после успешной проверки, чтобы снова включить задачу после обновления:
sudo KIT_LANG=%s sh awg-autostart.sh remove && sh upgrade.sh && sh install.sh --awg-autostart'
msg_en_state_foreign='Installed service: found, installed from ANOTHER directory.'
msg_en_state_absent='Installed service: not found (step 1 is skipped).'
msg_en_upstream='Use a local branch tracking a remote branch in a git clone. Nothing was removed.'
msg_en_unsafe='Cannot safely fast-forward. Check git status, the upstream history and local files. Nothing was removed.'
msg_en_fetch_failed='git fetch failed for the upstream branch. Nothing was removed.'
msg_en_preflight='Before removal: git fetch and a fast-forward check (skipped in --dry-run).'
msg_en_unchanged='Already up to date; checks passed. The service was not replaced.'
msg_ru_unchanged='Версия актуальна, проверки пройдены. Службу не переустанавливали.'
msg_en_check_failed='Cannot confirm the existing installation. The service was not replaced. Check the installed plist and run sh kit.sh verify with its interface.'
msg_ru_check_failed='Не удалось подтвердить исправность установки. Службу не заменяли. Проверь установленный plist и выполни sh kit.sh verify с его интерфейсом.'
msg_en_conditional='With no new commit or configuration request, verify the existing installation instead of steps 1–3.'
msg_ru_conditional='Если нет нового коммита и изменений параметров, вместо шагов 1–3 проверяем текущую установку.'
msg_en_plan1='1. Remove the relay route service (sudo).'
msg_en_plan2='2. Update the files to the checked commit: git merge --ff-only.'
msg_en_plan3='3. Run: sh install.sh --yes%s'
msg_en_foreign='This is not the directory the service was installed from. Run the upgrade from that directory: the service must be removed with its own files before they are replaced.'
msg_en_remove_failed='The service was not removed (exit code %s); the working files were not replaced. Fix the error above and run the upgrade again.'
msg_en_candidate='Cannot validate the fetched candidate. Nothing was removed.'
msg_ru_candidate='Не прошла проверка полученной версии. Ничего не удалено.'
msg_en_restored='Upgrade failed. Previous revision and relay service restored and verified. Check any requested configuration changes separately.'
msg_ru_restored='Обновление не удалось. Предыдущая версия и служба маршрутов восстановлены и проверены. Отдельно проверьте запрошенные изменения настроек.'
msg_en_manual='Upgrade failed: manual recovery required. Check git status and the service before retrying. Previous commit: %s.'
msg_ru_manual='Сбой обновления: требуется ручное восстановление. Проверьте git status и состояние службы до повтора. Исходный коммит: %s.'
msg_en_checkout_changed='Cannot verify HEAD and the working tree. Inspect git status and git log before retrying. Installation not started.'
msg_ru_checkout_changed='Не удалось подтвердить HEAD и состояние файлов. Перед повтором проверьте git status и git log. Установка не запускалась.'
msg_en_merge_failed_noservice='Files were not updated: git merge --ff-only failed. Nothing was removed. Fix git and run sh upgrade.sh again, or run sh install.sh --yes with the current files.'
msg_en_dry_done='This is a plan: nothing was removed, updated or installed.'
msg_ru_usage='Использование: sh upgrade.sh [--dry-run] [параметры install.sh]'
msg_ru_usage_desc='  Загружает и проверяет коммит upstream, удаляет службу её же файлами, обновляет файлы без слияния веток и запускает sh install.sh --yes.'
msg_ru_usage_opt_dry='  --dry-run   показать состояние и план; ничего не менять'
msg_ru_no_mac='Только macOS.'
msg_ru_no_sudo='Запускай без sudo: пароль администратора скрипт попросит сам, на шаге 1.'
msg_ru_migrate_tty='Для разовой миграции нужен терминал.'
msg_ru_bad_profile='Проверь --awg-conf: исходный файл должен быть доступен для чтения, а новый -split.conf не должен существовать.'
msg_ru_bad_conf='Не удастся заменить local.conf. Проверь тип файла и права на каталог.'
msg_ru_not_git='Этот каталог не git-копия: обнови файлы так же, как в первый раз, или склонируй заново и выполни sh install.sh.'
msg_ru_dirty='В этом каталоге есть незакоммиченные изменения: сначала закоммить их или спрячь через git stash. Ничего не изменено.'
msg_ru_state_identical='Установленная служба: найдена, установлена из этого каталога.'
msg_ru_state_foreign='Установленная служба: найдена, установлена из ДРУГОГО каталога.'
msg_ru_state_absent='Установленная служба: не найдена (шаг 1 пропускается).'
msg_ru_upstream='Нужна локальная ветка git, отслеживающая ветку удалённого репозитория. Ничего не удалено.'
msg_ru_unsafe='Безопасное обновление fast-forward невозможно. Проверь git status, историю upstream и локальные файлы. Ничего не удалено.'
msg_ru_fetch_failed='Не удалось выполнить git fetch для ветки upstream. Ничего не удалено.'
msg_ru_preflight='До удаления: git fetch и проверка fast-forward (пропускаются при --dry-run).'
msg_ru_plan1='1. Удалить службу обходных маршрутов к реле (sudo).'
msg_ru_plan2='2. Обновить файлы до проверенного коммита: git merge --ff-only.'
msg_ru_plan3='3. Выполнить: sh install.sh --yes%s'
msg_ru_foreign='Служба установлена не из этого каталога. Запусти обновление из него: службу нужно удалить её же файлами до замены.'
msg_ru_remove_failed='Служба не удалена (код %s); файлы не заменены. Исправь ошибку выше и повтори обновление.'
msg_ru_merge_failed_noservice='Файлы не обновлены: git merge --ff-only завершился ошибкой. Ничего не удалено. Исправь git и повтори sh upgrade.sh или выполни sh install.sh --yes с текущими файлами.'
msg_ru_dry_done='Это план: ничего не удалено, не обновлено и не установлено.'
}
usage() {
  msg usage >&2
  msg usage_desc >&2
  msg usage_opt_dry >&2
}
# Rotate validated install options to the end, preserving argument boundaries and order.
i=0
while [ "$i" -lt "$#" ]; do
  case $1 in
    --dry-run) dry=1; shift;;
    -h|--help) usage; exit 0;;
    --server|--interface|--pf|--awg-conf)
      reconfigure=1
      [ "$(($# - i))" -ge 2 ] || { usage; exit 2; }
      case $2 in ''|-*) usage; exit 2;; esac
      case $1 in
        --pf)
          [ -z "$pf" ] || { usage; exit 2; }
          case $2 in utun*) pf=$2;; *) usage; exit 2;; esac
          case ${pf#utun} in ''|*[!0-9]*) usage; exit 2;; esac;;
        --interface)
          iface=$2
          case $2 in
            auto) :;;
            en*) case ${2#en} in ''|*[!0-9]*) usage; exit 2;; esac;;
            *) usage; exit 2;;
          esac;;
        --awg-conf)
          out="${2%.[cC][oO][nN][fF]}-split.conf"
          [ -f "$2" ] && [ -r "$2" ] && [ ! -e "$out" ] && [ ! -L "$out" ] && [ -w "$(dirname "$out")" ] ||
            { msg bad_profile >&2; exit 2; };;
      esac
      set -- "$@" "$1" "$2"; shift 2; i=$((i + 2));;
    --yes|--migrate|--adopt-stale)
      if [ "$1" != --yes ]; then
        [ -z "$mode" ] || { usage; exit 2; }
        reconfigure=1
        mode=$1
      fi
      set -- "$@" "$1"; shift; i=$((i + 1));;
    *) usage; exit 2;;
  esac
done
# --- preflight -----------------------------------------------------------------------
[ "$(uname -s)" = Darwin ] || { msg no_mac >&2; exit 1; }
[ "$(id -u)" != 0 ] || { msg no_sudo >&2; exit 1; }
if [ "$mode" = --migrate ] && [ "$dry" = 0 ] && ! [ -t 0 ]; then
  msg migrate_tty >&2; exit 2
fi
conf_dir=${KIT_CONF_DIR:-$ROOT}
conf=$conf_dir/local.conf
# Validate every occurrence after the root guard. Only the last one is saved by install.sh.
prev='' host=''
for arg do
  if [ "$prev" = --server ]; then
    host=${arg%%:*}; rest=${arg#*:}; port=${rest%%:*}; ip=${rest#*:}
    python3 -I "$ROOT/config.py" validate "$host" "$port" "$ip" || exit 2
  elif [ "$prev" = --awg-conf ]; then
    python3 -I "$ROOT/profile.py" --check "$arg" "${arg%.[cC][oO][nN][fF]}-split.conf" || exit 2
  fi
  prev=$arg
done
if [ -n "$host" ]; then
  python3 -I "$ROOT/config.py" pin-plan "${KIT_HOSTS_FILE:-/etc/hosts}" "$host" "$ip" >/dev/null || exit 2
  if [ -L "$conf" ] || { [ -e "$conf" ] && [ ! -f "$conf" ]; } || [ ! -d "$conf_dir" ] || [ ! -w "$conf_dir" ]; then
    msg bad_conf >&2; exit 2
  fi
elif [ -e "$conf" ] || [ -L "$conf" ]; then
  python3 -I "$ROOT/config.py" read "$conf" >/dev/null || exit 2
fi
git=git
installed=/Library/PrivilegedHelperTools/local.tailnet-kit.relays.py
manage_sh=$ROOT/relay/manage.sh
install_sh=$ROOT/install.sh
if [ "${KIT_TEST:-}" = 1 ]; then  # test seams, never without KIT_TEST=1
  git=${KIT_GIT:-$git}
  installed=${KIT_INSTALLED_SYNC:-$installed}
  manage_sh=${KIT_MANAGE:-$manage_sh}
  install_sh=${KIT_INSTALL:-$install_sh}
fi
repo() { GIT_OPTIONAL_LOCKS=0 GIT_NO_LAZY_FETCH=1 "$git" -C "$ROOT" "$@"; }
refuse() { msg "$@" >&2; exit 2; }
# Git also discovers enclosing repositories when the kit was unpacked from a ZIP.
tree=$(repo rev-parse --show-toplevel 2>/dev/null) && [ "$tree" = "$ROOT" ] || refuse not_git
repo ls-files --error-unmatch -- upgrade.sh install.sh relay/sync.py >/dev/null 2>&1 || refuse not_git
# `git diff --quiet` quietly rewrites the index when only a file's time changed. `git status`
# under GIT_OPTIONAL_LOCKS=0 (see repo()) reports the same tracked changes and writes nothing.
# Untracked files are not changes: the kit leaves local profiles alone by default.
dirty=$(repo status --porcelain --untracked-files=no) || refuse dirty
[ -z "$dirty" ] || refuse dirty
git_dir=$(repo rev-parse --absolute-git-dir) || refuse not_git
for marker in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-apply rebase-merge sequencer index.lock; do
  [ ! -e "$git_dir/$marker" ] || refuse unsafe
done
branch=$(repo symbolic-ref -q HEAD) || refuse upstream
case $branch in refs/heads/*) :;; *) refuse upstream;; esac
remote=$(repo for-each-ref --format='%(upstream:remotename)' "$branch") || refuse upstream
remote_ref=$(repo for-each-ref --format='%(upstream:remoteref)' "$branch") || refuse upstream
case $remote in ''|.) refuse upstream;; esac
case $remote_ref in refs/heads/*) :;; *) refuse upstream;; esac
repo rev-parse --verify '@{upstream}^{commit}' >/dev/null 2>&1 || refuse upstream
# Updating this checkout would strand the version-matched optional job.
if [ "$dry" = 0 ] && [ -d "${installed%/*}" ]; then
  # Keep the descriptor open across fetch, removal and fast-forward. The unprivileged
  # upgrader takes no ownership of any files and never needs to create a lock file.
  # No directory => no installed helper or optional job to lock against; skip the lock.
  exec 9<"${installed%/*}"
  python3 -I -B "$ROOT/relay/autostart.py" --lock-upgrade || refuse autostart
fi
# The optional observer pins the installed helper and plist. Never strand or silently
# disable it on update. events-on must take a shared lock on the directory above.
events_absent() {
  observer=/Library/PrivilegedHelperTools/local.tailnet-kit.events.py
  observer_plist=/Library/LaunchDaemons/local.tailnet-kit.events.plist
  if [ "${KIT_TEST:-}" = 1 ]; then
    observer=$KIT_CONF_DIR/events.py; observer_plist=$KIT_CONF_DIR/events.plist
  fi
  [ ! -e "$observer" ] && [ ! -L "$observer" ] && [ ! -e "$observer_plist" ] && [ ! -L "$observer_plist" ] || return 1
  if launchctl print system/local.tailnet-kit.events >/dev/null 2>&1; then return 1
  else [ "$?" = 113 ] || return 1; fi
}
events_absent || refuse events
sh "$ROOT/awg-autostart.sh" check-absent || {
  [ "$?" = 3 ] && refuse job_present "$KIT_LANG_CODE"
  refuse autostart
}
# The installed helper is a copy of relay/sync.py. Equal files: this is the tree the service was
# installed from, so its own manage.sh can remove it. Different files: removal from here would be refused.
state=absent
if [ -e "$installed" ]; then
  if cmp -s "$installed" "$ROOT/relay/sync.py"; then state=identical; else state=foreign; fi
fi
plist=/Library/LaunchDaemons/local.tailnet-kit.relays.plist
if [ "${KIT_TEST:-}" = 1 ]; then plist=${KIT_INSTALLED_PLIST:-}; fi
job_absent() {
  if launchctl print system/local.tailnet-kit.relays >/dev/null 2>&1; then return 1
  else [ "$?" = 113 ] || return 1; fi
}
installed_options() {
  [ -f "$installed" ] && [ ! -L "$installed" ] && [ -f "$plist" ] && [ ! -L "$plist" ] &&
    cmp -s "$installed" "$ROOT/relay/sync.py" || return 1
  python3 -I -c '
import plistlib, re, sys
with open(sys.argv[1], "rb") as f:
    expected = plistlib.load(f)
with open(sys.argv[2], "rb") as f:
    job = plistlib.load(f)
args = job["ProgramArguments"]
if not re.fullmatch(r"auto|en[0-9]+", args[4]):
    sys.exit(1)
expected["ProgramArguments"][4] = args[4]
index = 5
if args[5:6] == ["--pf"]:
    if len(args) < 7 or not re.fullmatch(r"utun[0-9]+", args[6]):
        sys.exit(1)
    expected["ProgramArguments"][5:5] = ["--pf", args[6]]
    index = 7
if args[index:index + 1] == ["--adopt-stale"]:
    expected["ProgramArguments"].insert(index, "--adopt-stale")
if plistlib.dumps(job) != plistlib.dumps(expected):
    sys.exit(1)
print(args[4], args[6] if index == 7 else "", int("--adopt-stale" in args), sep=":")' "$ROOT/relay/job.plist" "$plist"
}
# Inherit only the validated persistent arguments, never the one-shot migration.
if [ "$state" = identical ]; then
  previous=$(installed_options 2>/dev/null) || refuse check_failed
  IFS=: read -r dev old_pf old_adopt <<EOF
$previous
EOF
  if [ -z "$iface" ]; then
    iface=$dev
    if [ "$dev" != auto ]; then set -- "$@" --interface "$dev"; fi
  fi
  if [ -z "$pf" ] && [ -n "$old_pf" ]; then pf=$old_pf; set -- "$@" --pf "$pf"; fi
  if [ -z "$mode" ] && [ "$old_adopt" = 1 ]; then set -- "$@" --adopt-stale; fi
elif [ "$state" = absent ]; then
  if [ -L "$installed" ] || [ -e "$plist" ] || [ -L "$plist" ] || ! job_absent; then refuse check_failed; fi
fi
args=''
if [ $# -gt 0 ]; then args=" $*"; fi
msg "state_$state"
msg preflight
if [ "$state" = identical ] && [ "$reconfigure" = 0 ]; then msg conditional; fi
msg plan1
msg plan2
msg plan3 "$args"
if [ "$dry" = 1 ]; then
  [ "$state" != foreign ] || msg foreign  # the plan reports the refusal instead of stopping on it
  msg dry_done
  exit 0
fi
[ "$state" != foreign ] || { msg foreign >&2; exit 2; }
# Exercise the current installer's read-only prerequisites (including Tailscale)
# before removing anything. Do not print the install plan with private addresses.
sh "$install_sh" --dry-run --yes "$@" >/dev/null || exit 2
# Fetch the specific branch: a deleted remote branch may still have a stale tracking ref.
# Pin the result before removal; never pull again after the service has stopped.
repo fetch --no-tags --no-recurse-submodules -- "$remote" "$remote_ref" || refuse fetch_failed
target=$(repo rev-parse --verify 'FETCH_HEAD^{commit}') || refuse fetch_failed
tracking=$(repo rev-parse --verify '@{upstream}^{commit}') || refuse upstream
[ "$target" = "$tracking" ] || refuse unsafe
repo merge-base --is-ancestor HEAD "$target" || refuse unsafe
repo cat-file -e "$target:install.sh" || refuse unsafe
# A missing helper still needs installation. Never infer a repair request from
# a failed health check or guess auto for a job pinned to a physical interface.
current=$(repo rev-parse --verify 'HEAD^{commit}') || refuse unsafe
if [ "$state" = identical ] && [ "$reconfigure" = 0 ] && [ "$current" = "$target" ]; then
  unset KIT_CONFIG
  sh "$ROOT/kit.sh" verify "$dev" || refuse check_failed
  msg unchanged
  exit 0
fi
# The tree is clean, yet an entry whose time alone changed still looks stale to read-tree and
# merge. Refresh the cached stat data first: the only write to the index, done after the fetch.
repo update-index --refresh >/dev/null || refuse unsafe
repo read-tree --dry-run -m -u HEAD "$target" || refuse unsafe
# read-tree permits overwriting ignored files (the kit ignores local profiles by default).
# Check added paths and their parents too. Refuse Git-quoted paths rather than decoding them.
paths_free() {
  added=$(repo -c core.quotePath=false diff --no-renames --name-only --diff-filter=A HEAD "$1" --) || return 1
  while IFS= read -r path; do
    case $path in '') continue;; \"*) return 1;; esac
    [ ! -e "$ROOT/$path" ] && [ ! -L "$ROOT/$path" ] || return 1
    while [ "${path%/*}" != "$path" ]; do
      path=${path%/*}
      [ ! -L "$ROOT/$path" ] || return 1
      [ ! -e "$ROOT/$path" ] || [ -d "$ROOT/$path" ] || return 1
    done
  done <<EOF
$added
EOF
}
paths_free "$target" || refuse unsafe
# Stage only regular blobs from the pinned commit. Keep the helper lock through recovery.
python3 -I -B "$ROOT/tools/upgrade.py" "$ROOT" "$git" "$target" "$conf_dir" "${iface:-auto}" "$pf" "$@" || refuse candidate
clean_at() {
  ref=$(repo symbolic-ref -q HEAD) && [ "$ref" = "$branch" ] &&
    head=$(repo rev-parse --verify 'HEAD^{commit}') && [ "$head" = "$1" ] &&
    changes=$(repo status --porcelain --untracked-files=no) && [ -z "$changes" ] || return 1
  for marker in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-apply rebase-merge sequencer index.lock; do
    [ ! -e "$git_dir/$marker" ] || return 1
  done
}
recover() {
  # Never stop a surviving replacement or overwrite an uncertain/partial installation.
  [ ! -e "$installed" ] && [ ! -L "$installed" ] && [ ! -e "$plist" ] && [ ! -L "$plist" ] || return 1
  job_absent || return 1
  head=$(repo rev-parse --verify 'HEAD^{commit}') || return 1
  if [ "$head" != "$current" ]; then
    clean_at "$target" || return 1
    # An ignored file may now occupy a path that disappeared in the new revision.
    paths_free "$current" || return 1
    clean_at "$target" || return 1
    python3 -I -B "$ROOT/tools/upgrade.py" --restore-branch "$ROOT" "$git" "$branch" "$target" "$current" || return 1
  fi
  clean_at "$current" || return 1
  set -- "$dev"
  if [ -n "$old_pf" ]; then set -- "$@" --pf "$old_pf"; fi
  if [ "$old_adopt" = 1 ]; then set -- "$@" --adopt-stale; fi
  sudo "KIT_LANG=$KIT_LANG_CODE" sh "$manage_sh" install "$@" || return 1
  restored=$(installed_options 2>/dev/null) && [ "$restored" = "$previous" ] || return 1
  unset KIT_CONFIG
  sh "$ROOT/kit.sh" verify "$dev"
}
# Parse the complete transaction before Git replaces this very script.
apply_update() {
  events_absent || refuse events
  clean_at "$current" || refuse unsafe
  if [ "$state" = identical ]; then
    observed=$(installed_options 2>/dev/null) && [ "$observed" = "$previous" ] || refuse check_failed
    sudo "KIT_LANG=$KIT_LANG_CODE" sh "$manage_sh" remove || { rc=$?; msg remove_failed "$rc" >&2; exit "$rc"; }
  fi
  rc=2
  problem=checkout_changed
  if clean_at "$current"; then
    if repo merge --ff-only --no-overwrite-ignore "$target"; then
      if clean_at "$target"; then
        sh "$install_sh" --yes "$@" && return 0
        rc=$?
        problem=''
      fi
    elif clean_at "$current"; then
      problem=merge_failed_noservice
    fi
  fi
  if [ "$state" = identical ]; then
    if recover; then msg restored >&2; else msg manual "$current" >&2; fi
  elif [ -n "$problem" ]; then
    msg "$problem" >&2
  fi
  exit "$rc"
}
apply_update "$@"
