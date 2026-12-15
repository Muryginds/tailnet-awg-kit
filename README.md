**English** | [Русский](README.ru.md)

# tailnet-awg-kit — Tailscale and AmneziaVPN on one Mac

A small macOS toolkit that keeps [Tailscale](https://tailscale.com) working when [AmneziaVPN](https://amnezia.org) (AmneziaWG, full-tunnel mode) is on — and fixes the "it drops every now and then **without** the VPN too" case. One-command install, an end-to-end `verify`, no third-party dependencies. *The scripts print their messages in Russian; this README explains everything in English.*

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

`install.sh` asks for the **name, port and Tailscale IPv4** of the server that must always be reachable (`tailscale status` shows the IP), writes `local.conf`, pins the name in `/etc/hosts` (asks for your password), tells you exactly what to add in AmneziaVPN, installs the relay-route daemon (`sudo`) and finishes with `sh kit.sh verify`. `sh install.sh --dry-run --yes` prints the whole plan and changes nothing. Read a script before running it with `sudo`; it is short.

If you do not use the VPN, `sh install.sh` followed by `sh kit.sh verify` is all you need.

## What it does

1. **Relay bypass routes that survive DHCP.** A LaunchDaemon (every 5 minutes) keeps host routes to every Tailscale relay IPv4 via the physical gateway, outside the VPN tunnel. It journals the routes it created and **repairs them after the interface address changes** — the cause of "drops even without the VPN". Routes that are not its own are never touched, with one exception: a route to a relay with exactly its gateway and interface that is owned by nobody and verifiably carries an obsolete source address is replaced — it cannot work for anyone anyway.
2. **The four VPN exclusions.** `install.sh` shows the four ranges AmneziaVPN must leave alone, or `sh kit.sh setup original.conf split.conf` prepares a profile with them (keys, server and obfuscation parameters are copied verbatim; only `AllowedIPs` changes).
3. **Name resolution under the VPN.** The server's tailnet name is pinned in `/etc/hosts` so it always resolves to its Tailscale IP even though MagicDNS is blocked by the VPN.
4. **Verification.** `sh kit.sh verify` runs ten read-only checks and prints `PASS` / `FAIL` / `WARN` / `SKIP` with a remediation hint per line; the exit code is non-zero on any `FAIL`.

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

Without `192.200.0.0/24` Tailscale reports `offline` under the VPN and stops updating its network map even though the relays work. Alternative for fresh imports and other devices — a profile with the same exclusions:

```sh
sh kit.sh setup ~/Downloads/original.conf ~/Downloads/split.conf   # the output stays outside the repository
```

Import `split.conf` **instead of** the old profile — same server, same keys, different `AllowedIPs`.

DNS: while connected, AmneziaVPN answers only its own resolver (`1.1.1.1`) on port 53, so MagicDNS cannot work — that is what the `/etc/hosts` pin is for. Direct connections under the VPN stay relayed (~80 ms) because the server's public IP goes into the tunnel; unnoticeable for remote access.

## Verify and diagnose

| Command | What |
|---|---|
| `sh kit.sh verify` | all ten checks at once, with hints; exit 0 / 1 |
| `sudo sh kit.sh verify` | same, but the daemon's journal is read exactly (without sudo a closed journal shows as `stale-unverified`) |
| `sh kit.sh check` | one HTTPS request to the server by name |
| `sh kit.sh diagnose` | by name and by IP, route and ping (the output contains addresses — do not paste it into issues) |
| `sh kit.sh recover` | when there is no answer: reconnects **only** Tailscale, never the VPN |

| What you see | Why | What to do |
|---|---|---|
| Drops now and then **without** the VPN; `verify` shows `stale-*` | relay routes kept an obsolete source after DHCP | the daemon repairs them within 5 minutes; force it: `sudo /usr/bin/python3 -I relay/sync.py --apply auto` |
| Service by name fails under the VPN, by IP works (`diagnose`) | the VPN's DNS does not know MagicDNS | the `/etc/hosts` line (`install.sh` adds it) |
| Tailscale `offline` under the VPN while relays work | control plane goes into the tunnel | add `192.200.0.0/24` and `199.165.136.0/24` to the VPN exclusions |
| "No internet at all" under the VPN | usually the VPN profile's DNS, not routes | under the VPN: `ping -c 2 1.1.1.1` and `dig +time=3 @1.1.1.1 example.com`; if both answer, routes are not the problem |
| `verify` shows `conflicts` / `other-path` | someone else's routes to relay addresses (another VPN, manual) | the daemon never adopts foreign routes; remove them yourself if they are your old leftovers |

## Uninstall

```sh
sudo sh relay/manage.sh remove                 # daemon and its routes
sudo sed -i '' '/# tailnet-awg-kit: имя сервера/,+1d' /etc/hosts
```

Exclusions and the split profile are removed in the AmneziaVPN app. `local.conf` is just a file in the directory.

## Security and limits

- macOS only; Tailscale from `/Applications` (Standalone variant); Python ≥ 3.8, standard library only.
- Exactly two things run as root: the one-time installer and the daemon, which only adds/removes host routes to public relay IPv4 addresses through the physical gateway and keeps a root-only journal. It never changes the default route, DNS or global PF rules (PF is opt-in: `sudo sh relay/manage.sh install auto --pf utunN` loads rules into a dedicated, pre-created empty anchor only). Every privileged operation is listed in [`SECURITY.md`](SECURITY.md).
- The kit never reads or stores VPN keys; profiles are processed locally and stay outside Git.
- Direct connections under the VPN remain relayed.

## Development

```sh
sh test.sh                 # 60 offline tests: no VPN, no network, no keys
sh tools/privacy-check.sh  # personal data in tracked files, history and commit authors (the deny-list lives outside the repo)
```

CI (GitHub Actions, macOS): tests, shellcheck, pyflakes, privacy check. The daemon is **not** updated by `git pull` — reinstall from the directory of the installed version: `sudo sh relay/manage.sh remove` → `git pull` → `sudo sh relay/manage.sh install auto`.

## License

[MIT](LICENSE)
