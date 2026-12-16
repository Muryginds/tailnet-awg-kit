"""macOS relay planner and narrow, opt-in updater. No global PF writes."""
import argparse
import contextlib
import errno
import fcntl
import stat
import tempfile
from pathlib import Path
import ipaddress
import json
import os
import plistlib
import re
import socket
import subprocess
import sys

PF = '/sbin/pfctl'
ANCHOR = 'local.tailnet-kit.relays'
TS = '/Applications/Tailscale.app/Contents/MacOS/Tailscale'


def addresses(data):
    if not isinstance(data, dict) or not isinstance(data.get('Regions'), dict):
        raise ValueError('unrecognized DERP map')
    ips = set()
    for region in data['Regions'].values():
        if not isinstance(region, dict) or not isinstance(region.get('Nodes'), list):
            raise ValueError('unrecognized DERP map')
        for node in region['Nodes']:
            if not isinstance(node, dict):
                raise ValueError('unrecognized DERP map')
            raw = node.get('IPv4')
            if raw is None or raw == '':
                continue
            if not isinstance(raw, str) or str(ipaddress.IPv4Address(raw)) != raw:
                raise ValueError('invalid DERP IPv4 address')
            ips.add(ipaddress.IPv4Address(raw))
    if not 0 < len(ips) <= 1024 or not all(i.is_global and not i.is_multicast for i in ips):
        raise ValueError('invalid public DERP IPv4 list')
    return sorted(map(str, ips))


def output(*args):
    return subprocess.check_output(args, text=True, timeout=30)


def gateway(dev, routes, hardware=None):
    pairs = {(r[3], r[1]) for line in routes.splitlines() if len(r := line.split()) >= 4
             and r[0] == 'default' and re.fullmatch(r'en[0-9]+', r[3])
             and 'U' in r[2] and 'G' in r[2] and not set('RB').intersection(r[2])
             and (dev != 'auto' or 'I' not in r[2])
             and dev in ('auto', r[3]) and (hardware is None or r[3] in hardware)}
    if len(pairs) != 1:
        raise ValueError('no unique enN/default gateway pair; select an interface or inspect routes')
    iface, gw = pairs.pop()
    return iface, str(ipaddress.IPv4Address(gw))


def relay_cli():
    os.environ['TAILSCALE_BE_CLI'] = '1'
    if os.geteuid() != 0:
        return [TS]
    uid = os.stat('/dev/console').st_uid
    if uid < 501:
        raise ValueError('no logged-in user')
    return ['/usr/bin/sudo', '-n', '-u', f'#{uid}', '--', '/usr/bin/env', 'TAILSCALE_BE_CLI=1', TS]


def pf_rules(dev, tun, ips, self_ips):
    rules = [f'table <ts_derp> const {{ {", ".join(ips)} }}']
    for proto, dest, ports in [('tcp', '{ 192.200.0.0/24, 199.165.136.0/24 }', '{ 80, 443 }'),
                               ('tcp', '<ts_derp>', '{ 80, 443 }'), ('udp', '<ts_derp>', '3478')]:
        rules.append(f'pass out quick on {dev} inet proto {proto} from ({dev}) to {dest} port {ports} keep state')
    for ip in self_ips:
        fam, net = ('inet', '100.64.0.0/10') if ip.version == 4 else ('inet6', 'fd7a:115c:a1e0::/48')
        if ip not in ipaddress.ip_network(net):
            raise ValueError('unexpected Tailscale self IP')
        rules.extend([f'pass out quick on {tun} {fam} from {ip} to {net} no state',
                      f'pass in quick on {tun} {fam} from {net} to {ip} no state'])
    return '\n'.join(rules) + '\n'


