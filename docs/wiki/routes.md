# Lost access after sleep or a Wi-Fi change?

[Русский](routes.ru.md) · [Start here](index.md) · [README](../../README.md)

## Read the checks

Run `sh kit.sh verify` on the client. A DERP relay has its own public IP, separate from your device’s Tailscale IP. Seeing `relay` is not an error. After switching networks, allow up to five minutes for the next job, then repeat verification and try your application and a public site.

| Result | Next step |
|---|---|
| `stale-owned` | An owned route still selects the old source address. Allow the service to run. |
| `stale-unverified` | Diagnostics could not read the private journal. This does not prove a route is foreign. |
| `stale-unmanaged` | The journal does not confirm ownership. Identify the creator first. |
| `other-path` on a network change | All relays may still use the old gateway. Changes to `resolv.conf` or `preferences.plist` can trigger a run, but not every network switch changes these files. Check again after a minute; the fallback interval is 5 minutes. |
| `absent` | No entry is visible. If this persists after another service run with `exit 0`, unprivileged `netstat` may be hiding kernel clones. Compare with service logs. Do not run `kit.sh` as root. |
| `conflicts`, persistent `other-path`, `unknown` | Check other VPNs, the selected interface and the gateway. Do not delete routes on a guess. |
| `exit 1` immediately after boot | If DHCP or Tailscale is not ready, the daemon retries planning up to 3 times, 20 s apart. This does not bound total runtime. Journal, route and PF changes are not retried in that run. If it is still 1 after 5 minutes, inspect `launchctl print system/local.tailnet-kit.relays`. |
| Installer exit `4` | A failed initial service check triggers an attempt to roll back the new service. A later `verify` failure can leave it installed. Read the preceding messages; local files and hosts edits are not automatically reverted. |

## Network observer

Experimental and off by default. From the checkout run `sh relay/manage.sh events-observe` without sudo. No service is required. With backup access, test switching Wi-Fi, obtaining a new DHCP address and waking on the same network separately. Press Ctrl+C once to stop. Interactive waits are capped at 0.5 s each. Expect “Observation stopped” and exit 130 without a traceback. Each message previews a request, not a route repair.

After verifying the main service, `sudo KIT_LANG=en sh relay/manage.sh events-on` installs the persistent `local.tailnet-kit.events` LaunchDaemon. `sh relay/manage.sh events-status` (without sudo) checks files and registration, not event delivery. Before upgrading or replacing the checkout, run `sudo KIT_LANG=en sh relay/manage.sh events-off` from the matching sources. This leaves the main service in place. Opt back in after upgrading if desired. `upgrade.sh` (including `--dry-run`) refuses a present or uncertain observer. On uninstall the manager removes a recognized observer before the relay service. On failure retain the sources and inspect manually.

SCDynamicStore supplies IPv4, DHCP, Wi-Fi and link signals. Wake detection is indirect: power state changes or a clock gap of at least 2 seconds. Power signals vary by OS; clock corrections can trigger extra checks. After 3 quiet seconds (up to 12 seconds per burst), the observer asks launchd to start the existing service without interrupting an active process. Attempts are at least 30 seconds apart per process, with up to three rechecks if busy. Errors and unconfirmed state do not authorize a start. No network values are logged and neither VPN is reconnected. Boot, file triggers and the 5-minute fallback remain intact.

For acceptance compare the event time with a new relay job run. Check `sh kit.sh verify --end-to-end` for a configured server and try a public site before and after the fallback interval, without manual repair. Test separately from `events-observe`: preview output alone proves neither job execution nor connectivity.

## Installation checks

On a fresh install, `sudo KIT_LANG=en sh relay/manage.sh install auto` (run by `sh install.sh`) waits up to 120 seconds for the first job result and checks actual relay routes and source addresses. Failure triggers an attempt to roll back the new service. The installer then runs `sh kit.sh verify` and ends with a short `Next steps:` list.

