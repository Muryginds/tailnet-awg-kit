"""macOS relay planner and narrow, opt-in updater. No global PF writes."""
import argparse
import contextlib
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
    ips = {ipaddress.IPv4Address(n['IPv4']) for region in data['Regions'].values()
           for n in region['Nodes'] if n.get('IPv4')}
    if not 0 < len(ips) <= 1024 or not all(i.is_global and not i.is_multicast for i in ips):
        raise ValueError('invalid public DERP IPv4 list')
    return sorted(map(str, ips))


def output(*args):
    return subprocess.check_output(args, text=True, timeout=30)


def gateway(dev, routes, hardware=None):
    pairs = {(r[3], r[1]) for line in routes.splitlines() if len(r := line.split()) >= 4
             and r[0] == 'default' and re.fullmatch(r'en[0-9]+', r[3])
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
        own = {ipaddress.ip_address(s) for s in status['Self']['TailscaleIPs']}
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

    def load(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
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
        else:
            self.save()  # Never authorize deletes from an earlier boot.


@contextlib.contextmanager
def route_journal(path=STATE):
    # The parent is a trusted system directory. Never unlink the locked inode.
    path.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        s = os.fstat(fd)
        if s.st_uid != os.geteuid() or stat.S_IMODE(s.st_mode) != 0o700:
            raise ValueError('unsafe route state directory')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        boot = output('/usr/sbin/sysctl', '-n', 'kern.bootsessionuuid').strip().lower()
        if not BOOT_ID.fullmatch(boot):
            raise ValueError('cannot identify current boot')
        journal = Journal(path / 'owned.json', fd, boot)
        journal.load()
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
        if 'I' in flags and len(row) == 4:
            scoped[addr] = (gw, dev)
        else:
            eligible = (addr not in hosts and len(row) == 4 and flags in ('UGHS', 'UGHSg'))
            hosts[addr] = (gw, dev) if eligible else CONFLICT
    # For a socket bound to the interface the kernel copies our unscoped route into a
    # scoped twin with the same gateway and interface. It shares the route's fate; any
    # other scoped route stays foreign.
    for addr, pair in scoped.items():
        if hosts.get(addr) != pair:
            hosts[addr] = CONFLICT
    return hosts, scoped


def live_routes():
    return parse_routes()[0]


def scoped_routes():
    return parse_routes()[1]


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
    """Darwin fixes a static route's source address at creation. After DHCP moves the
    interface address, netstat still shows the same gateway and interface, yet TCP to
    the route fails with EADDRNOTAVAIL and UDP leaves with the obsolete source."""
    if pair not in addresses:
        try:
            gw, dev = pair
            addresses[pair] = interface_address(dev, gw)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f'cannot verify source address on {pair[1]}: {exc}', file=sys.stderr)
            addresses[pair] = None
    if addresses[pair] is None:
        return False  # Cannot judge; leave the route alone.
    try:
        return route_source(ip) != addresses[pair]
    except OSError:
        return True  # No source can be selected: the route is unusable.


def stale_relays(ips, pair):
    """Relay routes present with pair whose kernel source address is obsolete."""
    live = live_routes()
    addresses = {}
    return [ip for ip in ips if live.get(ip) == pair and source_is_stale(ip, pair, addresses)]


def route_command(op, ip, pair, scope=None):
    gw, dev = pair
    command = ['/sbin/route', '-n', op, '-host'] + (['-ifscope', dev] if scope else []) + [ip, gw]
    if not scope:
        command += ['-ifp', dev]
    reply = output(*command).strip()
    expected = f'{op} host {ip}: gateway {gw}'
    # Darwin route can print a kernel error but exit zero (including EEXIST). The
    # scoped wording is not verified here; its effect is checked in the tables.
    if not reply.startswith(expected) or (not scope and reply != expected):
        raise ValueError(f'route {op} not confirmed: {reply}')


def reconcile(journal, desired, finish=None):
    desired = validate_routes(desired)
    owned = journal.owned
    addresses = {}  # (gateway, interface) -> source address the kernel must use now
    undo = []

    def forget(ip):
        if ip in owned:
            del owned[ip]
            journal.save()

    def mutate(op, ip, pair, inverses, scope=None):
        # During either syscall the durable record must NOT claim ownership.
        # A crash can strand a route, but recovery cannot adopt a lookalike.
        if op == 'delete' and not scope:
            forget(ip)
        table = scoped_routes if scope else live_routes
        expected = pair if op == 'delete' else None
        present = table().get(ip)
        if present != expected and not (op == 'add' and present == pair):
            print(f'skipping changed route {ip}', file=sys.stderr)
            return False
        route_command(op, ip, pair, scope)
        inverses.append(('delete' if op == 'add' else 'add', ip, pair, scope))
        after = pair if op == 'add' else None
        if table().get(ip) != after:
            # We observed a conflicting successor. A later matching tuple is
            # not evidence that it is the route we just created or removed.
            inverses.pop()
            raise ValueError(f'route {op} postcondition failed for {ip}')
        if op == 'add' and not scope:
            owned[ip] = pair
            journal.save()
        return True

    try:
        live = live_routes()
        for ip, old in list(owned.items()):
            if live.get(ip) != old:
                if ip in live:
                    print(f'leaving drifted route {ip} untouched', file=sys.stderr)
                forget(ip)  # Absent/drifted: no longer ours, even if it returns.
            elif desired.get(ip) != old or source_is_stale(ip, old, addresses):
                # The scoped twin goes first: it is a kernel copy of this very route
                # and must not outlive it with an obsolete source address.
                if scoped_routes().get(ip) == old and not mutate('delete', ip, old, undo, old[1]):
                    continue
                if mutate('delete', ip, old, undo):
                    live.pop(ip)
        for ip, pair in desired.items():
            if ip in owned:
                continue
            if ip in live:
                print(f'skipping preexisting route {ip}', file=sys.stderr)
            else:
                mutate('add', ip, pair, undo)
        if finish:
            finish()
    except BaseException as exc:
        errors = []
        for op, ip, pair, scope in reversed(undo):
            try:
                if not mutate(op, ip, pair, [], scope):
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
    modes.add_argument('--apply', action='store_true', help='reconcile relay host routes')
    modes.add_argument('--cleanup-owned', action='store_true', help='remove verified owned routes only')
    parser.add_argument('--pf', metavar='utunN', help='also plan rules for a dedicated PF anchor')
    args = parser.parse_args()
    if not re.fullmatch(r'auto|en[0-9]+', args.interface) or (args.pf and not re.fullmatch(r'utun[0-9]+', args.pf)):
        parser.error('expected auto/enN and optionally --pf utunN')
    if (args.apply or args.cleanup_owned) and (os.geteuid() or sys.platform != 'darwin'):
        parser.error('route changes require macOS and root')
    if args.cleanup_owned:
        if args.pf or args.interface != 'auto':
            parser.error('--cleanup-owned does not take PF or interface options')
        with route_journal() as journal:
            reconcile(journal, {})
        return
    if args.apply:
        legacy = 'local.tailscale-awg-bypass'
        if (os.path.lexists(f'/Library/LaunchDaemons/{legacy}.plist') or
                subprocess.run(['/bin/launchctl', 'print', f'system/{legacy}'], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10).returncode == 0):
            parser.error('legacy daemon present; refusing changes')
    # PF mutations are reserved for the installed job; manager verifies the
    # anchor was dedicated and empty before acquiring it for this install.
    if args.apply and args.pf:
        helper = f'/Library/PrivilegedHelperTools/{ANCHOR}.py'
        if os.path.abspath(__file__) != helper:
            parser.error('PF apply requires manage.sh install')
        with open(f'/Library/LaunchDaemons/{ANCHOR}.plist', 'rb') as f:
            job = plistlib.load(f)
        if job.get('ProgramArguments') != ['/usr/bin/python3', '-I', helper, '--apply', args.interface, '--pf', args.pf]:
            parser.error('installed job has not opted in to this PF configuration')
    if not args.apply:
        dev, gw, ips, rules = plan(args)
        print(f'{dev}: {len(ips)} IPv4 relay addresses via {gw}; no changes')
        try:
            stale = stale_relays(ips, (gw, dev))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f'staleness not checked: {exc}', file=sys.stderr)
        else:
            if stale:
                print(f'{len(stale)} relay routes keep an obsolete source address; the daemon re-adds them', file=sys.stderr)
        if rules:
            print(rules, end='')
        return
    with route_journal() as journal:
        try:
            dev, gw, ips, rules = plan(args)
            if rules:
                pf_ready()
                pf_load(rules, check=True)
            reconcile(journal, dict.fromkeys(ips, (gw, dev)),
                      (lambda: pf_load(rules)) if rules else None)
        except Exception:
            if args.pf:
                pf_load('')  # Withdraw only our anchor; never flush global states.
            raise


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
