#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
# shellcheck disable=SC2016  # template of a script, intentionally single-quoted
printf '%s\n' '#!/bin/sh' 'printf "%s" "${HTTP_TEST:-302}"' > "$d/curl"
chmod +x "$d/curl"
printf '%s\n' 'HOST=demo.invalid' 'PORT=9443' 'PEER_IP=100.100.1.2' > "$d/local.conf"
export PATH="$d:$PATH" KIT_CONFIG="$d/local.conf"
sh kit.sh check
if HTTP_TEST=000 sh kit.sh check; then exit 1; fi
if HTTP_TEST=503 sh kit.sh check; then exit 1; fi
python3 tests/test_routes.py
python3 tests/test_events.py
python3 tests/test_profile.py
python3 tests/test_migration.py
python3 tests/test_verify.py
python3 tests/test_install.py
python3 tests/test_uninstall.py
python3 tests/test_upgrade.py
python3 tests/test_autostart.py
python3 tests/test_privacy.py
python3 tests/test_language.py
printf 'OK\n'
