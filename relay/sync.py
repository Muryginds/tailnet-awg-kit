"""macOS: plan by default; optional, additive IPv4 relay routes. No PF edits."""
import ipaddress, json, os, re, subprocess, sys
from pathlib import Path

def addresses(data):
    ips = {ipaddress.IPv4Address(n['IPv4']) for region in data['Regions'].values()
           for n in region['Nodes'] if n.get('IPv4')}
    if not ips or not all(i.is_global and not i.is_multicast for i in ips):
        raise ValueError('empty or non-public relay list; no changes made')
    return sorted(map(str, ips))

def output(*args):
    return subprocess.check_output(args, text=True, timeout=30)

def main():
    args = sys.argv[1:]; apply = args[:1] == ['--apply']; args = args[1:] if apply else args
    if len(args)!=1 or not re.fullmatch(r'en[0-9]+', args[0]):
        sys.exit('usage: sync.py [--apply] enN')
    dev = args[0]; lines = output('/usr/sbin/netstat','-rn','-f','inet').splitlines()
    gates = {r[1] for l in lines if len(r:=l.split())>=4 and r[0]=='default' and r[3]==dev}
    if len(gates)!=1: sys.exit('no unique IPv4 gateway on selected interface; no changes')
    gw = str(ipaddress.IPv4Address(gates.pop()))
    ts='/Applications/Tailscale.app/Contents/MacOS/Tailscale'; os.environ['TAILSCALE_BE_CLI']='1'
    cli=[ts]
    if os.geteuid()==0:
        uid=os.stat('/dev/console').st_uid
        if uid < 501: sys.exit('no logged-in user; skip')
        cli=['/usr/bin/sudo','-n','-u',f'#{uid}','--','/usr/bin/env','TAILSCALE_BE_CLI=1',ts]
    ips=addresses(json.loads(output(*cli,'debug','derp-map')))
    if not apply: print(f'{dev}: {len(ips)} IPv4 relay addresses via {gw}; no changes'); return
    if os.geteuid()!=0: sys.exit('apply requires root')
    failed=0
    for ip in ips:
        fields=dict(l.strip().split(': ',1) for l in output('/sbin/route','-n','get',ip).splitlines() if ': ' in l)
        if fields.get('interface')==dev and fields.get('gateway')==gw: continue
        # Never replace or delete an existing route, including routes owned by another VPN.
        if subprocess.run(['/sbin/route','-n','add','-host',ip,gw],timeout=10).returncode: failed+=1
    if failed: sys.exit(f'{failed} additions refused; existing routes untouched')

if __name__=='__main__': main()
