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
import signal
import socket
import subprocess
import sys
import time

PF = '/sbin/pfctl'
ANCHOR = 'local.tailnet-kit.relays'
RETRY_DELAY = 20  # seconds between the bounded retries of a transient --apply failure (issue #8)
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
        self.pending = {}  # inspection only: never authorizes delete or adoption

    def save(self):
        validate_routes(self.owned)
        validate_routes(self.pending)
        if self.owned.keys() & self.pending.keys():
            raise ValueError('conflicting route journal entries')
        data = {'version': 1, 'boot': self.boot, 'owned': self.owned}
        if self.pending:
            data.update(version=2, pending=self.pending)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent))
        try:
            with os.fdopen(fd, 'w') as f:
                json.dump(data, f)
                f.flush()
                if f.tell() > 256 * 1024:
                    raise ValueError('oversized route journal')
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
        keys = {1: {'version', 'boot', 'owned'}, 2: {'version', 'boot', 'owned', 'pending'}}
        if (not isinstance(data, dict) or type(data.get('version')) is not int or
                set(data) != keys.get(data['version']) or
                not isinstance(data['boot'], str) or not BOOT_ID.fullmatch(data['boot'])):
            raise ValueError('unrecognized route journal')
        owned = validate_routes(data['owned'])
        pending = validate_routes(data.get('pending', {}))
        if owned.keys() & pending.keys():
            raise ValueError('conflicting route journal entries')
        if self.boot == data['boot']:
            self.owned = owned
            self.pending = pending
        elif not readonly:
            self.save()  # Never authorize deletes from an earlier boot.


@contextlib.contextmanager
def route_lock(path, *, readonly=False, wait=0):
    # The parent is a trusted system directory. Never unlink the locked inode.
    if not readonly:
        path.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        s = os.fstat(fd)
        if s.st_uid != os.geteuid() or stat.S_IMODE(s.st_mode) != 0o700:
            raise ValueError('unsafe route state directory')
        lock = fcntl.LOCK_SH if readonly else fcntl.LOCK_EX
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, lock | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait:
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('route journal busy; retry remove') from None
                time.sleep(min(0.1, remaining))
        yield fd
    finally:
        os.close(fd)


def stopping(path):
    # manage.sh creates this marker before acquiring the same lock.
    try:
        (path.parent / (ANCHOR + '.manage') / 'stopping').lstat()
    except FileNotFoundError:
        return False
    return True


@contextlib.contextmanager
def route_journal(path=STATE, *, readonly=False, applying=False, wait=0):
    with route_lock(path, readonly=readonly, wait=wait) as fd:
        if applying and stopping(path):
            raise ValueError('service stopping; refusing route changes')
        boot = output('/usr/sbin/sysctl', '-n', 'kern.bootsessionuuid').strip().lower()
        if not BOOT_ID.fullmatch(boot):
            raise ValueError('cannot identify current boot')
        journal = Journal(path / 'owned.json', fd, boot)
        journal.load(readonly=readonly)
        yield journal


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
            pending = len(journal.pending)
            live = live_routes(preview=True)
    except FileNotFoundError as exc:
        if exc.filename != str(STATE):
            raise
        owned = {}
        pending = 0
        live = live_routes(preview=True)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'ownership unverified: {exc}', file=sys.stderr)
        owned = None
        pending = 'unknown'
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
    counts['pending'] = pending  # journal-wide, not a relay health category
    return counts


class RouteExistsError(ValueError):
    """The kernel explicitly refused the add, rather than losing its reply."""


def route_command(op, ip, pair):
    gw, dev = pair
    reply = output('/sbin/route', '-n', op, '-host', ip, gw, '-ifp', dev).strip()
    # Darwin can append a kernel error to the success prefix and exit zero.
    expected = f'{op} host {ip}: gateway {gw}'
    if reply != expected:
        error = RouteExistsError if op == 'add' and reply == expected + ': File exists' else ValueError
        raise error(f'route {op} not confirmed: {reply}')


class ScopedDeleteRefused(ValueError):
    """The scoped delete was explicitly refused, not merely unconfirmed."""


