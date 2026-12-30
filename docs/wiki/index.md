# Tailscale and AmneziaVPN: getting started

[Русский](index.ru.md) · [README](../../README.md) · [Routes, upgrades and rollback](routes.md)

> **AmneziaVPN KillSwitch:** On the tested macOS setup, relays were reachable only with KillSwitch off. Even Soft mode blocked them despite correct routes. Without KillSwitch, traffic may leave the Mac directly if the VPN drops. If you need that protection, keep it enabled and do not install this kit. The kit never changes KillSwitch settings.

## Do I need the kit?

On the **client Mac**, open the folder, site or SSH session you need with Tailscale connected. Turn on AmneziaWG and try again. If it still works, including after sleep, you may not need a daemon at all. Never experiment on a remote Mac over its only access path.

## Quick start

1. Install Tailscale Standalone in `/Applications`, sign in and check `/usr/bin/python3 --version` (3.8 or later).
2. In the project directory, preview with `sh install.sh --dry-run --yes`. Then run `sh install.sh` **without sudo**. The service sends traffic for public IPv4 relay addresses outside AWG. Check your network policy first.
3. Prompts follow your macOS language (Russian for a Russian locale, English otherwise; `KIT_LANG=en|ru` overrides). When installing or replacing the old service, `yes`, `y` and `да` work in any letter case. Leading and trailing spaces and tabs are ignored. Enter, `д` and other answers decline. To keep the selected language regardless of which environment variables `sudo` preserves, specify it on the command line: `sudo KIT_LANG=ru sh awg-autostart.sh status`. Skip HTTPS for SSH, Finder or NAS access. For a web app with a valid certificate, enter its full DNS name, port and Tailscale IPv4. A hosts entry is optional and affects the entire Mac.
4. Set the exclusions in the README **or** generate and import a copy of the profile. Approve the daemon installation. Once both clients are connected, run `sh kit.sh verify` and retry the application.

For `--interface en5`, rerun `sh kit.sh verify en5`. Auto mode needs one primary physical gateway. Do not select `en5` just because it appears in this example.

