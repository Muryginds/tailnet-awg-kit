**English** | [Русский](README.ru.md) · [Mini wiki](docs/wiki/index.md)

# tailnet-awg-kit — Tailscale and AmneziaVPN on one Mac

A macOS toolkit for keeping Tailscale devices reachable alongside a full-tunnel AmneziaWG profile. Use SSH, a NAS or a web app. **No HTTPS server required.** Prompts are in Russian; `y` accepts, Enter declines.

## The problem

Tailscale builds a private network between your devices (home server, laptop, phone). AmneziaVPN hides **all** traffic in an encrypted tunnel. Run both on a Mac and Tailscale starts losing things — and with it everything that goes through Tailscale (remote access to a home Mac mini, Hermes on it, SSH, file shares):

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
sh install.sh
```

Preview with `sh install.sh --dry-run --yes`. Run the installer **without sudo** from a trusted directory. Approve daemon installation and set the AmneziaVPN exclusions. Relay routes send traffic for those destinations outside the VPN. The installer finishes with `sh kit.sh verify`.

Skip HTTPS for SSH and NAS. For a web app, use `--server server.example.invalid:9443:100.100.1.2` (replace all values). This creates or replaces `local.conf`; without it, existing settings are reused. With `--server`, `--yes` also approves a hosts entry. A conflicting address stops installation.

### Modes and installation checks

- **Managed routes only (recommended)** — `sh install.sh`. Existing unmanaged routes are left alone. For one-time migration on a fresh install use `sh install.sh --migrate`. Confirm only routes you recognize. Enter declines; the service stays in the recommended mode.
- **Automatic adoption (advanced users)** — `sh install.sh --adopt-stale`. The service may recreate stale relay routes with the same gateway and interface even if another program created them. Rollback or uninstall can remove them. `--yes` alone never opts in.

`sudo sh relay/manage.sh install auto` accepts the same flags. On a fresh install it waits up to 30 seconds for the first job result and checks actual relay routes and source addresses. Failure here triggers rollback of the new service. Rerunning `install.sh` does not change an existing service’s policy; see Development below.

Finally `install.sh` checks the setup without `sudo`. Exit `4` means a required check failed. Local settings and a successfully installed service may remain. `WARN` and `SKIP` do not confirm connectivity. After importing the profile, enable both VPNs and rerun `sh kit.sh verify` (or `sh kit.sh verify en5` if you selected `en5`). If AWG is skipped, check access manually: some split profiles are not detected. `--dry-run` does not verify installation.

## What it does

1. **Relay bypass routes that survive DHCP.** A LaunchDaemon (every 5 minutes) keeps host routes to every Tailscale relay IPv4 via the physical gateway, outside the VPN tunnel. It journals the routes it created and **repairs them after the interface address changes** — the cause of "drops even without the VPN". Matching the gateway and interface does not establish ownership. See modes above.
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

AWG detection uses broad `utun` routes and may detect another VPN. `verify` samples two infrastructure IPv4 addresses, not every address or IPv6. `check`, `diagnose` and `recover` require configured HTTPS.

## Verify and diagnose

| Command | What |
|---|---|
| `sh kit.sh verify` | no sudo; exit 0 when required checks pass, nonzero otherwise |
| `sh kit.sh verify en5` | verify a specific interface. `stale-unverified` means the owner of a stale route is unknown |
| `sh kit.sh check` | one HTTPS request to the server by name |
| `sh kit.sh diagnose` | by name and by IP, route and ping (the output contains addresses — do not paste it into issues) |
| `sh kit.sh recover` | check without disconnecting. Local only: `--reconnect` permits a disconnect after two connection failures |

| What you see | Why | What to do |
|---|---|---|
| Drops now and then **without** the VPN; `verify` shows `stale-*` | relay routes kept an obsolete source after DHCP | the default daemon repairs only managed routes; check other VPNs before migration |
| Service by name fails under the VPN, by IP works (`diagnose`) | the VPN's DNS does not know MagicDNS | the `/etc/hosts` line (`install.sh` adds it) |
| Tailscale `offline` under the VPN while relays work | control plane goes into the tunnel | add `192.200.0.0/24` and `199.165.136.0/24` to the VPN exclusions |
| "No internet at all" under the VPN | usually the VPN profile's DNS, not routes | under the VPN: `ping -c 2 1.1.1.1` and `dig +time=3 @1.1.1.1 example.com`; if both answer, routes are not the problem |
| `verify` shows `conflicts` / `other-path` | someone else's routes to relay addresses (another VPN, manual) | the daemon never adopts foreign routes; remove them yourself if they are your old leftovers |

## Uninstall

```sh
sudo sh relay/manage.sh remove                 # daemon and its routes
```

Inspect `/etc/hosts` manually and remove only your own lines. [Upgrading from v1.0.0 and full rollback](docs/wiki/routes.md).

## Security and limits

- Admin access is used for the optional `/etc/hosts` pin, service installation, removal and service operation. See [SECURITY.md](SECURITY.md). `local.conf` takes only unquoted `HOST`, `PORT` and `PEER_IP` assignments, not shell commands.
- The profile converter reads and preserves keys in the output profile. Keep it private.
- macOS only; Tailscale from `/Applications` (Standalone variant); Python ≥ 3.8, standard library only.

## Development

```sh
sh test.sh                 # offline tests: no VPN, no network, no keys
sh tools/privacy-check.sh  # personal data in tracked files, history and commit authors (the deny-list lives outside the repo)
```

CI (GitHub Actions, macOS): tests, shellcheck, pyflakes, privacy check. The daemon is **not** updated by `git pull` — reinstall from the directory of the installed version: `sudo sh relay/manage.sh remove` → `git pull` → `sudo sh relay/manage.sh install auto`.

## License

[MIT](LICENSE)