def drop_scoped(ip, pair, snapshot):
    """Remove the kernel's scoped copy of our own route; the kernel recreates
    it on the next interface-bound lookup, so there is nothing to roll back."""
    hosts, scopes = snapshot(ip)
    if hosts.get(ip) != pair or scopes.get(ip) != pair:
        raise ValueError(f'scoped route changed before delete for {ip}')
    gw, dev = pair
    reply = output('/sbin/route', '-n', 'delete', '-host', '-ifscope', dev, ip, gw).strip()
    expected = f'delete host {ip}: gateway {gw}'
    if reply != expected:
        error = ScopedDeleteRefused if reply == expected + ': not in table' else ValueError
        raise error(f'scoped route delete not confirmed: {reply}')
    hosts, scopes = snapshot(ip)
    if ip in scopes:
        raise ValueError(f'scoped route delete postcondition failed for {ip}')
    return hosts.get(ip)


def confirm_migration(ip, pair):
    gw, dev = pair
    lang = (os.environ.get('KIT_LANG') or '').split('_')[0]
    if lang not in ('en', 'ru'):
        locale = (os.environ.get('LC_ALL', '') + os.environ.get('LC_MESSAGES', '')
                  + os.environ.get('LANG', '')).lower()
        lang = 'ru' if 'ru_' in locale else 'en'
    if lang == 'ru':
        prompt = (f'{ip} через {gw} ({dev}): владелец неизвестен, исходный адрес устарел. '
                  'Пересоздать и принять под управление? При удалении службы или откате '
                  'маршрут может быть удалён. [да/нет, по умолчанию нет] ')
    else:
        prompt = (f'{ip} via {gw} ({dev}): owner unknown, source address is stale. '
                  'Recreate and adopt? The route may be deleted when the service is removed '
                  'or rolled back. [y/n, default n] ')
    try:
        reply = input(prompt)
    except EOFError:
        return False
    return reply.strip().lower() in ('да', 'yes', 'y')


@contextlib.contextmanager
def defer_termination():
    # Never raise from a signal between a kernel write and recording its inverse.
    requested = False

    def request(signum, frame):
        nonlocal requested
        requested = True

    def check():
        if requested:
            raise InterruptedError('SIGTERM: stopping route update')

    previous = signal.signal(signal.SIGTERM, request)
    try:
        yield check
    finally:
        signal.signal(signal.SIGTERM, previous)


