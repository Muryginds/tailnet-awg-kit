# Message helpers for the user-facing scripts (install.sh, kit.sh, uninstall.sh, upgrade.sh).
# Source after ROOT is known:  . "$ROOT/tools/msg.sh"
# A script defines its messages as pairs msg_en_<id> / msg_ru_<id> (printf formats) and prints
# them with `msg <id> [args...]`; the catalog lives in the script that uses it, next to its use.
# Language: KIT_LANG=en|ru overrides; otherwise a ru_* locale (LC_ALL, LC_MESSAGES, LANG) gets
# Russian and every other locale gets English.
_kit_lang=${KIT_LANG:-}
case "${_kit_lang%%_*}" in
  en|ru) KIT_LANG_CODE=${_kit_lang%%_*};;
  *) case "${LC_ALL:-}${LC_MESSAGES:-}${LANG:-}" in *[Rr][Uu]_*) KIT_LANG_CODE=ru;; *) KIT_LANG_CODE=en;; esac;;
esac
msg() {
  _msg_fmt=$(eval "printf '%s' \"\${msg_${KIT_LANG_CODE}_$1:-\$1}\"")
  shift
  if [ $# -eq 0 ]; then printf '%s\n' "$_msg_fmt"; return 0; fi
  # shellcheck disable=SC2059
  printf "$_msg_fmt\n" "$@"
}
