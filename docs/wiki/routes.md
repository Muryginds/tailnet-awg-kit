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

## Installation checks

On a fresh install, `sudo KIT_LANG=en sh relay/manage.sh install auto` (run by `sh install.sh`) waits up to 120 seconds for the first job result and checks actual relay routes and source addresses. Failure triggers an attempt to roll back the new service. The installer then runs `sh kit.sh verify` and ends with a short `Next steps:` list.

- If the final `verify` fails, `install.sh` exits with `4`. The service and local settings may remain.
- Enable both VPNs and rerun `sh kit.sh verify` (or `sh kit.sh verify en5` if you selected `en5`). After a reboot, the service may start before DHCP finishes; the periodic run is a fallback if planning retries fail.
- `OK` means required checks passed. `OK WITH WARNINGS` means they passed with warnings (both exit `0`). `FAILED` means a check failed. `SKIP` means a check did not run. Without HTTPS, test application access yourself.
- `verify` masks the server name (first 9 characters, then `***`) and the middle octets of the Tailscale IPv4, and omits free-form Health text. Review the remaining details before posting. `check` and `diagnose` print real addresses: redact them before posting.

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

If you opted into AmneziaVPN autostart, follow the [version-specific instructions](index.md#faq) first. For the pre-release 60-second job, use only `remove-legacy` from the **new** version, never the pre-release remover. The new updater excludes concurrent kit autostart installation during fetch, relay removal and fast-forward.

The daemon is a copy of `relay/sync.py`, so it must be removed together with its own files; `git pull` alone does not update it. Run `sh upgrade.sh` from the directory the service was installed from:

```sh
sh upgrade.sh --dry-run   # plan only: what is removed, pulled and installed
sh upgrade.sh             # the same options as install.sh are passed through
```

Use a clean Git clone with a branch tracking a trusted remote. The helper must match `relay/sync.py`. An archive inside another repository is not a clone. `--dry-run` checks local state only; it cannot confirm remote availability or a fast-forward.

The real run validates options, fetches the tracked branch and checks the target commit for a fast-forward and file collisions. Only then: `sudo KIT_LANG=en sh relay/manage.sh remove` (if installed) → `git merge --ff-only` to that commit → `sh install.sh --yes`. If the local update fails after removal, check `git status` and reinstall from the intact directory with `sh install.sh --yes` and your options. There is no automatic rollback. To change the service mode, pass `--interface auto` or your physical interface, e.g. `--interface en0`.

`--awg-conf` checks conversion in memory without saving a profile. Before fetching, the real upgrade also runs the current installer in preview mode to check prerequisites including Tailscale. These checks cannot guarantee that a later install will succeed.

Manual order (for ZIP installs and older versions without `upgrade.sh`):

1. Keep the old directory, original profile and install options. In v1.0.0 the journal did not distinguish created and adopted routes; removal can affect previously adopted entries too.
2. **Before updating files**, run `sudo KIT_LANG=en sh relay/manage.sh remove` in the old directory. Stop on any error or version mismatch. Do not manually delete daemon files.
3. From the new version, preview with `sh install.sh --dry-run --yes`, then run `sh install.sh` with your interface options. If using a separate directory, copy only a reviewed `local.conf` if needed. Repeat `sh kit.sh verify` and your application test.
4. To roll back, run `sh uninstall.sh` from the matching directory (`--dry-run` first): it removes the optional kit job, then only your `/etc/hosts` lines marked `# tailnet-awg-kit`, then the service with its routes, and leaves `local.conf` and the repository in place. Restore the original profile or undo the added exclusions. Reinstall the old version from its saved directory if needed.