def reconcile(journal, desired, finish=None, *, adopt_stale=False, confirm=None, check_stop=lambda: None):
    desired = validate_routes(desired)
    owned = journal.owned
    addresses = {}  # (gateway, interface) -> source address the kernel must use now
    undo = []
    lost = set()

    def snapshot(guard=None):
        # Every guard observes the entire table, including during rollback.
        # A later matching tuple cannot restore continuity for a lost parent.
        previous = None
        while True:
            hosts, scopes = parse_routes()
            current = hosts.get(guard), scopes.get(guard)
            revoked = {ip for ip, old in owned.items() if hosts.get(ip) not in (old, CONFLICT)}
            if revoked:
                lost.update(revoked)
                for ip in revoked:
                    del owned[ip]
                journal.save()
                for ip in revoked & hosts.keys():
                    print(f'leaving drifted route {ip} untouched', file=sys.stderr)
            if previous is not None and current != previous:
                raise ValueError(f'route changed during journal update for {guard}')
            if not revoked or guard is None:
                return hosts, scopes
            # A save invalidates the guard. Each retry strictly shrinks owned.
            previous = current

    def guarded_host(ip):
        hosts, scopes = snapshot(ip)
        return CONFLICT if ip in scopes else hosts.get(ip)

    def reserve(ip, pair):
        # A durable notice is required even for a previously unmanaged route.
        # The notice records uncertainty; it is never permission to delete.
        if ip not in journal.pending and len(journal.pending) >= 1024:
            raise ValueError('manual inspection required: too many unresolved routes')
        parent = owned.pop(ip, None)
        journal.pending[ip] = pair
        try:
            journal.save()
        except BaseException:
            # Rollback of another route may save again. Recover only this IP
            # under the lock: replace may have succeeded before fsync failed,
            # or a preceding ownership save may never have been published.
            published = Journal(journal.path, journal.directory, journal.boot)
            published.load(readonly=True)
            if ip in published.pending:
                journal.pending[ip] = published.pending[ip]
            else:
                del journal.pending[ip]
                if parent is not None and published.owned.get(ip) == parent:
                    owned[ip] = parent
            raise

    def add(ip, pair, inverses):
        if len(owned) >= 1024:
            # Completed adoptions survive rollback and may have filled the last slot.
            raise ValueError('no journal capacity to restore route')
        # Rollback may replace another gateway's notice only on a vacant destination.
        if ip in owned or (journal.pending.get(ip, pair) != pair and guarded_host(ip) is not None):
            return False
        reserved = journal.pending.get(ip) != pair
        if reserved:
            reserve(ip, pair)
        keep_notice = False
        try:
            if guarded_host(ip) is not None:
                print(f'skipping changed route {ip}', file=sys.stderr)
                return False
            keep_notice = True  # A lost reply does not rule out a successful add.
            route_command('add', ip, pair)
        except RouteExistsError:
            keep_notice = False
            raise
        finally:
            if reserved and not keep_notice:
                del journal.pending[ip]
                journal.save()
        hosts, scopes = snapshot(ip)
        if hosts.get(ip) != pair or scopes.get(ip, pair) != pair:
            raise ValueError(f'route add postcondition failed for {ip}')
        # Only a verified parent authorizes an inverse, even within this run.
        inverses.append(('delete', ip, pair))
        del journal.pending[ip]
        owned[ip] = pair
        journal.save()
        return True

    def delete(ip, pair, inverses, *, rollback=False, adopting=False, twin=False):
        if adopting:
            if ip in owned or ip in journal.pending or len(owned) >= 1024:
                raise ValueError('cannot reserve adoption')
        elif owned.get(ip) != pair:
            raise ValueError('unverified parent')
        reserve(ip, pair)
        if rollback:
            hosts, scopes = snapshot(ip)
            # A later matching tuple cannot undo an observed loss.
            if hosts.get(ip) != pair or scopes.get(ip, pair) != pair:
                raise ValueError('conflicting route')
            twin = ip in scopes
        if twin:
            try:
                if drop_scoped(ip, pair, snapshot) != pair:
                    raise ValueError(f'parent changed during scoped delete for {ip}')
            except ScopedDeleteRefused:
                # Retry only a positively refused copy removal on an already
                # owned parent, with both entries still continuously present.
                if not rollback and not adopting:
                    hosts, scopes = snapshot(ip)
                    if hosts.get(ip) == scopes.get(ip) == pair:
                        del journal.pending[ip]
                        owned[ip] = pair
                        journal.save()
                raise
        current = guarded_host(ip)
        if adopting:
            try:
                check_stop()
            except InterruptedError:
                # No mutation yet: discard only this new notice, never claim the route.
                del journal.pending[ip]
                journal.save()
                raise
        if current != pair:
            print(f'skipping changed route {ip}', file=sys.stderr)
            return False
        route_command('delete', ip, pair)
        inverses.append(('add', ip, pair))
        hosts, scopes = snapshot(ip)
        if hosts.get(ip) is not None or ip in scopes:
            inverses.pop()
            raise ValueError(f'route delete postcondition failed for {ip}')
        if rollback or desired.get(ip) != pair:
            del journal.pending[ip]
            journal.save()
        return True

    try:
        check_stop()
        live, scoped = snapshot()
        resolved = {ip for ip, old in journal.pending.items()
                    if live.get(ip) not in (old, CONFLICT) and scoped.get(ip) not in (old, CONFLICT)}
        for ip in resolved:
            del journal.pending[ip]
        if resolved:
            journal.save()
        # A PF update covers the whole relay set. Keep its previous routes
        # and rules together if a required destination remains uncertain.
        if finish is not None and journal.pending.keys() & desired.keys():
            raise ValueError('relay routes still pending; manual inspection required')
        if journal.pending and not desired:
            raise ValueError('cleanup blocked: manual inspection required for ' + ', '.join(journal.pending))
        # Reserve room for retired conflicts and one in-flight mutation.
        retired = {ip for ip, old in owned.items() if ip not in desired and
                   (live.get(ip) is CONFLICT or (live.get(ip) == old and scoped.get(ip, old) != old))}
        if desired and len(journal.pending) + len(retired) >= 1024:
            raise ValueError('manual inspection required: too many unresolved routes')
        # Removal must be retryable. Check before deleting any other routes;
        # ordinary relay rotation still needs to retire entries at capacity.
        if not desired:
            for ip, old in owned.items():
                if live.get(ip) is CONFLICT:
                    raise ValueError(f'cleanup blocked: ambiguous route for {ip}; inspect it manually')
                if live.get(ip) == old and ip in scoped and scoped[ip] != old:
                    raise ValueError(f'cleanup blocked by scoped conflict for {ip}')
        for ip, old in list(owned.items()):
            check_stop()
            if ip not in owned:  # revoked while processing an earlier route
                continue
            if live.get(ip) is CONFLICT:
                # A dynamic duplicate or another ineligible row for our destination
                # is not evidence of drift. Only retain authority while still desired.
                if ip not in desired:
                    reserve(ip, old)
                    print(f'manual inspection required: {ip}', file=sys.stderr)
                else:
                    print(f'deferring ambiguous route {ip}', file=sys.stderr)
                continue
            if ip in scoped and scoped[ip] != old:
                print(f'skipping scoped conflict {ip}', file=sys.stderr)
                if ip not in desired:
                    reserve(ip, old)
                    print(f'manual inspection required: {ip}', file=sys.stderr)
            elif desired.get(ip) != old or source_is_stale(ip, old, addresses) is True:
                repair = desired.get(ip) == old
                if repair:
                    check_stop()
                # Repair one relay before disturbing the next. If re-add fails,
                # the inverse of the delete is still available for rollback.
                checkpoint = len(undo)
                if not delete(ip, old, undo, twin=ip in scoped):
                    raise ValueError(f'cleanup interrupted: route changed; inspect {ip} manually')
                scoped.pop(ip, None)
                if repair:
                    if not add(ip, old, undo):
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
            check_stop()
            if ip in owned or ip in journal.pending:
                continue
            # A matching tuple cannot prove ownership. Never persist one-time consent.
            if ((adopt_stale or confirm is not None) and ip not in lost and ip not in scoped
                    and live.get(ip) == pair
                    and source_is_stale(ip, pair, addresses) is True):
                if confirm is not None:
                    if not confirm(ip, pair):
                        continue
                    addresses.clear()
                    if source_is_stale(ip, pair, addresses) is not True:
                        continue
                check_stop()
                checkpoint = len(undo)
                if not delete(ip, pair, undo, adopting=True) or not add(ip, pair, undo):
                    raise ValueError(f'conflict during adoption for {ip}')
                del undo[checkpoint:]
                addresses.pop(pair, None)
                if source_is_stale(ip, pair, addresses) is not False:
                    raise ValueError(f'cannot confirm adopted source for {ip}')
            elif ip in live or ip in scoped:
                print(f'skipping preexisting route {ip}', file=sys.stderr)
            else:
                add(ip, pair, undo)
        check_stop()  # last safe cancellation point, before committing PF rules
        if finish:
            finish()
    except BaseException as exc:
        errors = []
        for op, ip, pair in reversed(undo):
            try:
                restored = add(ip, pair, []) if op == 'add' else delete(ip, pair, [], rollback=True)
                if not restored:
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
    modes.add_argument('--wait-idle', action='store_true', help='manager: wait for the journal lock')
    modes.add_argument('--cleanup-owned', action='store_true', help='remove verified owned routes only')
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument('--migrate', action='store_true', help='confirm each stale unmanaged route once')
    policy.add_argument('--adopt-stale', action='store_true', help='expert: take over stale unmanaged relay routes')
    parser.add_argument('--pf', metavar='utunN', help='also plan rules for a dedicated PF anchor')
    retry_counts = tuple('012345')
    parser.add_argument('--retry', action='append', choices=retry_counts, metavar='N',
                        help='with --apply: retry route planning (boot race, network not ready) N times, 20 s apart; 0..5')
    args = parser.parse_args()
    if not re.fullmatch(r'auto|en[0-9]+', args.interface) or (args.pf and not re.fullmatch(r'utun[0-9]+', args.pf)):
        parser.error('expected auto/enN and optionally --pf utunN')
    if args.retry and len(args.retry) != 1:
        parser.error('--retry must be specified at most once')
    if args.retry and not args.apply:
        parser.error('--retry requires --apply')
    args.retry = int(args.retry[0]) if args.retry else 0
    if (args.apply or args.cleanup_owned or args.wait_idle) and (os.geteuid() or sys.platform != 'darwin'):
        parser.error('route changes require macOS and root')
    if args.migrate and (not args.apply or not sys.stdin.isatty()):
        parser.error('--migrate requires an interactive foreground --apply')
    if args.adopt_stale and not args.apply:
        parser.error('--adopt-stale requires --apply')
    if args.wait_idle:
        if args.pf or args.interface != 'auto':
            parser.error('--wait-idle does not take PF or interface options')
        with route_lock(STATE, wait=120):
            return
    if args.cleanup_owned:
        if args.adopt_stale or args.pf or args.interface != 'auto':
            parser.error('--cleanup-owned does not take PF or interface options')
        with route_journal(wait=60) as journal:
            reconcile(journal, {})
        return

    def require_no_legacy():
        legacy = 'local.tailscale-awg-bypass'
        if os.path.lexists(f'/Library/LaunchDaemons/{legacy}.plist'):
            parser.error('legacy daemon present; refusing changes')
        rc = subprocess.run(['/bin/launchctl', 'print', f'system/{legacy}'], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=10).returncode
        if rc == 0:
            parser.error('legacy daemon present; refusing changes')
        if rc != 113:
            parser.error(f'cannot determine legacy daemon status (launchctl print: {rc}); refusing changes')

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
            pending = counts.pop('pending')
            print(' '.join(f'{key}={value}' for key, value in counts.items()))
            print(f'pending={pending}')
            if args.check_routes and (not ips or counts['healthy'] != len(ips)):
                raise ValueError('not all relay routes are healthy; inspect counts above')
        if rules:
            print(rules, end='')
        return
    require_no_legacy()
    helper = f'/Library/PrivilegedHelperTools/{ANCHOR}.py'
    installed = os.path.abspath(__file__) == helper
    # Only the manager verifies that the dedicated PF anchor was empty.
    if args.pf and not installed:
        parser.error('PF apply requires manage.sh install')
    with route_journal(applying=True) as journal:
        # A delayed writer can outlive removal or rollback and miss the stopping marker.
        require_no_legacy()
        if installed:
            with open(f'/Library/LaunchDaemons/{ANCHOR}.plist', 'rb') as f:
                job = plistlib.load(f)
            expected = ['/usr/bin/python3', '-I', helper, '--apply', args.interface]
            if args.pf:
                expected.extend(['--pf', args.pf])
            if args.adopt_stale:  # --migrate is foreground-only, never in the plist.
                expected.append('--adopt-stale')
            plist_args = job.get('ProgramArguments') if isinstance(job, dict) else None
            # The foreground apply omits the daemon's optional timing suffix.
            # Never strip arbitrary arguments from an unverified job.
            if (isinstance(plist_args, list) and len(plist_args) >= 2 and plist_args[-2] == '--retry'
                    and plist_args[-1] in retry_counts):
                plist_args = plist_args[:-2]
            if plist_args != expected:
                parser.error('installed job does not match this apply configuration')
        loaded = []  # rules this run actually put into the anchor

        # Retry only read-only discovery (DHCP, login, CLI readiness). Never
        # retry a transaction: an unconfirmed mutation may leave a notice
        # that a subsequent reconciliation would silently skip.
        attempts = 1 + (0 if args.migrate else args.retry)
        stop = contextlib.nullcontext(lambda: None) if args.migrate else defer_termination()
        with stop as check_signal:
            def check_stop():
                check_signal()
                if stopping(journal.path.parent):
                    raise InterruptedError('service stopping; refusing route changes')

            for attempt in range(1, attempts + 1):
                check_stop()
                try:
                    dev, gw, ips, rules = plan(args)
                    break
                except InterruptedError:
                    raise
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    if attempt == attempts:
                        raise
                    print(f'planning failed ({exc}); retry {attempt} of {attempts - 1} in {RETRY_DELAY} s', file=sys.stderr)
                    # Keep the writer lock, but do not make removal wait through backoff.
                    for _ in range(RETRY_DELAY):
                        check_stop()
                        time.sleep(1)
            check_stop()
            if rules:
                pf_ready()
                pf_load(rules, check=True)
            desired = dict.fromkeys(ips, (gw, dev))

            def require_resolved():
                if any(ip in desired for ip in journal.pending):
                    raise ValueError('relay routes still pending; manual inspection required')

            def finish():
                # Abort inside the undo boundary if a new notice appeared.
                require_resolved()
                pf_load(rules)
                loaded.append(True)

            try:
                reconcile(journal, desired, finish if rules else None,
                          adopt_stale=args.adopt_stale,
                          confirm=confirm_migration if args.migrate else None, check_stop=check_stop)
            except (ValueError, OSError, subprocess.SubprocessError):
                if loaded:
                    pf_load('')  # Withdraw only our anchor; never flush global states.
                raise
            # Report uncertainty without rolling back other healthy relays.
            if not rules:
                require_resolved()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
