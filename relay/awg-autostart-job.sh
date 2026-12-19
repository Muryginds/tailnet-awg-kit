#!/bin/sh
# local.tailnet-kit.awg-autostart — задача launchd (root): после перезагрузки macOS может держать
# legacy-демон AmneziaVPN запрещённым в фоне (в приложении Error 103), и launchd его не поднимает.
# Если plist приложения есть, а служба не загружена — загрузить её. Больше ничего не делает.
plist=/Library/LaunchDaemons/AmneziaVPN.plist
[ -f "$plist" ] || exit 0
launchctl print system/AmneziaVPN-service >/dev/null 2>&1 && exit 0
exec launchctl bootstrap system "$plist"
