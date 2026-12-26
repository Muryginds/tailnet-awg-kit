**English** | [Русский](README.ru.md) · [Mini wiki](docs/wiki/index.md)

# tailnet-awg-kit — Tailscale and AmneziaVPN on one Mac

Keep SSH, NAS and web apps reachable over Tailscale while using a full-tunnel AmneziaWG profile on macOS. Prompts follow your macOS language (Russian for a Russian locale, English otherwise; `KIT_LANG=en|ru` overrides). `y` accepts, Enter declines. sudo resets the environment, so a kit command typed with sudo carries the language in the command line itself: `sudo KIT_LANG=ru sh relay/manage.sh remove`.

> **AmneziaVPN KillSwitch:** On the tested macOS setup, relays were reachable only with KillSwitch off. Even Soft mode blocked them despite correct routes. Without KillSwitch, traffic may leave the Mac directly if the VPN drops. If you need that protection, keep it enabled and do not install this kit. The kit never changes KillSwitch settings.

## The problem

Running both clients can interrupt access to a home server or file share. Start with the symptom:

| Symptom | Cause |
|---|---|
| Tailscale loses its relay servers (DERP) under the VPN | The VPN routes the relays' addresses into the tunnel; Tailscale binds its sockets to the physical interface and cannot reach them |
| Tailscale shows `offline` / `no netmap` under the VPN, direct connections never establish | The VPN routes Tailscale's control plane (`controlplane.tailscale.com`) into the tunnel |
| Tailscale drops **periodically even without the VPN**, e.g. after sleep or a Wi-Fi reconnect | macOS pins the source address of a static route at creation. After DHCP moves the interface address the route still *looks* correct, but TCP fails with `EADDRNOTAVAIL` and UDP leaves with the old address — a bypass route silently stops working |
| Services by tailnet name stop opening under the VPN while the Tailscale IP still works | The VPN replaces the system resolvers and blocks DNS to anything but its own resolver; Tailscale's MagicDNS is unreachable |

## Quick start

