"""macOS relay planner and narrow, opt-in updater. No global PF writes."""
import argparse
import ipaddress
import json
import os
import plistlib
import re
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('interface', nargs='?', default='auto')
    parser.add_argument('--apply', action='store_true', help='add relay host routes')
    parser.add_argument('--pf', metavar='utunN', help='also plan rules for a dedicated PF anchor')
    args = parser.parse_args()
    if not re.fullmatch(r'auto|en[0-9]+', args.interface) or (args.pf and not re.fullmatch(r'utun[0-9]+', args.pf)):
        parser.error('expected auto/enN and optionally --pf utunN')
    if args.apply and (os.geteuid() or sys.platform != 'darwin'):
        parser.error('apply requires macOS and root')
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
    try:
        dev, gw, ips, rules = plan(args)
        if not args.apply:
            print(f'{dev}: {len(ips)} IPv4 relay addresses via {gw}; no changes')
            if rules:
                print(rules, end='')
            return
        if rules:
            pf_ready()
            pf_load(rules, check=True)
        for ip in ips:
            fields = dict(l.strip().split(': ', 1) for l in output('/sbin/route', '-n', 'get', ip).splitlines() if ': ' in l)
            if fields.get('interface') != dev or fields.get('gateway') != gw:
                subprocess.run(['/sbin/route', '-n', 'add', '-host', ip, gw], check=True, timeout=10)
        if rules:
            pf_load(rules)
    except Exception:
        if args.apply and args.pf:
            pf_load('')  # Withdraw only our anchor; never flush global states.
        raise


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
