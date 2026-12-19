# -*- coding: utf-8 -*-
"""awg-autostart: the job that re-loads the AmneziaVPN service after a reboot and its installer — sandbox only.

The scripts are copied into a temporary tree with the absolute system paths rewritten, the same
technique test_migration.py uses for relay/manage.sh: nothing touches /Library or launchd.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
AWG = HERE / 'awg-autostart.sh'
JOB = HERE / 'relay' / 'awg-autostart-job.sh'
LABEL = 'local.tailnet-kit.awg-autostart'


class Autostart(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        self.d = d
        b = d / 'bin'
        b.mkdir()
        for sub in ('tools', 'relay', 'Library/PrivilegedHelperTools', 'Library/LaunchDaemons'):
            (d / sub).mkdir(parents=True)
        for src, dst in ((AWG, d / 'awg-autostart.sh'), (JOB, d / 'relay/awg-autostart-job.sh'),
                         (HERE / 'tools/msg.sh', d / 'tools/msg.sh')):
            text = src.read_text()
            for p in ('/Library/', '/var/run/'):
                text = text.replace(p, str(d) + p)
            text = text.replace('/usr/bin/install', str(b / 'install'))
            dst.write_text(text)
            dst.chmod(0o755)
        (b / 'install').write_text('#!/bin/sh\nmode=644\nwhile [ $# -gt 2 ]; do case $1 in -m) mode=$2; shift 2;; -o|-g) shift 2;; *) shift;; esac; done\n'
                                   'cp "$1" "$2" && chmod "$mode" "$2"\n')
        (b / 'launchctl').write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALLS"\n'
                                     'case "$1" in print) case "$2" in system/AmneziaVPN-service) exit "${AMNEZIA_RC:-113}";; esac; exit "${JOB_RC:-0}";; esac\n'
                                     'exit 0\n')
        (b / 'id').write_text('#!/bin/sh\n[ "$1" = -u ] && { printf "%s\\n" "${ID_UID:-0}"; exit 0; }; exit 1\n')
        (b / 'uname').write_text('#!/bin/sh\nprintf Darwin\n')
        for f in b.iterdir():
            f.chmod(0o755)
        self.helper = d / 'Library/PrivilegedHelperTools' / f'{LABEL}.sh'
        self.plist = d / 'Library/LaunchDaemons' / f'{LABEL}.plist'
        self.awg_plist = d / 'Library/LaunchDaemons/AmneziaVPN.plist'
        self.awg_plist.write_text('fixture of the app, must stay untouched\n')
        self.calls = d / 'calls'
        self.env = {**os.environ, 'PATH': f"{b}:/usr/bin:/bin", 'KIT_LANG': 'ru', 'KIT_TEST': '1', 'CALLS': str(self.calls)}

    def run_sh(self, script, *args, **env):
        return subprocess.run(['sh', str(script), *args], capture_output=True, text=True,
                              env={**self.env, **env}, timeout=20)

    def calls_text(self):
        return self.calls.read_text() if self.calls.exists() else ''

    # --- the launchd job ---

    def test_job_bootstraps_only_when_needed(self):
        r = self.run_sh(self.d / 'relay/awg-autostart-job.sh', AMNEZIA_RC='113')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'bootstrap system {self.awg_plist}', self.calls_text())
        self.calls.unlink()
        self.run_sh(self.d / 'relay/awg-autostart-job.sh', AMNEZIA_RC='0')
        self.assertEqual(self.calls_text(), 'print system/AmneziaVPN-service\n')
        self.awg_plist.unlink()
        self.calls.unlink()
        self.run_sh(self.d / 'relay/awg-autostart-job.sh', AMNEZIA_RC='113')
        self.assertEqual(self.calls_text(), '')

    # --- installer ---

    def test_install_requires_root_and_the_job(self):
        r = self.run_sh(self.d / 'awg-autostart.sh', 'install', ID_UID='501')
        self.assertEqual(r.returncode, 1)
        self.assertIn('sudo', r.stderr)
        (self.d / 'relay/awg-autostart-job.sh').unlink()
        r = self.run_sh(self.d / 'awg-autostart.sh', 'install')
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.plist.exists())

    def test_install_writes_helper_and_plist_and_bootstraps(self):
        r = self.run_sh(self.d / 'awg-autostart.sh', 'install')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(oct(self.helper.stat().st_mode & 0o777), '0o755')
        self.assertIn('bootstrap system', self.helper.read_text())
        text = self.plist.read_text()
        for needle in (f'<string>{LABEL}</string>', '<key>RunAtLoad</key>', '<key>StartInterval</key>', '<integer>60</integer>', str(self.helper)):
            self.assertIn(needle, text)
        self.assertNotIn('KeepAlive', text)
        calls = self.calls_text()
        self.assertLess(calls.index(f'bootout system/{LABEL}'), calls.index(f'bootstrap system {self.plist}'))
        self.assertEqual(self.awg_plist.read_text(), 'fixture of the app, must stay untouched\n')
        self.assertIn('установл', r.stdout)

    def test_remove_is_idempotent_and_leaves_the_app_alone(self):
        self.run_sh(self.d / 'awg-autostart.sh', 'install')
        r = self.run_sh(self.d / 'awg-autostart.sh', 'remove')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.helper.exists())
        self.assertFalse(self.plist.exists())
        self.assertIn(f'bootout system/{LABEL}', self.calls_text())
        self.assertEqual(self.awg_plist.read_text(), 'fixture of the app, must stay untouched\n')
        r = self.run_sh(self.d / 'awg-autostart.sh', 'remove')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_status_usage_and_language(self):
        r = self.run_sh(self.d / 'awg-autostart.sh', 'status', JOB_RC='113')
        self.assertIn('не загружен', r.stdout)
        self.run_sh(self.d / 'awg-autostart.sh', 'install')
        r = self.run_sh(self.d / 'awg-autostart.sh', 'status')
        self.assertIn('загружен', r.stdout)
        r = self.run_sh(self.d / 'awg-autostart.sh', '--bogus')
        self.assertEqual(r.returncode, 2)
        self.assertIn('Использование', r.stderr)
        r = self.run_sh(self.d / 'awg-autostart.sh', 'status', KIT_LANG='en', LANG='en_US.UTF-8')
        self.assertIn('Autostart job', r.stdout)
        self.assertNotRegex(r.stdout, '[\u0400-\u04ff]')
        r = self.run_sh(self.d / 'awg-autostart.sh', 'install', KIT_LANG='en', LANG='en_US.UTF-8', ID_UID='501')
        self.assertEqual(r.returncode, 1)
        self.assertIn('sudo', r.stderr)
        self.assertNotRegex(r.stderr, '[\u0400-\u04ff]')


if __name__ == '__main__':
    unittest.main()