Requirements: macOS, Tailscale installed from [tailscale.com](https://tailscale.com/download/mac) (Standalone variant in `/Applications`) and logged in, Python 3.8+ (the system one). AmneziaVPN is optional.

```sh
git clone https://github.com/Muryginds/tailnet-awg-kit.git
cd tailnet-awg-kit
sh install.sh --dry-run --yes
```

1. Review the plan above. `--dry-run` does not install anything or verify an installation.
2. Run `sh install.sh` **without sudo** from a trusted directory. Approve the daemon only if traffic to relay addresses may leave the VPN.
3. Configure the AmneziaVPN exclusions. The installer runs `sh kit.sh verify` automatically.

- Skip HTTPS for SSH and NAS. For a website, pass `--server server.example.invalid:9443:100.100.1.2` (replace all values).
- `--server` creates or replaces `local.conf`. Without it, existing settings are reused.
- With `--server`, `--yes` also approves a hosts entry. A conflicting address stops installation.
- Leave the optional root job off (recommended). For recurring Error 103 see the [FAQ](docs/wiki/index.md#faq) before considering `--awg-autostart`. `--yes` alone does not opt in.

### Modes and installation checks

- **Managed routes only (recommended)** — `sh install.sh`. Existing unmanaged routes are left alone. For one-time migration on a fresh install use `sh install.sh --migrate`. Confirm only routes you recognize. Enter declines; the service stays in the recommended mode.
- **Automatic adoption (advanced users)** — `sh install.sh --adopt-stale`. The service may recreate stale relay routes with the same gateway and interface even if another program created them. Rollback or uninstall can remove them. `--yes` alone never opts in.

On a fresh install, `sudo KIT_LANG=en sh relay/manage.sh install auto` waits up to 120 seconds for the first job result and checks actual relay routes and source addresses. Failure triggers an attempt to roll back the new service. To change an existing policy, [remove from the original directory before reinstalling](docs/wiki/routes.md#upgrading).

Exit codes, rollback and what `OK WITH WARNINGS` means: [wiki](docs/wiki/routes.md#installation-checks).

## What it does

1. **Relay routes.** At boot, on changes to monitored network files and every 5 minutes, a LaunchDaemon routes traffic for public Tailscale relay IPv4 addresses through the physical gateway outside the VPN. It records the routes it creates and repairs them after DHCP changes the local address.
2. **VPN exclusions.** Set them in the app or create a copy of the profile with adjusted `AllowedIPs`.
3. **Optional name pin.** A hosts entry can map one device name to its Tailscale IP.
4. **Verification.** `sh kit.sh verify` runs read-only checks and prints `PASS` / `FAIL` / `WARN` / `SKIP` with a remediation hint per line; the exit code is non-zero on any `FAIL`.

## How it works (short)

Tailscale binds its connections to the physical interface. If a route to its servers points into the VPN tunnel, the connection cannot be established — so shorter host routes via the physical gateway are added for the relay addresses, and the control plane and Tailscale's own ranges are excluded from the tunnel altogether. macOS fixes a static route's source address at creation time and never refreshes it; after DHCP moves the interface address the route looks intact but the kernel picks the obsolete source. The daemon therefore asks the kernel which source it *would* pick for each owned route (a UDP `connect` that sends nothing) and re-creates the route when the answer disagrees with the interface. Details and limits: [`SECURITY.md`](SECURITY.md) and the comments in `relay/sync.py`.

## AmneziaVPN

In the app: **Settings → Split tunneling → Sites**, mode *"all sites through VPN, except selected"*, add the ranges and reconnect the VPN:

| Range | Why |
|---|---|
| `100.64.0.0/10` | Tailscale address space (IPv4) |
| `fd7a:115c:a1e0::/48` | Tailscale address space (IPv6; only if the VPN tunnels IPv6) |
| `192.200.0.0/24` | Tailscale control plane (`controlplane.tailscale.com`, `login.tailscale.com`) |
| `199.165.136.0/24` | `log.tailscale.com` |
| `2606:b740:49::/48` | control plane (IPv6) |
| `2606:b740:1::/48` | `log.tailscale.com` (IPv6) |

[Tailscale ranges](https://tailscale.com/docs/reference/faq/firewall-ports). IPv6 exclusions apply to profiles that tunnel IPv6. The daemon manages IPv4 relay routes only. Alternative to manual entry:

```sh
sh kit.sh setup ~/Downloads/original.conf ~/Downloads/split.conf   # the output stays outside the repository
```

Import `split.conf` **instead of** the old profile — same server, same keys, different `AllowedIPs`.

The scripts and docs abbreviate AmneziaVPN as AWG. Direct peer connections are not guaranteed: Tailscale may still use a relay. Broad `utun` routes can misidentify another VPN as AWG or miss a split profile. `verify` samples two infrastructure IPv4 addresses, not every address or IPv6. `check`, `diagnose` and `recover` require configured HTTPS.

**Service after a reboot (Error 103).** Check background permission for Privacy Technologies OU in System Settings → General → Login Items & Extensions. `sh kit.sh verify` distinguishes a missing service from an unconfirmed running state. The [advanced option](docs/wiki/index.md#faq) tries at most once per subsequent boot, even after a delayed FileVault unlock. It is not a watchdog or a VPN connection test.

## Verify and diagnose

| Command | What |
|---|---|
| `sh kit.sh verify` | no sudo; exit 0 when required checks pass, nonzero otherwise. Masks the server name and the Tailscale IPv4; omits raw Health messages. Review before sharing |
| `sh kit.sh verify en5` | verify a specific interface. `stale-unverified` means the owner of a stale route is unknown |
| `sh kit.sh check` | one HTTPS request to the server by name (prints real addresses — redact before posting) |
| `sh kit.sh diagnose` | by name and by IP, route and ping (prints real addresses — redact before posting) |
| `sh kit.sh recover` | check without disconnecting. Use `--reconnect` only locally with backup access: after two connection errors Tailscale may remain off. [Recovery](docs/wiki/routes.md) |

| What you see | Why | What to do |
|---|---|---|
| Drops now and then **without** the VPN; `verify` shows `stale-*` | relay routes kept an obsolete source after DHCP | the default daemon repairs only managed routes; check other VPNs before migration |
| Service by name fails under the VPN, by IP works (`diagnose`) | the VPN's DNS does not know MagicDNS | the `/etc/hosts` line (`install.sh` adds it) |
| Tailscale `offline` under the VPN while relays work | control plane goes into the tunnel | add `192.200.0.0/24` and `199.165.136.0/24` to the VPN exclusions |
| "No internet at all" under the VPN | usually the VPN profile's DNS, not routes | under the VPN: `ping -c 2 1.1.1.1` and `dig +time=3 @1.1.1.1 example.com`; if both answer, routes are not the problem |
| `other-path` after a network change or `absent` after boot | service may not have refreshed routes yet | once online, check again after a minute and then after 5 minutes. The service retries planning up to 3 times, 20 seconds apart. Not every network change triggers a run |
| `conflicts` or a persistent error | competing routes are possible | check the interface and other VPNs; do not delete routes on a guess. [Details](docs/wiki/routes.md) |
| Error 103 (`AmneziaServiceNotRunning`) after a reboot | The app may not be able to reach its service | Check background permission and run `sh kit.sh verify`. [FAQ](docs/wiki/index.md#faq) |

## Uninstall

```sh
sh uninstall.sh --dry-run    # shows the /etc/hosts lines it will remove; changes nothing
sh uninstall.sh              # optional kit job, verified hosts entry, then relay service and its routes
```

The script validates the plan, removes the optional kit job, and deletes only the `/etc/hosts` lines marked `# tailnet-awg-kit` with the exact IP and name from `local.conf`, then runs `sudo KIT_LANG=en sh relay/manage.sh remove` itself and asks for the admin password — do not run it with sudo. An ambiguous, duplicate or unverified marker stops removal before the service is touched. `local.conf` and the repository stay in place. [Upgrading from v1.0.0 and full rollback](docs/wiki/routes.md#upgrading).

## Security and limits

- Admin access is used for the optional `/etc/hosts` pin, service installation, removal and service operation. See [SECURITY.md](SECURITY.md). `local.conf` takes only unquoted `HOST`, `PORT` and `PEER_IP` assignments, not shell commands.
- The profile converter reads and preserves keys in the output profile. Keep it private.
- macOS only; Tailscale from `/Applications` (Standalone variant); Python ≥ 3.8, standard library only.
- Tested on macOS 27.2.1 (MacBook Pro, FileVault on), Tailscale Standalone, AmneziaVPN 5.1.1. Other versions are untested.

## Development

```sh
sh tests/run.sh             # offline tests: no VPN, no network, no keys
sh tools/privacy-check.sh  # personal data in tracked files, history and commit authors (the deny-list lives outside the repo)
```

CI (GitHub Actions): lint (shellcheck, pyflakes) and the privacy check run on Linux; the offline tests run on both Linux and macOS.

If you opted into AmneziaVPN autostart, follow the [version-specific removal instructions](docs/wiki/index.md#faq) first. **Never use the old 60-second build’s remover, even for a preview.** The new `upgrade.sh` stops if it cannot confirm absence.

`git pull` does not update the installed copy of `relay/sync.py`. Run `sh upgrade.sh --dry-run` in the matching Git clone to preview the steps offline. `sh upgrade.sh` checks the options and the working tree, fetches the tracked branch and checks for a safe fast-forward **before** removing the service. It then updates to that exact commit and runs `sh install.sh --yes`. For ZIP installs or manual recovery see the [wiki](docs/wiki/routes.md#upgrading).

## License

[MIT](LICENSE)
