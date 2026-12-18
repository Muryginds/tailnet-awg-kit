#!/bin/sh
# tailnet-awg-kit: обновление из этого каталога в безопасном порядке.
# 1) удалить службу её же файлами (sudo), 2) git pull --ff-only, 3) sh install.sh --yes.
# --dry-run показывает состояние и план, ничего не меняя. Скрипт не читает ключи и не запускается от root.
set -eu
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
# shellcheck source=tools/msg.sh disable=SC1091
. "$ROOT/tools/msg.sh"
dry=0
# Catalog variables are looked up by name in msg(); shellcheck cannot see those uses.
# shellcheck disable=SC2034
{
msg_en_usage='Usage: sh upgrade.sh [--dry-run] [install.sh options]'
msg_en_usage_desc='  Upgrades the kit from this directory: remove the service with its own files, git pull --ff-only, then sh install.sh --yes.'
msg_en_usage_opt_dry='  --dry-run   show the detected state and the plan; change nothing'
msg_en_no_mac='macOS only.'
msg_en_no_sudo='Run without sudo: the script asks for the administrator password itself, in step 1.'
msg_en_not_git='This directory is not a git checkout: update the files the way you did the first time, or clone again and run sh install.sh.'
msg_en_dirty='Uncommitted changes in this directory: commit them or set them aside with git stash first. Nothing was changed.'
msg_en_state_identical='Installed service: found, installed from this directory.'
msg_en_state_foreign='Installed service: found, installed from ANOTHER directory.'
msg_en_state_absent='Installed service: not found (step 1 is skipped).'
msg_en_plan1='1. Remove the relay route service (sudo).'
msg_en_plan2='2. Update the files: git pull --ff-only.'
msg_en_plan3='3. Run: sh install.sh --yes%s'
msg_en_foreign='This is not the directory the service was installed from. Run the upgrade from that directory: the service must be removed with its own files before they are replaced.'
msg_en_remove_failed='The service was not removed (exit code %s); nothing else was changed. Fix the error above and run the upgrade again.'
msg_en_pull_failed='Files were not updated: git pull --ff-only failed. The service was already removed in step 1. Run sh install.sh --yes to reinstall it from the current files, or fix git and run sh upgrade.sh again.'
msg_en_pull_failed_noservice='Files were not updated: git pull --ff-only failed. Nothing was removed. Fix git and run sh upgrade.sh again, or run sh install.sh --yes with the current files.'
msg_en_dry_done='This is a plan: nothing was removed, updated or installed.'
msg_ru_usage='Использование: sh upgrade.sh [--dry-run] [параметры install.sh]'
msg_ru_usage_desc='  Обновляет набор из этого каталога: удаляет службу её же файлами, делает git pull --ff-only, затем sh install.sh --yes.'
msg_ru_usage_opt_dry='  --dry-run   показать состояние и план; ничего не менять'
msg_ru_no_mac='Только macOS.'
msg_ru_no_sudo='Запускай без sudo: пароль администратора скрипт попросит сам, на шаге 1.'
msg_ru_not_git='Этот каталог не git-копия: обнови файлы так же, как в первый раз, или склонируй заново и выполни sh install.sh.'
msg_ru_dirty='В этом каталоге есть незакоммиченные изменения: сначала закоммить их или спрячь через git stash. Ничего не изменено.'
msg_ru_state_identical='Установленная служба: найдена, установлена из этого каталога.'
msg_ru_state_foreign='Установленная служба: найдена, установлена из ДРУГОГО каталога.'
msg_ru_state_absent='Установленная служба: не найдена (шаг 1 пропускается).'
msg_ru_plan1='1. Удалить службу обходных маршрутов к реле (sudo).'
msg_ru_plan2='2. Обновить файлы: git pull --ff-only.'
msg_ru_plan3='3. Выполнить: sh install.sh --yes%s'
msg_ru_foreign='Служба установлена не из этого каталога. Запусти обновление из него: службу нужно удалить её же файлами до замены.'
msg_ru_remove_failed='Служба не удалена (код %s); больше ничего не изменено. Исправь ошибку выше и повтори обновление.'
msg_ru_pull_failed='Файлы не обновлены: git pull --ff-only завершился ошибкой. Служба уже удалена на шаге 1. Выполни sh install.sh --yes, чтобы поставить её из текущих файлов, или исправь git и повтори sh upgrade.sh.'
msg_ru_pull_failed_noservice='Файлы не обновлены: git pull --ff-only завершился ошибкой. Ничего не удалено. Исправь git и повтори sh upgrade.sh или выполни sh install.sh --yes с текущими файлами.'
msg_ru_dry_done='Это план: ничего не удалено, не обновлено и не установлено.'
}
usage() {
  msg usage >&2
  msg usage_desc >&2
  msg usage_opt_dry >&2
}
# Only the options of upgrade.sh itself are interpreted here. Everything else must be an install.sh
# option and is passed on unchanged and in order: a typo must be refused before the service is removed.
i=0
while [ "$i" -lt "$#" ]; do
  case $1 in
    --dry-run) dry=1; shift;;
    -h|--help) usage; exit 0;;
    --server|--interface|--awg-conf)
      [ "$(($# - i))" -ge 2 ] || { usage; exit 2; }
      set -- "$@" "$1" "$2"; shift 2; i=$((i + 2));;
    --yes|--migrate|--adopt-stale) set -- "$@" "$1"; shift; i=$((i + 1));;
    *) usage; exit 2;;
  esac
done
# --- preflight -----------------------------------------------------------------------
[ "$(uname -s)" = Darwin ] || { msg no_mac >&2; exit 1; }
[ "$(id -u)" != 0 ] || { msg no_sudo >&2; exit 1; }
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
tree=$("$git" -C "$ROOT" rev-parse --is-inside-work-tree 2>/dev/null) && [ "$tree" = true ] || { msg not_git >&2; exit 2; }
"$git" -C "$ROOT" diff --quiet --exit-code || { msg dirty >&2; exit 2; }
"$git" -C "$ROOT" diff --quiet --exit-code --cached || { msg dirty >&2; exit 2; }
# The installed helper is a copy of relay/sync.py. Equal files: this is the tree the service was
# installed from, so its own manage.sh can remove it. Different files: removal from here would be refused.
state=absent
if [ -e "$installed" ]; then
  if cmp -s "$installed" "$ROOT/relay/sync.py"; then state=identical; else state=foreign; fi
fi
args=''
if [ $# -gt 0 ]; then args=" $*"; fi
msg "state_$state"
msg plan1
msg plan2
msg plan3 "$args"
if [ "$dry" = 1 ]; then
  [ "$state" != foreign ] || msg foreign  # the plan reports the refusal instead of stopping on it
  msg dry_done
  exit 0
fi
[ "$state" != foreign ] || { msg foreign >&2; exit 2; }
# --- 1. the service, with its own files ------------------------------------------------
if [ "$state" != absent ]; then
  sudo sh "$manage_sh" remove || { rc=$?; msg remove_failed "$rc" >&2; exit "$rc"; }
fi
# --- 2. the files ----------------------------------------------------------------------
if ! "$git" -C "$ROOT" pull --ff-only; then
  if [ "$state" = absent ]; then msg pull_failed_noservice >&2; else msg pull_failed >&2; fi
  exit 2
fi
# --- 3. the install --------------------------------------------------------------------
exec sh "$install_sh" --yes "$@"