If you ever enabled kit autostart, check the [FAQ](#faq) first. Otherwise, where supported, use `sh upgrade.sh` or `sh uninstall.sh` in the matching directory. Preview with `--dry-run`.

## What should I test?

- **SSH or NAS:** start a session or open a file by Tailscale IP, then by name. If only the IP works, [check the name](#ssh-finder-and-nas-access-by-name). Without HTTPS, `verify` does not test your application.
- **Website:** `sh kit.sh diagnose` compares name resolution with a pinned IP while retaining certificate checks. HTTP `2xx` or `3xx` shows a response, not successful login. `401` may mean authentication is required. The exit code of `diagnose` reflects the last ping, not HTTPS. Redact names, IPs and routes before sharing. Use `sh kit.sh verify --end-to-end` to check HTTPS.
- **AWG skipped:** routes do not always identify a specific VPN. Confirm the active profile in the app. Also test a normal public site that should stay behind the VPN.

## SSH, Finder and NAS: access by name

Without a configured HTTPS server the wizard does not offer a name pin. Do not invent a `--server`. Replace the sample name and IPv4 with the full name and address of **the same device** in Tailscale. Replace `user` with your account. Before connecting by name, verify the address in step 1. Do not send credentials to an unverified host.

1. Check the full name through the macOS system resolver: `dscacheutil -q host -a name nas.example.invalid`. Compare the result with Tailscale. If it is correct, check the app settings instead of adding a record. If it points elsewhere, stop and investigate. For no result, check MagicDNS and whether the Mac uses Tailscale DNS. `nslookup` alone does not test the system resolver.
2. Compare `ssh user@100.100.1.2` and `ssh user@nas.example.invalid`. For SMB in Finder, choose Go → Connect to Server and compare `smb://100.100.1.2` with `smb://nas.example.invalid`. Never bypass SSH key warnings; verify the fingerprint independently. If the IP also fails, leave DNS alone. Check reachability, permissions and the service itself.
3. **Optional workaround for one name.** If the IP works but the name does not resolve, you can keep using the IP. Only pin a name with independent access and permission to administer this Mac. Save a private backup of `/etc/hosts`. Check all lines, including aliases, IPv6 and installer entries. If the name already appears or anything is unclear, stop. Otherwise use an administrator editor to append a separate line: `100.100.1.2 nas.example.invalid`. No port, scheme or `# tailnet-awg-kit` marker. Preserve other lines and file permissions.
4. Repeat the lookup and start a fresh session by full name. The entry affects the entire Mac, does not track address changes and does not repair MagicDNS for other names. **Undo:** on failure, an address change or DNS recovery, remove only your own unchanged line. Do not overwrite other edits by restoring the entire backup. Repeat both checks. `uninstall.sh` leaves manual entries alone.

## FAQ

- **Tested the old 60-second job from PR #11 (`c32e8fd`)?** Do not run that build’s updater, installer or remover. Its autostart script ignores `--dry-run`; with administrator privileges the action is real. Before updating, open a **separate, trusted copy of the new kit**. Confirm that `sh awg-autostart.sh --help` lists `remove-legacy`. Only there, run `sh awg-autostart.sh remove-legacy --dry-run`. On a successful preview, use `sudo sh awg-autostart.sh remove-legacy`, then `sh awg-autostart.sh check-absent`. This only accepts the exact old script and plist. On any failure stop, keep the files and inspect manually. Use a local session with backup access for the [manual update](routes.md#upgrading). If the old updater already replaced your checkout, it may also have removed the relay: after cleanup use the new installer and verify the relay. There is no automatic conversion or re-enrollment.

- **Healthy routes, unreachable relays?** Check KillSwitch and VPN exclusions. `OK WITH WARNINGS` does not confirm application access. A missing UDP response alone does not prove blocking.
- **Error 103 (`AmneziaServiceNotRunning`) after reboot?** Start with `sh kit.sh verify`. Check Privacy Technologies OU in System Settings → General → Login Items & Extensions ([vendor guidance](https://docs.amnezia.org/troubleshooting/error-codes/)). On a managed Mac ask your administrator. Reinstalling the relay daemon will not fix the app service.

  **No entry in the list?** A legacy service can be missing from the UI. That is not consent. If background permission is unclear, stop and contact support. Only on a personal Mac with permission, local access and a fallback connection:

  - **For this session:** if `verify` says the service is not loaded, run the preflight in step 1 below first. Only if it passes and you trust the installed app and its plist, run `sudo launchctl bootstrap system /Library/LaunchDaemons/AmneziaVPN.plist` once. Stop on error. Recheck `sh kit.sh verify` and the app. This does not fix startup after reboot.
  - **For future boots:** use the opt-in job below. It does not grant background permission.
  - **Last resort, with support:** `sudo sfltool resetbtm` and a restart [reset login and background item data](https://support.apple.com/guide/deployment/depdca572563/web) for **all apps**. Notifications may recur. This cleared `disallowed` on one test Mac, not a guaranteed fix. The kit never runs this command.

  **Advanced, off by default.** Only on a personal Mac where background execution is explicitly allowed, after ruling out policy restrictions. `print-disabled` is not a background-permission check. A manual unload before the first check is indistinguishable from a missed start. Do not install if you want the service stopped.

  1. These steps are **only for the new version** (`sh awg-autostart.sh --help` lists `remove-legacy`). Keep a separate copy of the exact source. Preview with `sh awg-autostart.sh install --dry-run`. Stop on refusal. Only the supported signed app and an explicitly enabled launchd label qualify. Never change policy just to pass this check.
  2. Opt in with `sudo KIT_LANG=en sh awg-autostart.sh install` or `sh install.sh --awg-autostart` during setup. Installation registers a root job, not an immediate repair. On future boots it makes at most one attempt, even after a delayed FileVault unlock, only if the service is absent. A loaded but stopped service is left alone. There is no timer, retry or automatic VPN connection.
  3. After a real restart check `sh awg-autostart.sh status` (kit registration), `sh kit.sh verify` and the app. From the same trusted source, `sudo KIT_LANG=en sh awg-autostart.sh status` also shows the last available record: short boot ID and `loaded` (already registered), `bootstrapped` (registered by kit), `skipped: installation` or `refused:` with a reason such as `signature`, `plist` or `policy`. A record may be missing or from an earlier boot. Registration does not prove the service is running.
  4. Before upgrading the kit, preview `sh awg-autostart.sh remove --dry-run`, then `sudo KIT_LANG=en sh awg-autostart.sh remove` from the saved copy. `upgrade.sh` manages the relay, not this job. After successful removal, run `sh upgrade.sh` in the original clone. Only on success, opt back in with `sh install.sh --awg-autostart` if needed. Full `sh uninstall.sh` checks the hosts plan first and stops before editing hosts or removing the relay if job removal fails. For partial, changed or older files, stop and inspect with the matching version; never delete by filename alone.
- **`FAILED` just after login?** The daemon may have started before DHCP completed. Wait for the network, rerun `sh kit.sh verify` after 5 minutes, then try the application. If the problem persists, see [route diagnostics](routes.md).

Profiles contain keys. Never share them, `local.conf`, raw logs, private names or addresses. Report OS and client versions, connection order and redacted error categories instead.
