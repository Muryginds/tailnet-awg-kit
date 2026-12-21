#!/bin/sh
# Проверка репозитория на персональные данные и секреты: tracked-файлы, вся история, авторы коммитов.
# Универсальные шаблоны — внутри; реальный deny-список (имена, IP, домены) хранится ВНЕ репозитория:
#   ~/.config/tailnet-awg-kit/privacy-deny.txt (по одному регулярному выражению на строку, grep -E)
# или задаётся через PRIVACY_DENY_FILE. exit 0 — чисто, 1 — есть совпадения, 2 — ошибка проверки.
set -eu
cd "$(unset CDPATH; cd -- "$(dirname "$0")/.." && pwd)"
deny=${PRIVACY_DENY_FILE:-$HOME/.config/tailnet-awg-kit/privacy-deny.txt}
self=':(exclude)tools/privacy-check.sh'
# Keys in any notation and PEM blocks, cloud/CLI tokens, emails at common providers.
generic='Private[ _-]?Key|PresharedKey|-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}|xox[abprs]-[A-Za-z0-9-]{10,}|sk-[A-Za-z0-9]{20,}|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.(com|net|org|io|me|dev|app|ru|ua|by|kz)'
status=0
umask 077
tmp=$(mktemp -d "${TMPDIR:-/tmp}/kit-privacy.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 2' HUP INT TERM
die() { printf '[FAIL] %s\n' "$*" >&2; exit 2; }
# A shallow clone cannot prove anything about history.
shallow=$(git rev-parse --is-shallow-repository 2>/dev/null || echo unknown)
[ "$shallow" = true ] && die 'shallow clone: полная история недоступна (git fetch --unshallow)'
# Never print matches: CI logs are public. Distinguish no matches from scan errors.
scan() {
  label=$1; shift
  if "$@" >/dev/null 2>&1; then
    printf '[FAIL] %s: совпадения скрыты\n' "$label"
    status=1
  elif [ "$?" -eq 1 ]; then
    printf '[ok]   %s\n' "$label"
  else
    die "$label: ошибка проверки"
  fi
}
# --cc: include merge resolutions (an "evil merge" is otherwise invisible);
# --text: a NUL byte or a -diff attribute must not hide content from the scan.
# A noreply address is never private data (neither is GitHub's own committer address
# on web/API merges): mask them in any form (commit headers,
# fixtures), the name next to it stays scannable for every pattern.
mask() { sed -E 's/[A-Za-z0-9._%+-]+@users\.noreply\.github\.com/noreply/g; s/<noreply@github\.com>/<noreply>/g'; }
git log --all -p --cc --text --no-ext-diff --no-textconv -- . "$self" >"$tmp/history.raw" || die 'история: ошибка git log'
git log --all -p --cc --text --no-ext-diff --no-textconv >"$tmp/history-all.raw" || die 'история: ошибка git log'
git log --all --format='%an <%ae>%n%cn <%ce>' >"$tmp/authors.raw" || die 'авторы: ошибка git log'
mask <"$tmp/history.raw" >"$tmp/history"
mask <"$tmp/history-all.raw" >"$tmp/history-all"
mask <"$tmp/authors.raw" >"$tmp/authors-masked"
# Any display name is fine; the address must be noreply. Which names are private is
# the deny-list's decision (GitHub merge commits carry the profile display name).
scan 'авторы и коммиттеры' grep -vE '^[^<>]+ <([^[:space:]<>@]+@users\.noreply\.github\.com|noreply@github\.com)>$' "$tmp/authors.raw"
check() {  # $1 = метка, $2 = шаблон, $3 = исключать сам проверяющий скрипт (иначе generic-шаблоны совпадают с его текстом)
  if [ "$3" = yes ]; then
    scan "tracked-файлы: $1" git grep -aE -e "$2" -- . "$self"
    scan "история: $1" grep -aE -e "$2" "$tmp/history"
  else
    scan "tracked-файлы: $1" git grep -aE -e "$2" -- .
    scan "история: $1" grep -aE -e "$2" "$tmp/history-all"
  fi
  scan "авторы и коммиттеры: $1" grep -aE -e "$2" "$tmp/authors-masked"
}
check 'секреты и email' "$generic" yes
if [ -f "$deny" ] && [ -s "$deny" ]; then
  patterns=$(paste -sd'|' "$deny") || die 'deny-список: ошибка чтения'
  check 'deny-список' "$patterns" no
elif [ -n "${PRIVACY_DENY_FILE:-}" ]; then
  die 'deny-список не найден, пуст или не файл'
else
  printf '[skip] нет deny-списка — проверены только универсальные шаблоны\n'
fi
if [ "$status" = 0 ]; then printf 'privacy-check: OK\n'; else printf 'privacy-check: FAILED\n'; fi
exit "$status"