def plan(args):
    hardware = set(re.findall(r'^Device: (en[0-9]+)$',
                   output('/usr/sbin/networksetup', '-listallhardwareports'), re.M))
    dev, gw = gateway(args.interface, output('/usr/sbin/netstat', '-rn', '-f', 'inet'), hardware)
    cli = relay_cli()
    ips = addresses(json.loads(output(*cli, 'debug', 'derp-map')))
    rules = None
    if args.pf:
        status = json.loads(output(*cli, 'status', '--json'))
        node = status.get('Self') if isinstance(status, dict) else None
        own_ips = node.get('TailscaleIPs') if isinstance(node, dict) else None
        if not isinstance(own_ips, list) or not all(isinstance(s, str) for s in own_ips):
            raise ValueError('unrecognized Tailscale status')
        own = {ipaddress.ip_address(s) for s in own_ips}
        bound = {m.group(1).partition('%')[0] for m in re.finditer(r'^\s*inet6?\s+(\S+)',
                 output('/sbin/ifconfig', args.pf), re.M)}
        if status.get('BackendState') != 'Running' or not own or not all(str(ip) in bound for ip in own):
            raise ValueError('selected utun does not match running Tailscale self addresses')
        rules = pf_rules(dev, args.pf, ips, sorted(own, key=lambda i: (i.version, int(i))))
    return dev, gw, ips, rules


def pf_load(rules, check=False):
    subprocess.run([PF, '-a', ANCHOR] + (['-n'] if check else []) + ['-f', '-'],
                   input=rules, text=True, check=True, timeout=30)


def pf_ready():
    if not re.search(r'^Status: Enabled\b', output(PF, '-s', 'info'), re.M):
        raise ValueError('PF must already be enabled')
    if f'anchor "{ANCHOR}" all' not in output(PF, '-sr').splitlines():
        raise ValueError('missing unconditional private filter anchor; refusing global PF changes')


STATE = Path('/private/var/run') / (ANCHOR + '.routes')
BOOT_ID = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')
CONFLICT = object()


def validate_routes(routes):
    if not isinstance(routes, dict) or len(routes) > 1024:
        raise ValueError('invalid route list')
    result = {}
    for ip, pair in routes.items():
        addr = ipaddress.IPv4Address(ip)
        if (str(addr) != ip or not addr.is_global or addr.is_multicast or
                not isinstance(pair, (list, tuple)) or len(pair) != 2):
            raise ValueError('invalid route record')
        gw, dev = pair
        if (str(ipaddress.IPv4Address(gw)) != gw or not isinstance(dev, str) or
                not re.fullmatch(r'en[0-9]+', dev)):
            raise ValueError('invalid route gateway/interface')
        result[ip] = gw, dev
    return result


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate key in route journal')
    return obj


class Journal:
    def __init__(self, path, directory, boot):
        self.path, self.directory, self.boot = path, directory, boot
        self.owned = {}

    def save(self):
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent))
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump({'version': 1, 'boot': self.boot, 'owned': self.owned}, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            os.fsync(self.directory)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def load(self, *, readonly=False):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            if not readonly:
                self.save()
            return
        with os.fdopen(fd, 'r') as f:
            s = os.fstat(fd)
            if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.geteuid()
                    or stat.S_IMODE(s.st_mode) != 0o600 or s.st_size > 256 * 1024):
                raise ValueError('unsafe route journal')
            data = json.load(f, object_pairs_hook=unique_keys)
        if (not isinstance(data, dict) or set(data) != {'version', 'boot', 'owned'} or
                type(data['version']) is not int or data['version'] != 1 or
                not isinstance(data['boot'], str) or not BOOT_ID.fullmatch(data['boot'])):
            raise ValueError('unrecognized route journal')
        owned = validate_routes(data['owned'])
        if self.boot == data['boot']:
            self.owned = owned
        elif not readonly:
            self.save()  # Never authorize deletes from an earlier boot.


@contextlib.contextmanager
def route_journal(path=STATE, *, readonly=False):
    # The parent is a trusted system directory. Never unlink the locked inode.
    if not readonly:
        path.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        s = os.fstat(fd)
        if s.st_uid != os.geteuid() or stat.S_IMODE(s.st_mode) != 0o700:
            raise ValueError('unsafe route state directory')
        lock = fcntl.LOCK_SH if readonly else fcntl.LOCK_EX
        fcntl.flock(fd, lock | fcntl.LOCK_NB)
        boot = output('/usr/sbin/sysctl', '-n', 'kern.bootsessionuuid').strip().lower()
        if not BOOT_ID.fullmatch(boot):
            raise ValueError('cannot identify current boot')
        journal = Journal(path / 'owned.json', fd, boot)
        journal.load(readonly=readonly)
        yield journal
    finally:
        os.close(fd)