- If the final `verify` fails, `install.sh` exits with `4`. The service and local settings may remain.
- Enable both VPNs and rerun `sh kit.sh verify` (or `sh kit.sh verify en5` if you selected `en5`). After a reboot, the service may start before DHCP finishes; the periodic run is a fallback if planning retries fail.
- `OK` means required checks passed. `OK WITH WARNINGS` means they passed with warnings (both exit `0`). `FAILED` means a check failed. `SKIP` means a check did not run. Without HTTPS, test application access yourself.
- `verify` masks the server name (first 9 characters, then `***`) and the middle octets of the Tailscale IPv4, and omits free-form Health text. Review the remaining details before posting. `check` normally prints only HTTP and curl codes. `diagnose` shows names, IP addresses and the route: redact them before posting. A successful final ping returns exit 0 even after HTTP 503.

Rollback of a fresh install: the marked entry must exactly match `PEER_IP` and `HOST` in `local.conf`. If the marker is duplicated or incomplete, inspect `/etc/hosts` manually; the service is left alone. No marker means the hosts step is skipped. Keep the preview private: it contains addresses.

After validating the hosts plan, the script removes the optional kit autostart job first. Failure leaves hosts and the relay service untouched. `sh uninstall.sh --dry-run` shows the `/etc/hosts` lines marked `# tailnet-awg-kit` that `sh uninstall.sh` will remove; the script then runs `sudo KIT_LANG=en sh relay/manage.sh remove` for the daemon and its routes. `local.conf` and the repository stay in place. Run it from the directory of the installed version, without sudo.

## Which mode?

Matching the gateway and interface does not establish route ownership.

**Recommended:** `sh install.sh`. The service checks a journal for this boot and rechecks routes before changing them. For a fresh install, `--migrate` asks once per eligible stale route with the expected gateway and interface. Only accept entries you recognize. Enter declines; `--yes` does not answer. A declined route may remain unhealthy and cause exit `4`.

**Advanced users:** `--adopt-stale` persists in the daemon. A matching route from another app can be recreated and later deleted on rollback. Do not enable this merely to get a green check.

## Recovery and upgrades

`pending=N` is a separate line in the preview and `--check-routes`. It counts notices for the entire journal, including retired relays. A route can work and still need inspection. `sh kit.sh verify` warns when N is positive. `pending=unknown` means the journal could not be checked (for example, without permission or while busy), not zero. Expect `pending=unknown` as a regular user: the journal directory is private to root. Do not run `kit.sh` as root.

If a current relay still needs inspection, `--apply` reports an error. With `--pf`, the service stops before changing routes or replacing the previous rules. Without PF, it can still update other relays.

If you need the exact count and trust the installed version, an administrator can run the installed helper's read-only check separately: `sudo /usr/bin/python3 -I /Library/PrivilegedHelperTools/local.tailnet-kit.relays.py --check-routes auto`. Replace `auto` with the installation interface if you selected one manually. Retry later if the journal is busy.

- **Stopping:** `remove` and install rollback block new updates and wait up to 120 seconds for the journal lock before unloading the service. If the wait fails, the files stay in place. Check the job, then retry `remove` from the matching directory. For `manual recovery required`, keep the backup path and inspect both jobs before rebooting. Do not start the old job alongside the new one.
- **Inspection:** `cleanup blocked` means a conflict must be resolved. `cleanup interrupted` means a route changed during removal. For `manual inspection required`, inspect the address locally with `netstat -rna -f inet`. Do not delete foreign routes or edit the journal. While a notice remains unresolved, the service will not repair, adopt or delete that route, even with `--adopt-stale`. A later update or cleanup can clear the notice once the entry and matching copies are gone and the table is unambiguous. A reboot with backup access may help, but is not required.
- **Downgrading:** v1.1.0 rejects a surviving v2 journal even after a reboot. First complete `sudo KIT_LANG=en sh relay/manage.sh remove` successfully from the currently installed version. A reboot does not replace this step.

`sh kit.sh recover` requires configured HTTPS and does not disconnect the VPN. Only on a local Mac where an interruption is safe, `sh kit.sh recover --reconnect` permits reconnecting Tailscale if **both** probes (by name and with the pinned IP) report `HTTP 000 (curl 7)`. Timeouts (`curl 28`), DNS errors and certificate errors do not qualify. The server itself might be down.

