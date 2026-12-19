# Tailscale and AmneziaVPN: getting started

[Русский](index.ru.md) · [README](../../README.md) · [Routes, upgrades and rollback](routes.md)

> **AmneziaVPN KillSwitch:** On the tested macOS setup, relays were reachable only with KillSwitch off. Even Soft mode blocked them despite correct routes. Without KillSwitch, traffic may leave the Mac directly if the VPN drops. If you need that protection, keep it enabled and do not install this kit. The kit never changes KillSwitch settings.

## Do I need the kit?

On the **client Mac**, open the folder, site or SSH session you need with Tailscale connected. Turn on AmneziaWG and try again. If it still works, including after sleep, you may not need a daemon at all. Never experiment on a remote Mac over its only access path.

## Quick start

1. Install Tailscale Standalone in `/Applications`, sign in and check `/usr/bin/python3 --version` (3.8 or later).
2. In the project directory, preview with `sh install.sh --dry-run --yes`. Then run `sh install.sh` **without sudo**. The service sends traffic for public IPv4 relay addresses outside AWG. Check your network policy first.
3. Prompts follow your macOS language (Russian for a Russian locale, English otherwise; `KIT_LANG=en|ru` overrides). `y` accepts, Enter declines. Skip HTTPS for SSH, Finder or NAS access. For a web app with a valid certificate, enter its full DNS name, port and Tailscale IPv4. A hosts entry is optional and affects the entire Mac.
4. Set the exclusions in the README **or** generate and import a copy of the profile. Approve the daemon installation. Once both clients are connected, run `sh kit.sh verify` and retry the application.

For `--interface en5`, rerun `sh kit.sh verify en5`. Auto mode needs one primary physical gateway. Do not select `en5` just because it appears in this example.

To update an installed kit, run `sh upgrade.sh` from the directory you installed it from (`--dry-run` previews the plan). To remove it, run `sh uninstall.sh` (`--dry-run` shows what it would remove).

## What should I test?

- **SSH or NAS:** start a session or open a file by Tailscale IP, then by name. If only the IP works, check DNS first. Without HTTPS, `verify` does not test your application.
- **Website:** `sh kit.sh diagnose` compares name resolution with a pinned IP while retaining certificate checks. HTTP `2xx` or `3xx` shows a response, not successful login. `401` may mean authentication is required, not a broken VPN.
- **AWG skipped:** routes do not always identify a specific VPN. Confirm the active profile in the app. Also test a normal public site that should stay behind the VPN.

## FAQ

- **Healthy routes, unreachable relays?** Check KillSwitch and VPN exclusions. `OK WITH WARNINGS` does not confirm application access. A missing UDP response alone does not prove blocking.
- **Error 103 (`AmneziaServiceNotRunning`) after a reboot?** AmneziaVPN 5.1 installs its service as a legacy launch daemon that macOS keeps *disallowed* in the background — and does not even list it under Login Items & Extensions. `launchd` therefore skips the plist at every boot although `RunAtLoad` and `KeepAlive` are set. For the current session: `sudo launchctl bootstrap system /Library/LaunchDaemons/AmneziaVPN.plist`. For good: `sudo sfltool resetbtm` (resets every background-item decision to its default; other apps may show their "background items" notification again), then reboot. Confirm with `launchctl print system/AmneziaVPN-service | grep state` — `running` right after login. If you cannot use `resetbtm` (a shared or managed Mac), let the kit do it: `sh install.sh --awg-autostart` (or `sudo sh awg-autostart.sh install`) installs a root job that re-loads the service within a minute after every boot; it does nothing else and `sh uninstall.sh` removes it. `sh kit.sh verify` warns when the service is not loaded. Reinstalling the route daemon will not start the VPN service.
- **`FAILED` just after login?** The daemon may have started before DHCP completed. Wait for the network, rerun `sh kit.sh verify` after 5 minutes, then try the application. If the problem persists, see [route diagnostics](routes.md).

Profiles contain keys. Never share them, `local.conf`, raw logs, private names or addresses. Report OS and client versions, connection order and redacted error categories instead.
