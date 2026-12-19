#!/bin/sh
# Manage only the optional kit job, never the vendor service.
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
ROOT=$(unset CDPATH; cd -- "$(dirname "$0")" && pwd)
# shellcheck source=tools/msg.sh disable=SC1091
. "$ROOT/tools/msg.sh"
exec /usr/bin/python3 -I -B "$ROOT/relay/autostart.py" "$KIT_LANG_CODE" "$@"
