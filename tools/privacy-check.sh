#!/bin/sh
# Проверка репозитория на персональные данные и секреты: tracked-файлы, вся история, авторы коммитов.
# Универсальные шаблоны — внутри; реальный deny-список (имена, IP, домены) хранится ВНЕ репозитория:
#   ~/.config/tailnet-awg-kit/privacy-deny.txt (по одному регулярному выражению на строку, grep -E)
# или задаётся через PRIVACY_DENY_FILE. exit 0 — чисто, 1 — есть совпадения.
set -eu
cd "$(unset CDPATH; cd -- "$(dirname "$0")/.." && pwd)"
deny=${PRIVACY_DENY_FILE:-$HOME/.config/tailnet-awg-kit/privacy-deny.txt}
generic='Private(Key|=)|PresharedKey|[A-Za-z0-9._%+-]+@(gmail|mail|yandex|bk|icloud)\.com|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.(ru|ua|by|kz)'
status=0
umask 077
tmp=$(mktemp -d "${TMPDIR:-/tmp}/kit-privacy.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 2' HUP INT TERM
# Never print matches: CI logs are public. Distinguish no matches from scan errors.
scan() {
  label=$1; shift
  if "$@" >/dev/null 2>&1; then
    printf '[FAIL] %s: совпадения скрыты\n' "$label"
    status=1
  elif [ "$?" -eq 1 ]; then
    printf '[ok]   %s\n' "$label"
  else
    printf '[FAIL] %s: ошибка проверки\n' "$label" >&2
    exit 2
  fi
}
git log --all -p --no-ext-diff --no-textconv -- . ':(exclude)tools/privacy-check.sh' >"$tmp/history"
git log --all --format='%an <%ae>%n%cn <%ce>' >"$tmp/authors"
scan 'авторы и коммиттеры' grep -vE '^[^[:space:]<>@]+ <[^[:space:]<>@]+@users\.noreply\.github\.com>$' "$tmp/authors"
check() {
  scan "tracked-файлы: $1" git grep -aE -e "$2" -- . ':(exclude)tools/privacy-check.sh'
  scan "история: $1" grep -aE -e "$2" "$tmp/history"
  scan "авторы и коммиттеры: $1" grep -aE -e "$2" "$tmp/authors"
}
check 'секреты и email' "$generic"
if [ -s "$deny" ]; then
  patterns=$(paste -sd'|' "$deny")
  check 'deny-список' "$patterns"
elif [ -n "${PRIVACY_DENY_FILE:-}" ]; then
  printf '[FAIL] deny-список не найден или пуст\n' >&2; exit 2
else
  printf '[skip] нет deny-списка — проверены только универсальные шаблоны\n'
fi
if [ "$status" = 0 ]; then printf 'privacy-check: OK\n'; else printf 'privacy-check: FAILED\n'; fi
exit "$status"
