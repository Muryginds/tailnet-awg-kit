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

If you ever enabled kit autostart, check the [FAQ](#faq) first. Otherwise, where supported, use `sh upgrade.sh` or `sh uninstall.sh` in the matching directory. Preview with `--dry-run`.

## What should I test?

- **SSH or NAS:** start a session or open a file by Tailscale IP, then by name. If only the IP works, check DNS first. Without HTTPS, `verify` does not test your application.
- **Website:** `sh kit.sh diagnose` compares name resolution with a pinned IP while retaining certificate checks. HTTP `2xx` or `3xx` shows a response, not successful login. `401` may mean authentication is required, not a broken VPN.
- **AWG skipped:** routes do not always identify a specific VPN. Confirm the active profile in the app. Also test a normal public site that should stay behind the VPN.

## FAQ

- **Tested the old 60-second job from PR #11 (`c32e8fd`)?** Do not run that build’s updater, installer or remover. Its autostart script ignores `--dry-run`; with administrator privileges the action is real. Before updating, open a **separate, trusted copy of the new kit**. Confirm that `sh awg-autostart.sh --help` lists `remove-legacy`. Only there, run `sh awg-autostart.sh remove-legacy --dry-run`. On a successful preview, use `sudo sh awg-autostart.sh remove-legacy`, then `sh awg-autostart.sh check-absent`. This only accepts the exact old script and plist. On any failure stop, keep the files and inspect manually. Use a local session with backup access for the [manual update](routes.md#upgrading). If the old updater already replaced your checkout, it may also have removed the relay: after cleanup use the new installer and verify the relay. There is no automatic conversion or re-enrollment.

- **Healthy routes, unreachable relays?** Check KillSwitch and VPN exclusions. `OK WITH WARNINGS` does not confirm application access. A missing UDP response alone does not prove blocking.
- **Error 103 (`AmneziaServiceNotRunning`) after reboot?** Start with `sh kit.sh verify`. Check Privacy Technologies OU in System Settings → General → Login Items & Extensions ([vendor guidance](https://docs.amnezia.org/troubleshooting/error-codes/)). If the entry is missing or the warning persists, consult support. On a managed Mac ask your administrator. Do not start with `sfltool resetbtm`: it affects background decisions for **all** apps. Reinstalling the relay daemon will not fix the app service.

  **Advanced, off by default.** Only on a personal Mac where background execution is explicitly allowed, after ruling out policy restrictions. `print-disabled` is not a background-permission check. A manual unload before the first check is indistinguishable from a missed start. Do not install if you want the service stopped.

  1. These steps are **only for the new version** (`sh awg-autostart.sh --help` lists `remove-legacy`). Keep a separate copy of the exact source. Preview with `sh awg-autostart.sh install --dry-run`. Stop on refusal. Only the supported signed app and an explicitly enabled launchd label qualify. Never change policy just to pass this check.
  2. Opt in with `sudo sh awg-autostart.sh install` or `--awg-autostart` during setup. Installation registers a root job, not an immediate repair. On future boots it makes at most one attempt within 180 seconds, only if the service is absent. A loaded but stopped service is left alone. There is no timer, retry or automatic VPN connection.
  3. After a real restart check `sh awg-autostart.sh status` (kit registration only), `sh kit.sh verify` and the app itself. Registration is not proof of recovery. If verification fails, inspect the app; do not assume another attempt will follow.
  4. Before upgrading the kit, preview `sh awg-autostart.sh remove --dry-run`, then `sudo sh awg-autostart.sh remove` from the saved copy. `upgrade.sh` manages the relay, not this job. Opt in again separately if needed. Full `sh uninstall.sh` checks the hosts plan first and stops before editing hosts or removing the relay if job removal fails. For partial, changed or older files, stop and inspect with the matching version; never delete by filename alone.
- **`FAILED` just after login?** The daemon may have started before DHCP completed. Wait for the network, rerun `sh kit.sh verify` after 5 minutes, then try the application. If the problem persists, see [route diagnostics](routes.md).

Profiles contain keys. Never share them, `local.conf`, raw logs, private names or addresses. Report OS and client versions, connection order and redacted error categories instead.
