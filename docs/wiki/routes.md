# Lost access after sleep or a Wi-Fi change?

[Русский](routes.ru.md) · [Start here](index.md) · [README](../../README.md)

## Read the checks

Run `sh kit.sh verify` on the client. A DERP relay has its own public IP, separate from your device’s Tailscale IP. Seeing `relay` is not an error. After switching networks, allow up to five minutes for the next job, then repeat verification and try your application and a public site.

| Result | Next step |
|---|---|
| `stale-owned` | An owned route still selects the old source address. Allow the service to run. |
| `stale-unverified` | Diagnostics could not read the private journal. This does not prove a route is foreign. |
| `stale-unmanaged` | The journal does not confirm ownership. Identify the creator first. |
| `conflicts`, `other-path`, `unknown` | Check other VPNs, the selected interface and the gateway. Do not delete routes on a guess. |
| Installer exit `4` | A failed initial service check triggers an attempt to roll back the new service. A later `verify` failure can leave it installed. Read the preceding messages; local files and hosts edits are not automatically reverted. |

## Which mode?

**Recommended:** `sh install.sh`. The service checks a journal for this boot and rechecks routes before changing them. For a fresh install, `--migrate` asks once per eligible stale route with the expected gateway and interface. Only accept entries you recognize. Enter declines; `--yes` does not answer. A declined route may remain unhealthy and cause exit `4`.

**Advanced users:** `--adopt-stale` persists in the daemon. A matching route from another app can be recreated and later deleted on rollback. Do not enable this merely to get a green check.

## Recovery and upgrades

If `remove` reports `cleanup blocked`, resolve the route conflict first and retry removal from the same directory. With `cleanup interrupted`, a route changed during removal. Inspect the reported address manually: the service has relinquished ownership. With `manual recovery required`, keep the backup path and inspect both jobs before rebooting. Do not start the old job alongside the new one.

`sh kit.sh recover` requires configured HTTPS and does not disconnect the VPN. Only on a local Mac where an interruption is safe, `sh kit.sh recover --reconnect` permits reconnecting Tailscale if **both** probes (by name and with the pinned IP) report `HTTP 000 (curl 7)`. Timeouts (`curl 28`), DNS errors and certificate errors do not qualify. The server itself might be down.

1. Keep the old directory, original profile and install options. In v1.0.0 the journal did not distinguish created and adopted routes; removal can affect previously adopted entries too.
2. **Before updating files**, run `sudo sh relay/manage.sh remove` in the old directory. Stop on any error or version mismatch. Do not manually delete daemon files.
3. From the new version, preview with `sh install.sh --dry-run --yes`, then run `sh install.sh` with your interface options. If using a separate directory, copy only a reviewed `local.conf` if needed. Repeat `sh kit.sh verify` and your application test.
4. To roll back, remove the service from its matching directory, restore the original profile or undo the added exclusions. In `/etc/hosts`, inspect and remove only your own pair of lines marked `# tailnet-awg-kit`. Reinstall the old version from its saved directory if needed.
