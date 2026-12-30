# Mac acceptance: two VPNs and application access

Blank worksheet, not results. Keep a copy outside Git. One kit revision, profile and protection mode per run. Compare with the original setup.

**Safety first.** Work locally with independent access, a [rollback plan](routes.md) and secure copies of the installed sources, original profile and local config. Never rely on the connection under test. Do not weaken the kill switch for testing. Stop if required protection and access are incompatible. Network changes, installation, sleep, reboot and removal require separate owner approval. Do not run every scenario in sequence.

**Record:** date/time zone ___ · kit revision ___ · macOS ___ · Tailscale Standalone ___ · AmneziaVPN ___ · FileVault ___ · network A/B (no SSID) ___ · IPv4/dual stack ___ · kill switch ___ · observer ___ · autostart ___ · recovery budget ___ seconds.

## Measurements

Use the candidate directory and configured `local.conf` without sudo, `KIT_TEST` or `KIT_AWG`. These checks use the network. Keep raw system output, relay maps, addresses, names and keys private.

```sh
sh relay/manage.sh events-status
launchctl print system/local.tailnet-kit.relays | awk '/^[[:space:]]*(runs|last exit code) =/ {print}'
sh kit.sh verify --end-to-end --json
sh kit.sh doctor --json
# Separate IPv6 assessment:
sh kit.sh doctor --ipv6 --json
```

- Before each event record runs, last exit, check results, application access and an ordinary site. Use a trusted endpoint to check expected egress for each family; record only expected/unexpected/unknown. HTTP 2xx/3xx is not login. With Amnezia off use `--end-to-end`, not strict `doctor`.
- T0 is the event (wake for sleep). Measure network readiness, next run, first working application and internet independently in seconds from T0. Try the app before waiting for `doctor`. Repeat after 300 s without manual repair. Exceeding the agreed budget is a failure even if repair later works. Stop immediately on loss of protection or backup access.
- For N1–N3 first measure the ordinary service without the observer. `sh relay/manage.sh events-observe` in a separate terminal until Ctrl+C only predicts requests. Compare with a separately approved [observer run](routes.md#network-observer). Repeat each pair at least three times before claiming a speedup. A coincident timer or file change does not establish cause. Missing run counter means unconfirmed execution.

## Matrix

Use **—** not run, **OK** criterion met, **FAIL** violated, **?** insufficient evidence, **N/A** not applicable with reason. Unknown or blank is not success.

Route checks and `netcheck` run sequentially. If the network, gateway or VPN state changes between them, mark the observation **?** and repeat on a stable connection. Keep the original T0 for N1–N3.

| ID | Separate scenario | Acceptance evidence | Result |
|---|---|---|---|
| B1 | Tailscale then Amnezia | Both checks, app, ordinary site and intended egress work | — |
| B2 | Amnezia then Tailscale | Same without repair | — |
| N1 | Wi-Fi A → B → A | New path and access on each transition; no stale route | — |
| N2 | New IPv4 via DHCP, same gateway | Address actually changed, `routes_pass`, no stale source. Unchanged lease is inconclusive | — |
| N3 | Wake on same network | Record event, run and access separately; identify missing observations | — |
| V1 | IPv4 only | Base checks pass. Expect exit 1 and `v6_v4only` with `--ipv6`. Mark `v6_unknown` as **?**: exit 1 alone says nothing about IPv6 or app availability | — |
| V1T | No global IPv6 on physical interface; both IPv6 sample routes via VPN | Ordinary `doctor` passes. Expect `doctor --ipv6` to exit 1 with `v6_v4only`, `v6_control_tunnel`, `v6_log_tunnel` and `doctor_v4_tunnel` advice. Assess other failures separately. Verify actual IPv6 egress separately: `utun` proves neither delivery nor VPN identity | — |
| V2 | Dual stack | `v6_dual`, `v6_control_en`, `v6_log_en`; compare IPv4 and check both egress paths | — |
| V3 | Direct and relayed paths when available | Check app on each path against local Tailscale status. `v6_tcp_match` alone is insufficient | — |
| V4 | One relay unavailable, alternative exists | Lab or natural outage only: confirm alternate path and app; do not block production traffic | — |
| K1 | Each permitted Off / Soft / Hard mode | Expected protection holds. Record relay blocks separately from route failures. Skip unacceptable modes | — |
| K2 | Internet VPN drops in isolated lab | No forbidden egress including IPv6; assess access separately | — |
| R1 | Normal restart | Relay service, Amnezia, no Error 103, application and internet | — |
| R2 | FileVault unlock after more than 3 minutes with autostart enabled | Confirm service after unlock and no repeated attempts per boot; check VPN independently | — |
| U1 | Same revision and options | Matching healthy service not removed; no loss of access | — |
| U2 | Upgrade to a new revision | Interface, PF and route adoption policy preserved, app and internet work, observer stays off | — |
| U3 | Reinstall with same server | One owned hosts entry if pinned; unambiguous removal plan | — |
| U4 | Uninstall and restore profile | Only owned jobs, routes and pin removed; unrelated entries, config and repository retained | — |

**U1–U4 need separate approval.** Review `sh upgrade.sh --dry-run` or `sh uninstall.sh --dry-run` first. Before upgrading or replacing sources disable any observer using the installed revision as documented and confirm **absence** with `events-status`. Never bypass refusal or uncertain state. Compare U4 with baseline; manually retained config and profile are not service residue.

**Copy per run:** ID ___ · repeat ___ · T0 ___ · network +___ s · runs before/after ___ · new run +___ s and exit ___ · app +___ s · internet +___ s · v4/v6 egress ___ · after 300 s ___ · WARN/SKIP/FAIL codes only ___ · verdict/reason ___ .