def parse_routes():
    """Return (eligible unscoped host routes, IFSCOPE host routes) from netstat."""
    # Include protocol-cloned and scoped routes. A longest-prefix lookup alone
    # cannot distinguish an absent host route from a default or a scoped twin.
    rows = [s.split() for s in output('/usr/sbin/netstat', '-rna', '-f', 'inet').splitlines() if s.strip()]
    if rows[:3] != [['Routing', 'tables'], ['Internet:'], ['Destination', 'Gateway', 'Flags', 'Netif', 'Expire']] or len(rows) == 3:
        raise ValueError('unrecognized IPv4 routing table')
    hosts, scoped = {}, {}
    for row in rows[3:]:
        if len(row) not in (4, 5):
            raise ValueError('malformed IPv4 route')
        dest, gw, flags, dev = row[:4]
        if dest == 'default':
            continue
        base, sep, prefix = dest.partition('/')
        parts = base.split('.')  # Darwin abbreviates network destinations.
        if not 1 <= len(parts) <= 4 or any(not re.fullmatch('[0-9]{1,3}', p) for p in parts):
            raise ValueError('unrecognized IPv4 destination: ' + dest)
        addr = str(ipaddress.IPv4Address('.'.join(parts + ['0'] * (4-len(parts)))))
        if sep and (not prefix.isdigit() or not 0 <= int(prefix) <= 32):
            raise ValueError('unrecognized IPv4 prefix: ' + dest)
        if (sep and prefix != '32') or (not sep and len(parts) < 4):
            if 'H' in flags:
                raise ValueError('unexpected host route notation: ' + dest)
            continue
        if 'W' in flags and 'I' in flags and 'L' not in flags:
            # The kernel's clone of a host route for an interface-bound socket
            # (RTF_WASCLONED|RTF_IFSCOPE through a gateway, with an Expire
            # column: "UGHW3Ig en0 1514"). route(8) cannot set W, so this is
            # cache, not a setting. After DHCP moves the interface address the
            # parent host route is purged while sockets keep their clones
            # alive; treating them as a conflict would block the repair
            # forever. Link-layer clones (L, "link#N") still count: they say
            # another interface claims the address.
            continue
        if 'I' in flags:
            # A scoped route blocks writes to this destination unless it carries
            # exactly the gateway and interface of a route we own: then it is the
            # kernel's copy of that route for interface-bound sockets. Provenance
            # is never inferred from flags or netstat row order.
            eligible = len(row) == 4 and flags in ('UGHSI', 'UGHSIg')
            scoped[addr] = (gw, dev) if eligible and addr not in scoped else CONFLICT
            continue
        eligible = addr not in hosts and len(row) == 4 and flags in ('UGHS', 'UGHSg')
        hosts[addr] = (gw, dev) if eligible else CONFLICT
    return hosts, scoped


def live_routes(*, preview=False):
    hosts, scoped = parse_routes()
    for ip, pair in scoped.items():
        # A single matching twin does not prevent a read-only source check.
        # This says nothing about ownership; writes still require a fresh guard.
        if not preview or hosts.get(ip) != pair:
            hosts[ip] = CONFLICT
    return hosts


