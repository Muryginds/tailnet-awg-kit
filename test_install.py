"""install.sh: dry-run changes nothing; a real run writes local.conf, pins hosts, never needs sudo when the daemon exists."""
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

INSTALL = Path(__file__).with_name('install.sh')
HOST, PORT, IP = 'server.tail1234.ts.net', '9443', '100.100.1.2'
STATUS = {"BackendState": "Running", "Self": {"Online": True, "TailscaleIPs": ["100.64.0.1/32"]}, "Health": []}
PLAN = 'healthy=1 stale-owned=0 stale-unmanaged=0 stale-unverified=0 conflicts=0 unknown=0 absent=0 other-path=0'


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / 'bin').mkdir()
        self.hosts = d / 'hosts'
        self.hosts.write_text('127.0.0.1 localhost\n')
        self.conf_dir = d / 'conf'
        self.conf_dir.mkdir()
        (d / 'fake-sync').write_text('#!/bin/sh\nprintf "en0: 1 IPv4 relay addresses via 192.168.1.1; no changes\\n%s\\n" "$PLAN"\n')
        (d / 'fake-sync').chmod(0o755)
        b = d / 'bin'
        (b / 'tailscale').write_text('#!/bin/sh\ncase "$1" in status) printf "%s" "$STATUS_JSON";; debug) printf "{}";; *) :;; esac\n')
        (b / 'launchctl').write_text('#!/bin/sh\nexit "${LAUNCHCTL_RC:-113}"\n')
        (b / 'route').write_text('#!/bin/sh\nip=$3; v="ROUTE_$(printf %s "$ip" | tr . _)"; printf "   route to: %s\\n  interface: %s\\n" "$ip" "$(printenv "$v" || echo en0)"\n')
        (b / 'netstat').write_text('#!/bin/sh\nprintf "Routing tables\\n\\nInternet:\\n"\n')
        (b / 'dig').write_text('#!/bin/sh\nprintf "203.0.113.53\\n"\n')
        (b / 'curl').write_text('#!/bin/sh\nprintf "302"\n')
        for f in b.iterdir():
            f.chmod(0o755)
        self.env = {**os.environ, 'PATH': f"{b}:{os.environ['PATH']}", 'KIT_CONF_DIR': str(self.conf_dir),
                    'KIT_HOSTS_FILE': str(self.hosts), 'KIT_SYNC': str(d / 'fake-sync'), 'KIT_AWG': 'off',
                    'ROUTE_100_100_1_2': 'utun6', 'STATUS_JSON': json.dumps(STATUS), 'PLAN': PLAN}
        self.server = f'{HOST}:{PORT}:{IP}'

    def install(self, *args, **env):
        return subprocess.run(['sh', str(INSTALL), '--yes', *args], capture_output=True, text=True, env={**self.env, **env})

    def test_dry_run_changes_nothing(self):
        r = self.install('--dry-run', '--server', self.server)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for needle in ('local.conf', f'HOST={HOST}', '/etc/hosts', IP, '192.200.0.0/24', 'manage.sh', 'kit.sh verify'):
            self.assertIn(needle, r.stdout)
        self.assertFalse((self.conf_dir / 'local.conf').exists())
        self.assertEqual(self.hosts.read_text(), '127.0.0.1 localhost\n')

    def test_run_writes_conf_and_pins_hosts_without_sudo(self):
        r = self.install('--server', self.server, LAUNCHCTL_RC='0')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        conf = self.conf_dir / 'local.conf'
        self.assertEqual(conf.read_text(), f'HOST={HOST}\nPORT={PORT}\nPEER_IP={IP}\n')
        self.assertEqual(stat.S_IMODE(conf.stat().st_mode), 0o600)
        self.assertIn(f'{IP} {HOST}', self.hosts.read_text())
        self.assertIn('tailnet-awg-kit', self.hosts.read_text())
        self.assertIn('manage.sh remove', r.stdout)  # daemon present -> upgrade order, no sudo

    def test_hosts_pin_is_idempotent(self):
        self.hosts.write_text(f'127.0.0.1 localhost\n# tailnet-awg-kit: имя сервера для работы под AmneziaVPN\n{IP} {HOST}\n')
        before = self.hosts.read_text()
        r = self.install('--server', self.server, LAUNCHCTL_RC='0')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('уже закреплено', r.stdout)
        self.assertEqual(self.hosts.read_text(), before)

    def test_rejects_bad_server_values(self):
        for bad in ('not-a-server', f'{HOST}:{PORT}:10.0.0.1', f'{HOST}:abc:{IP}', f'{HOST}:{PORT}:100.200.1.2'):
            with self.subTest(bad=bad):
                r = self.install('--dry-run', '--server', bad)
                self.assertEqual(r.returncode, 2)
                self.assertIn('--server', r.stderr)
                self.assertFalse((self.conf_dir / 'local.conf').exists())

    def test_refuses_to_run_as_root(self):
        r = subprocess.run(['sh', str(INSTALL), '--dry-run', '--yes', '--server', self.server],
                           capture_output=True, text=True, env={**self.env, 'INSTALL_FORCE_ROOT': '0', 'KIT_FORCE_ROOT_CHECK': '1'})
        self.assertEqual(r.returncode, 1)
        self.assertIn('без sudo', r.stderr)


if __name__ == '__main__':
    unittest.main()