Arrange backup access first. Never reconnect over SSH or your only management path. The script checks client state, uses bare `tailscale up` with an external 30-second limit and waits for online status before retrying HTTPS. It never resets preferences. If startup fails, enable Tailscale from the Mac menu, wait until connected and repeat `sh kit.sh check`.

## Upgrading

> **Coming from v1.4.0?** The old `upgrade.sh` runs first. It does not preflight the new installer before removal, inherit plist options or restore the service automatically on failure. Keep the old sources, settings and independent access. Pass the original `--interface` explicitly and `--adopt-stale` only if already intended. For a service using `--pf`, use the manual procedure: the old updater rejects that option. The new safeguards apply to upgrades **from v1.5.0**.

If you opted into AmneziaVPN autostart, follow the [version-specific instructions](index.md#faq) first. For the pre-release 60-second job, use only `remove-legacy` from the **new** version, never the pre-release remover. The new updater excludes concurrent kit autostart installation during fetch, relay removal and fast-forward.

The daemon is a copy of `relay/sync.py`, so it must be removed together with its own files; `git pull` alone does not update it. Run `sh upgrade.sh` from the directory the service was installed from:

```sh
sh upgrade.sh --dry-run   # plan only: what is removed, pulled and installed
```

Stop on any error or version mismatch. Only after reviewing the plan and confirming independent access, run the upgrade with the same intended options:

```sh
sh upgrade.sh
```

Use a clean Git clone with a branch tracking a trusted remote. The helper must match `relay/sync.py`. An archive inside another repository is not a clone. `--dry-run` checks local state only; it cannot confirm remote availability or a fast-forward.

The real run fetches the tracked branch and checks for a fast-forward and file collisions. After preflight: `sudo KIT_LANG=en sh relay/manage.sh remove` (if installed) → `git merge --ff-only` to that commit → `sh install.sh --yes` with the installation options.

Before removal, `upgrade.sh` checks the fetched files in a temporary directory, runs the candidate installer with `--dry-run` and plans routes without applying them. Only track a trusted branch: its code runs as your user. The validated plist supplies the interface, `--pf utunN` and `--adopt-stale` unless overridden. One-time migration is never replayed automatically.

If the upgrade fails after removal, the script tries to restore the previous commit and relay service with the original options and runs `verify`. Even successful recovery returns the upgrade error. Remaining service files, local changes or uncertain state require manual inspection. This does not roll back `local.conf`, `/etc/hosts` or a generated AWG profile.

The script locks the original branch with `git update-ref`, checks its commit and verifies that the index and working tree are clean. It restores files with `git read-tree -u -m` before committing the ref update. If Git lacks transaction support or recovery is interrupted, check `git status` and `git log`: the files and commit can differ. Only if the helper, plist and launchd registration are absent does the previous `relay/manage.sh` reinstall the job. For manual recovery, record the reported SHA and inspect the job and configuration. Do not start an old job over an existing replacement. Power loss and forced termination may interrupt recovery.

`--awg-conf` checks conversion in memory without saving a profile. Before fetching, the real upgrade also runs the current installer in preview mode to check prerequisites including Tailscale. These checks cannot guarantee that a later install will succeed.

Manual order (for ZIP installs and older versions without `upgrade.sh`):

1. Keep the old directory, original profile and install options. In v1.0.0 the journal did not distinguish created and adopted routes; removal can affect previously adopted entries too.
2. **Before updating files**, run `sudo KIT_LANG=en sh relay/manage.sh remove` in the old directory. Stop on any error or version mismatch. Do not manually delete daemon files.
3. In the separate new directory, first restore your reviewed `local.conf` if needed. Run `sh install.sh --dry-run --yes` with the intended options. Only if it succeeds, run `sh install.sh` with the same service options. Repeat `sh kit.sh verify` and your application test.
4. To roll back, run `sh uninstall.sh` from the matching directory (`--dry-run` first): it removes the optional kit job, then only your `/etc/hosts` lines marked `# tailnet-awg-kit`, then the service with its routes, and leaves `local.conf` and the repository in place. Restore the original profile or undo the added exclusions. Reinstall the old version from its saved directory if needed.