def route_source(ip):
    """IPv4 source the kernel selects for ip; the UDP connect sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((ip, 9))
        return s.getsockname()[0]


def interface_address(dev, gw):
    """Current IPv4 of dev on the subnet that contains gw, or None if ambiguous."""
    gw = int(ipaddress.IPv4Address(gw))
    found = {int(ipaddress.IPv4Address(a)) for a, m in re.findall(
        r'^\s*inet (\S+) netmask (0x[0-9a-fA-F]+)', output('/sbin/ifconfig', dev), re.M)
        if int(ipaddress.IPv4Address(a)) & int(m, 16) == gw & int(m, 16)}
    return str(ipaddress.IPv4Address(found.pop())) if len(found) == 1 else None


def source_is_stale(ip, pair, addresses):
    """Return True for stale, False for healthy, None for an inconclusive probe."""
    if pair not in addresses:
        try:
            gw, dev = pair
            addresses[pair] = interface_address(dev, gw)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f'cannot verify source address on {pair[1]}: {exc}', file=sys.stderr)
            addresses[pair] = None
    if addresses[pair] is None:
        return None
    try:
        return route_source(ip) != addresses[pair]
    except OSError as exc:
        if exc.errno == errno.EADDRNOTAVAIL:
            return True
        print(f'cannot verify source for {ip}: {exc}', file=sys.stderr)
        return None


def preview_sources(ips, pair):
    """Classify a snapshot, without creating or refreshing the private journal."""
    try:
        with route_journal(STATE, readonly=True) as journal:
            owned = journal.owned
            live = live_routes(preview=True)
    except FileNotFoundError as exc:
        if exc.filename != str(STATE):
            raise
        owned = {}
        live = live_routes(preview=True)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'ownership unverified: {exc}', file=sys.stderr)
        owned = None
        live = live_routes(preview=True)
    counts = dict.fromkeys(('healthy', 'stale-owned', 'stale-unmanaged', 'stale-unverified',
                            'conflicts', 'unknown', 'absent', 'other-path'), 0)
    addresses = {}
    for ip in ips:
        if ip not in live:
            key = 'absent'
        elif live[ip] is CONFLICT:
            key = 'conflicts'
        elif live[ip] != pair:
            key = 'other-path'
        else:
            stale = source_is_stale(ip, pair, addresses)
            if stale is None:
                key = 'unknown'
            elif not stale:
                key = 'healthy'
            elif owned is None:
                key = 'stale-unverified'
            else:
                key = 'stale-owned' if owned.get(ip) == pair else 'stale-unmanaged'
        counts[key] += 1
    return counts


def route_command(op, ip, pair):
    gw, dev = pair
    reply = output('/sbin/route', '-n', op, '-host', ip, gw, '-ifp', dev).strip()
    # Darwin can append a kernel error to the success prefix and exit zero.
    if reply != f'{op} host {ip}: gateway {gw}':
        raise ValueError(f'route {op} not confirmed: {reply}')


def drop_scoped(ip, pair):
    """Remove the kernel's scoped copy of our own route; the kernel recreates
    it on the next interface-bound lookup, so there is nothing to roll back."""
    hosts, scopes = parse_routes()
    if hosts.get(ip) != pair or scopes.get(ip) != pair:
        raise ValueError(f'scoped route changed before delete for {ip}')
    gw, dev = pair
    reply = output('/sbin/route', '-n', 'delete', '-host', '-ifscope', dev, ip, gw).strip()
    if reply != f'delete host {ip}: gateway {gw}':
        raise ValueError(f'scoped route delete not confirmed: {reply}')
    if ip in parse_routes()[1]:
        raise ValueError(f'scoped route delete postcondition failed for {ip}')


def confirm_migration(ip, pair):
    gw, dev = pair
    try:
        reply = input(f'{ip} через {gw} ({dev}): владелец неизвестен, исходный адрес устарел. '
                      'Пересоздать и принять под управление? При удалении службы или откате '
                      'маршрут может быть удалён. [да/нет, по умолчанию нет] ')
    except EOFError:
        return False
    return reply.strip().lower() in ('да', 'yes', 'y')


def reconcile(journal, desired, finish=None, *, adopt_stale=False, confirm=None):
    desired = validate_routes(desired)
    owned = journal.owned
    addresses = {}  # (gateway, interface) -> source address the kernel must use now
    undo = []

    def forget(ip):
        if ip in owned:
            del owned[ip]
            journal.save()

    def mutate(op, ip, pair, inverses):
        # A crash can strand a route, but recovery must not adopt a lookalike.
        if op == 'delete':
            forget(ip)
        expected = pair if op == 'delete' else None
        if live_routes().get(ip) != expected:
            print(f'skipping changed route {ip}', file=sys.stderr)
            return False
        route_command(op, ip, pair)
        inverses.append(('delete' if op == 'add' else 'add', ip, pair))
        hosts, scopes = parse_routes()
        if op == 'add':
            # The kernel may already have made its interface-bound copy of the
            # route we just created: same pair, no conflict.
            if hosts.get(ip) != pair or scopes.get(ip, pair) != pair:
                inverses.pop()
                raise ValueError(f'route {op} postcondition failed for {ip}')
            owned[ip] = pair
            journal.save()
        elif hosts.get(ip) is not None or ip in scopes:
            inverses.pop()
            raise ValueError(f'route {op} postcondition failed for {ip}')
        return True

    try:
        live, scoped = parse_routes()
        # Removal must be retryable. Check before deleting any other routes;
        # ordinary relay rotation still needs to retire entries at capacity.
        if not desired:
            for ip, old in owned.items():
                if live.get(ip) is CONFLICT:
                    raise ValueError(f'cleanup blocked: ambiguous route for {ip}; inspect it manually')
                if live.get(ip) == old and ip in scoped and scoped[ip] != old:
                    raise ValueError(f'cleanup blocked by scoped conflict for {ip}')
        for ip, old in list(owned.items()):
            if live.get(ip) is CONFLICT:
                # A dynamic duplicate or another ineligible row for our destination
                # is not evidence that the route drifted. Keep ownership, skip writes.
                print(f'deferring ambiguous route {ip}', file=sys.stderr)
                continue
            if live.get(ip) != old:
                if ip in live:
                    print(f'leaving drifted route {ip} untouched', file=sys.stderr)
                forget(ip)  # Absent/drifted: no longer ours, even if it returns.
            elif ip in scoped and scoped[ip] != old:
                print(f'skipping scoped conflict {ip}', file=sys.stderr)
                if ip not in desired:
                    forget(ip)
            elif desired.get(ip) != old or source_is_stale(ip, old, addresses) is True:
                # The scoped copy of this very route goes first: it shares the route's
                # fate and would otherwise mask the parent's removal from netstat.
                if ip in scoped:
                    drop_scoped(ip, old)
                    scoped.pop(ip)
                repair = desired.get(ip) == old
                # Repair one relay before disturbing the next. If re-add fails,
                # the inverse of the delete is still available for rollback.
                checkpoint = len(undo)
                if not mutate('delete', ip, old, undo):
                    if not desired:
                        raise ValueError(f'cleanup interrupted: route changed; inspect {ip} manually')
                    continue
                if repair:
                    if not mutate('add', ip, old, undo):
                        raise ValueError(f'conflict during source repair for {ip}')
                    # The original tuple is already restored. Do not churn it again
                    # during rollback, even when we cannot verify the new source.
                    del undo[checkpoint:]
                    addresses.pop(old, None)
                    if source_is_stale(ip, old, addresses) is not False:
                        raise ValueError(f'cannot confirm repaired source for {ip}')
                else:
                    live.pop(ip)
        for ip, pair in desired.items():
            if ip in owned:
                continue
            # A matching tuple cannot prove ownership. Never persist one-time consent.
            if ((adopt_stale or confirm is not None) and ip not in scoped and live.get(ip) == pair
                    and source_is_stale(ip, pair, addresses) is True):
                if confirm is not None:
                    if not confirm(ip, pair):
                        continue
                    addresses.clear()
                    if source_is_stale(ip, pair, addresses) is not True:
                        continue
                checkpoint = len(undo)
                if mutate('delete', ip, pair, undo) and mutate('add', ip, pair, undo):
                    del undo[checkpoint:]
                    addresses.pop(pair, None)
                    if source_is_stale(ip, pair, addresses) is not False:
                        raise ValueError(f'cannot confirm adopted source for {ip}')
            elif ip in live or ip in scoped:
                print(f'skipping preexisting route {ip}', file=sys.stderr)
            else:
                mutate('add', ip, pair, undo)
        if finish:
            finish()
    except BaseException as exc:
        errors = []
        for op, ip, pair in reversed(undo):
            try:
                if not mutate(op, ip, pair, []):
                    errors.append(ip + ': conflicting route')
            except Exception as err:
                errors.append(f'{ip}: {err}')
        if errors:
            raise ValueError('route rollback incomplete: ' + '; '.join(errors)) from exc
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('interface', nargs='?', default='auto')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--check-routes', action='store_true', help='read-only; require every relay route to be healthy')
    modes.add_argument('--apply', action='store_true', help='reconcile relay host routes')
    modes.add_argument('--cleanup-owned', action='store_true', help='remove verified owned routes only')
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument('--migrate', action='store_true', help='confirm each stale unmanaged route once')
    policy.add_argument('--adopt-stale', action='store_true', help='expert: take over stale unmanaged relay routes')
    parser.add_argument('--pf', metavar='utunN', help='also plan rules for a dedicated PF anchor')
    args = parser.parse_args()
    if not re.fullmatch(r'auto|en[0-9]+', args.interface) or (args.pf and not re.fullmatch(r'utun[0-9]+', args.pf)):
        parser.error('expected auto/enN and optionally --pf utunN')
    if (args.apply or args.cleanup_owned) and (os.geteuid() or sys.platform != 'darwin'):
        parser.error('route changes require macOS and root')
    if args.migrate and (not args.apply or not sys.stdin.isatty()):
        parser.error('--migrate requires an interactive foreground --apply')
    if args.adopt_stale and not args.apply:
        parser.error('--adopt-stale requires --apply')
    if args.cleanup_owned:
        if args.adopt_stale or args.pf or args.interface != 'auto':
            parser.error('--cleanup-owned does not take PF or interface options')
        with route_journal() as journal:
            reconcile(journal, {})
        return
    if args.apply:
        legacy = 'local.tailscale-awg-bypass'
        if os.path.lexists(f'/Library/LaunchDaemons/{legacy}.plist'):
            parser.error('legacy daemon present; refusing changes')
        rc = subprocess.run(['/bin/launchctl', 'print', f'system/{legacy}'], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=10).returncode
        if rc == 0:
            parser.error('legacy daemon present; refusing changes')
        if rc != 113:
            parser.error(f'cannot determine legacy daemon status (launchctl print: {rc}); refusing changes')
    # PF mutations are reserved for the installed job; manager verifies the
    # anchor was dedicated and empty before acquiring it for this install.
    if args.apply and args.pf:
        helper = f'/Library/PrivilegedHelperTools/{ANCHOR}.py'
        if os.path.abspath(__file__) != helper:
            parser.error('PF apply requires manage.sh install')
        with open(f'/Library/LaunchDaemons/{ANCHOR}.plist', 'rb') as f:
            job = plistlib.load(f)
        expected = ['/usr/bin/python3', '-I', helper, '--apply', args.interface, '--pf', args.pf]
        if args.adopt_stale:
            expected.append('--adopt-stale')
        if job.get('ProgramArguments') != expected:
            parser.error('installed job has not opted in to this PF configuration')
    if not args.apply:
        dev, gw, ips, rules = plan(args)
        print(f'{dev}: {len(ips)} IPv4 relay addresses via {gw}; no changes')
        try:
            counts = preview_sources(ips, (gw, dev))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            if args.check_routes:
                raise
            print(f'staleness not checked: {exc}', file=sys.stderr)
        else:
            print(' '.join(f'{key}={value}' for key, value in counts.items()))
            if args.check_routes and (not ips or counts['healthy'] != len(ips)):
                raise ValueError('not all relay routes are healthy; inspect counts above')
        if rules:
            print(rules, end='')
        return
    with route_journal() as journal:
        loaded = []  # rules this run actually put into the anchor

        def finish():
            pf_load(rules)
            loaded.append(True)

        try:
            dev, gw, ips, rules = plan(args)
            if rules:
                pf_ready()
                pf_load(rules, check=True)
            reconcile(journal, dict.fromkeys(ips, (gw, dev)),
                      finish if rules else None, adopt_stale=args.adopt_stale,
                      confirm=confirm_migration if args.migrate else None)
        except Exception:
            if loaded:
                pf_load('')  # Withdraw only our anchor; never flush global states.
            # Nothing loaded in this run: the previous run's rules stay with
            # its routes instead of leaving routes without rules.
            raise


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
