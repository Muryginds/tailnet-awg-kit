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
report() {  # $1 = где, $2 = результат grep -n (пусто = чисто), $3 = метка
  if [ -n "$2" ]; then printf '[FAIL] %s: %s\n%s\n' "$1" "$3" "$2" | head -20; status=1; else printf '[ok]   %s: %s\n' "$1" "$3"; fi
}
tracked=$(git ls-files | grep -v '^tools/privacy-check.sh$')  # its own source contains the patterns
say() { printf '%s\n' "$*"; }
say "privacy-check: $(pwd)"
report 'tracked-файлы' "$(printf '%s\n' "$tracked" | xargs grep -nE "$generic" 2>/dev/null || true)" 'секреты и email'
report 'история' "$(git log -p --all -- . ':(exclude)tools/privacy-check.sh' | grep -E "$generic" | head -20 || true)" 'секреты и email'
authors=$(git log --format='%an <%ae>' --all | sort -u | grep -vE '^[^ ]+ <[^@>]+@users\.noreply\.github\.com>$' || true)
report 'авторы коммитов' "$authors" 'только GitHub noreply-адреса'
if [ -r "$deny" ]; then
  d=$(paste -sd'|' "$deny")
  report 'tracked-файлы' "$(printf '%s\n' "$tracked" | xargs grep -nE "$d" 2>/dev/null || true)" 'deny-список'
  report 'история' "$(git log -p --all -- . ':(exclude)tools/privacy-check.sh' | grep -oE "$d" | sort -u | head -20 || true)" 'deny-список'
else
  say "[skip] deny-список $deny не найден — проверены только универсальные шаблоны"
fi
if [ "$status" = 0 ]; then say 'privacy-check: OK'; else say 'privacy-check: FAILED — удали совпадения (для истории — перепиши коммиты до публикации)'; fi
exit $status
