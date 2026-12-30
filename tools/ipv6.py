"""Read-only observations for kit.sh. Return closed categories, never raw values."""
from ipaddress import IPv6Address
import json
import re
import subprocess
import sys


def invalid_number(_):
    raise ValueError('invalid number')


def unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError('duplicate key')
    return obj


def families(data):
    # UDP is independent: netcheck may report a family via its HTTPS fallback.
    values = [data[k] for k in ('IPv4', 'IPv6', 'UDP')]
    if not all(type(v) is bool for v in values):
        raise ValueError('invalid report')
    v4, v6, udp = values
    return ('dual' if v4 else 'only') if v6 else ('v4only' if v4 else 'neither'), udp


def relay_pairs(data):
    regions = data['Regions']
    if not isinstance(regions, dict) or not regions:
        raise ValueError('invalid map')
    endpoints = set()
    for region in regions.values():
        nodes = region['Nodes']
        if not isinstance(nodes, list):
            raise ValueError('invalid region')
        for node in nodes:
            if not isinstance(node, dict) or type(node.get('STUNOnly', False)) is not bool:
                raise ValueError('invalid node')
            raw = node.get('IPv6', '')
            if node.get('STUNOnly') or raw in ('', 'none'):
                continue
            port = node.get('DERPPort', 0)
            if type(port) is not int or not 0 <= port <= 65535:
                raise ValueError('invalid port')
            if not isinstance(raw, str) or '%' in raw:
                raise ValueError('invalid address')
            ip = IPv6Address(raw)
            if ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_link_local or ip.ipv4_mapped:
                raise ValueError('not an IPv6 relay')
            endpoints.add((ip, port or 443))
            if len(endpoints) > 1024:
                raise ValueError('oversized map')
    return endpoints


def observe(*args):
    try:
        return subprocess.check_output(args, timeout=3, stdin=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, text=True)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return ''


def path(ip):
    text = observe('route', '-n', 'get', '-inet6', str(ip))
    fields = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition(':')
        if sep and key in ('route to', 'interface', 'flags'):
            if key in fields:
                return 'unknown'
            fields[key] = value.strip()
    try:
        if IPv6Address(fields.get('route to', '')) != IPv6Address(ip):
            return 'unknown'
    except ValueError:
        return 'unknown'
    flags = fields.get('flags', '')
    if not re.fullmatch(r'<[A-Z0-9_]+(?:,[A-Z0-9_]+)*>', flags):
        return 'unknown'
    bits = set(flags[1:-1].split(','))
    if 'UP' not in bits or bits.intersection({'REJECT', 'BLACKHOLE', 'CONDEMNED', 'DEAD'}):
        return 'unknown'
    dev = fields.get('interface', '')
    if re.fullmatch(r'en[0-9]+', dev):
        return 'en'
    return 'tunnel' if re.fullmatch(r'utun[0-9]+', dev) else 'unknown'


def endpoint(value):
    addr, _, port = value.rpartition('.')
    if not re.fullmatch(r'[0-9]{1,5}', port) or not 1 <= int(port) <= 65535:
        raise ValueError('invalid port')
    ip = IPv6Address(addr)
    if ip.is_unspecified or ip.is_multicast or ip.ipv4_mapped:
        raise ValueError('not a connected IPv6 endpoint')
    return ip, int(port)


def sockets(pairs):
    # Darwin -l avoids truncating remote addresses. This is system-wide,
    # not proof of process identity or of a particular peer using DERP.
    rows = observe('netstat', '-anl', '-f', 'inet6').splitlines()
    known = False
    for row in rows:
        fields = row.split()
        if fields[:1] != ['tcp6']:
            continue
        if len(fields) < 6 or not all(n.isdecimal() for n in fields[1:3]):
            continue
        if fields[5] != 'ESTABLISHED':
            continue
        try:
            endpoint(fields[3])
            target = endpoint(fields[4])
        except ValueError:
            continue
        known = True
        if target in pairs:
            return 'match', target[0]
    return ('unseen' if known else 'unknown'), None


def paths():
    control = path('2606:b740:49::1')
    logging = path('2606:b740:1::1')
    try:
        pairs = relay_pairs(json.load(sys.stdin, object_pairs_hook=unique, parse_constant=invalid_number))
    except (ValueError, KeyError, TypeError, RecursionError, OSError):
        return control, logging, 'invalid', 'none'
    if not pairs:
        return control, logging, 'empty', 'none'
    state, ip = sockets(pairs)
    # Sample just one destination, preferring the first visible match.
    return control, logging, state, path(ip or min(pairs)[0])


if __name__ == '__main__':
    if sys.argv[1:] == ['paths']:
        print(*paths())
        sys.exit(0)
    if sys.argv[1:] != ['netcheck']:
        sys.exit(2)
    try:
        report = json.load(sys.stdin, object_pairs_hook=unique, parse_constant=invalid_number)
        family, udp_ok = families(report)
        print(family, int(udp_ok))
    except (ValueError, KeyError, TypeError, RecursionError, OSError):
        sys.exit(1)
