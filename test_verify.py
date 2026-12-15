"""kit.sh verify against fake tailscale/launchctl/route/netstat/dig/curl/sync in PATH."""
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).with_name('kit.sh')

DERP_MAP = {"Regions": {"1": {"RegionCode": "tst", "Nodes": [{"Name": "t", "IPv4": "203.0.113.10"}]}}}
STATUS = {"BackendState": "Running", "Self": {"Online": True, "TailscaleIPs": ["100.64.0.1/32"]}, "Health": []}
PLAN_OK = 'healthy=1 stale-owned=0 stale-unmanaged=0 stale-unverified=0 conflicts=0 unknown=0 absent=0 other-path=0'
HOST, PORT, IP = 'server.tail1234.ts.net', '9443', '100.100.1.2'


class Verify(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / 'bin').mkdir()
        self.hosts = d / 'hosts'
        self.hosts.write_text(f'127.0.0.1 localhost\n{IP} {HOST} # tailnet-awg-kit\n')
        self.env = {**os.environ, 'PATH': f"{d / 'bin'}:{os.environ['PATH']}", 'KIT_CONFIG': str(d / 'local.conf'),
                    'KIT_AWG': 'off', 'KIT_SYNC': str(d / 'fake-sync'), 'KIT_HOSTS_FILE': str(self.hosts),
                    'STATUS_JSON': json.dumps(STATUS), 'DERP_JSON': json.dumps(DERP_MAP), 'PLAN': PLAN_OK,
                    'HTTP_TEST': '302', 'LAUNCHCTL_EXIT': '0', 'NETCHECK_UDP': 'true'}
        (d / 'local.conf').write_text(f'HOST={HOST}\nPORT={PORT}\nPEER_IP={IP}\n')
        (d / 'fake-sync').write_text('#!/bin/sh\ncase " $* " in *" --apply "*) exit 2;; esac\n'
                                     'printf "en0: 1 IPv4 relay addresses via 192.168.1.1; no changes\\n%s\\n" "$PLAN"\n')
        bin_ = d / 'bin'
        (bin_ / 'tailscale').write_text(
            '#!/bin/sh\ncase "$1" in status) printf "%s" "$STATUS_JSON";; debug) printf "%s" "$DERP_JSON";;'
            ' netcheck) printf "Report:\\n\\t* UDP: %s\\n" "$NETCHECK_UDP";; *) echo pong;; esac\n')
        (bin_ / 'launchctl').write_text('#!/bin/sh\nprintf "runs = 3\\n\\tlast exit code = %s\\n" "${LAUNCHCTL_EXIT:-0}"\nexit "${LAUNCHCTL_RC:-0}"\n')
        (bin_ / 'route').write_text(
            '#!/bin/sh\nip=$3; v="ROUTE_$(printf %s "$ip" | tr . _)"; printf "   route to: %s\\n  interface: %s\\n" "$ip" "$(printenv "$v" || echo en0)"\n')
        (bin_ / 'netstat').write_text('#!/bin/sh\nprintf "Routing tables\\n\\nInternet:\\n"\n')
        (bin_ / 'dig').write_text('#!/bin/sh\nprintf "203.0.113.53\\n"\n')
        (bin_ / 'curl').write_text('#!/bin/sh\nprintf "%s" "$HTTP_TEST"\n')
        for f in bin_.iterdir():
            f.chmod(0o755)
        (d / 'fake-sync').chmod(0o755)

    def verify(self, **env):
        return subprocess.run(['sh', str(KIT), 'verify'], capture_output=True, text=True, env={**self.env, **env})

    def test_all_pass_exits_zero(self):
        r = self.verify(ROUTE_100_100_1_2='utun6')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('verify: OK', r.stdout)
        self.assertEqual(r.stdout.count('[PASS]'), 8, r.stdout)
        self.assertIn('[SKIP] AWG', r.stdout)

    def test_stale_route_fails_with_hint(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', PLAN=PLAN_OK.replace('healthy=1', 'healthy=0').replace('stale-owned=0', 'stale-owned=1'))
        self.assertEqual(r.returncode, 1)
        self.assertIn('[FAIL]', r.stdout)
        self.assertIn('sync.py --apply', r.stdout)

    def test_daemon_not_loaded_fails(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', LAUNCHCTL_RC='113')
        self.assertEqual(r.returncode, 1)
        self.assertIn('manage.sh install auto', r.stdout)

    def test_daemon_error_fails(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', LAUNCHCTL_EXIT='1')
        self.assertEqual(r.returncode, 1)
        self.assertIn('запуск с ошибкой', r.stdout)

    def test_https_by_name_fails_with_hosts_hint(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', HTTP_TEST='000')
        self.assertEqual(r.returncode, 1)
        self.assertIn('/etc/hosts', r.stdout)

    def test_missing_hosts_pin_is_warning_not_failure(self):
        self.hosts.write_text('127.0.0.1 localhost\n')
        r = self.verify(ROUTE_100_100_1_2='utun6')
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('[WARN]', r.stdout)

    def test_server_route_outside_tailscale_fails(self):
        r = self.verify(ROUTE_100_100_1_2='en0')
        self.assertEqual(r.returncode, 1)
        self.assertIn('Tailscale', r.stdout)

    def test_tailscale_offline_fails(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', STATUS_JSON='{"BackendState": "Stopped", "Self": {"Online": false}}')
        self.assertEqual(r.returncode, 1)
        self.assertIn('Tailscale', r.stdout)

    def test_awg_on_requires_control_plane_bypass(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', KIT_AWG='on', ROUTE_192_200_0_105='utun7')
        self.assertEqual(r.returncode, 1)
        self.assertIn('192.200.0.0/24', r.stdout)
        self.assertNotIn('[SKIP] AWG', r.stdout)
        r = self.verify(ROUTE_100_100_1_2='utun6', KIT_AWG='on', ROUTE_192_200_0_105='en0')
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('[PASS] AWG', r.stdout)

    def test_awg_autodetect_from_netstat(self):
        (Path(self.env['KIT_SYNC']).parent / 'bin' / 'netstat').write_text('#!/bin/sh\nprintf "0/1 link utun7\n" >/dev/null; printf "0/1  link#30  UScg  utun7\n"\n')
        r = self.verify(ROUTE_100_100_1_2='utun6', KIT_AWG='', ROUTE_192_200_0_105='utun7')
        self.assertEqual(r.returncode, 1)
        self.assertIn('[FAIL]', r.stdout)

    def test_missing_local_conf_points_to_installer(self):
        r = subprocess.run(['sh', str(KIT), 'verify'], capture_output=True, text=True, env={**self.env, 'KIT_CONFIG': '/nonexistent'})
        self.assertEqual(r.returncode, 2)
        self.assertIn('install.sh', r.stderr)


if __name__ == '__main__':
    unittest.main()
