"""Exercise the real manager against disposable files and a stateful launchd double."""
import contextlib
import io
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from relay import autostart as a


class Autostart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = d = Path(tmp.name)
        self.calls = []
        self.loaded = self.vendor = False
        self.fail = {}
        self.policy = 'enabled'
        self.session = '11111111-1111-1111-1111-111111111111'
        self.now = 1030
        self.boot = 1000
        self.uid = os.getuid()
        for name in ('HELPER', 'SCRIPT', 'PLIST', 'LOCK', 'APP', 'BIN'):
            self.replace(a, name, d / getattr(a, name).name)
        self.replace(a, 'OWNER', self.uid)
        self.replace(a, 'APP_DIRS', [d])
        self.replace(a.sys, 'platform', 'darwin')
        self.replace(a.os, 'geteuid', lambda: self.uid)
        self.replace(a.time, 'time', lambda: self.now)
        self.replace(subprocess, 'run', self.command)
        a.BIN.write_bytes(b'fixture')
        a.BIN.chmod(0o755)
        self.app = plistlib.dumps(dict(Label='AmneziaVPN-service', GroupName='amnvpn',
                                       ProgramArguments=[str(a.BIN)], RunAtLoad=True, KeepAlive=True))
        a.APP.write_bytes(self.app)
        a.APP.chmod(0o644)
        self.files = [a.HELPER, a.SCRIPT, a.PLIST]

    def replace(self, obj, key, value):
        p = patch.object(obj, key, value)
        p.start()
        self.addCleanup(p.stop)

    def command(self, args, **kw):
        exe, op, *rest = map(str, args)
        self.calls.append((exe, op, *rest))
        self.assertIn(exe, ['/bin/launchctl', '/usr/sbin/sysctl', '/usr/bin/codesign'])
        self.assertGreater(kw['timeout'], 0)
        rc, out = 0, ''
        if exe.endswith('sysctl'):
            out = ('{ sec = %s, usec = 0 }' % self.boot if rest == ['kern.boottime'] else self.session)
        elif exe.endswith('codesign'):
            self.assertIn('X7UJ388FXK', ' '.join(rest))
            self.assertEqual(rest[-1], str(a.BIN))
        elif op == 'print-disabled':
            out = 'disabled services = {\n\t"AmneziaVPN-service" => %s\n}' % self.policy
        elif op == 'print':
            if rest == ['system/AmneziaVPN-service']:
                rc = 0 if self.vendor else 113
                out = '\tstate = running\n'
                op = 'vendor-print'
            else:
                self.assertEqual(rest, ['system/local.tailnet-kit.awg-autostart'])
                rc = 0 if self.loaded else 113
                out = ('\tpath = %s\n\tprogram = /bin/sh\n\targuments = {\n'
                       '\t\t/bin/sh\n\t\t%s\n\t}\n' % (a.PLIST, a.SCRIPT))
        elif op == 'bootstrap':
            self.assertEqual(rest[0], 'system')
            if rest[1] == str(a.APP):
                op = 'vendor-bootstrap'
                self.vendor = not self.fail.get('app-stays-absent')
            else:
                self.assertEqual(rest[1], str(a.PLIST))
                self.loaded = not self.fail.get('stays-absent')
        elif op == 'bootout':
            self.assertEqual(rest, ['system/local.tailnet-kit.awg-autostart'])
            self.loaded = bool(self.fail.get('stays-loaded'))
        else:
            raise AssertionError(args)
        rc = self.fail.get(op, rc)
        return subprocess.CompletedProcess(args, rc, self.fail.get(op + '-out', out), '')

    def cli(self, *args, ok=True, lang='en'):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
            result = a.main([lang, *args])
        self.assertEqual(result == 0, ok, (args, buf.getvalue()))
        return buf.getvalue()

    def mutations(self):
        return [c[1] for c in self.calls if c[1] in ('bootstrap', 'bootout')]

    def test_remove_when_absent_leaves_no_files(self):
        self.cli('remove')
        self.assertFalse(a.LOCK.exists())

    def test_directory_modes(self):
        self.d.chmod(0o775)
        self.cli('install', ok=False)
        self.assertFalse(self.mutations())
        self.d.chmod(0o755)
        self.cli('install')

    def test_malformed_app_plist(self):
        a.APP.write_bytes(b'<?xml version="1.0"?><plist>')
        self.cli('install', ok=False)
        self.assertFalse(self.mutations())

    def test_upgrade_requires_absence(self):
        self.replace(a.os, 'geteuid', lambda: self.uid + 1)
        self.cli('check-absent')
        self.assertFalse(a.LOCK.exists())
        self.replace(a.os, 'geteuid', lambda: self.uid)
        self.cli('install')
        self.cli('check-absent', ok=False)
        self.loaded = False
        self.cli('check-absent', ok=False)
        self.assertEqual(self.mutations(), ['bootstrap'])

    def test_roundtrip(self):
        self.assertIn('не загружен', self.cli('status', lang='ru'))
        self.cli('install')
        self.assertIn('loaded', self.cli('status'))
        self.assertEqual(plistlib.loads(a.PLIST.read_bytes()), {
            'Label': 'local.tailnet-kit.awg-autostart', 'RunAtLoad': True,
            'ProgramArguments': ['/bin/sh', str(a.SCRIPT)]})
        self.assertEqual(a.SCRIPT.stat().st_mode & 0o777, 0o755)
        self.assertIn(b'/usr/bin/python3 -I -B', a.SCRIPT.read_bytes())
        self.cli('install')
        self.cli('remove')
        self.cli('remove')
        self.assertEqual(self.mutations(), ['bootstrap', 'bootout'])
        self.assertFalse(any(f.exists() for f in self.files))
        self.assertEqual(a.APP.read_bytes(), self.app)

    def test_read_only(self):
        self.cli('install', '--dry-run')
        self.assertFalse(a.LOCK.exists())
        self.assertFalse(self.mutations())
        self.cli('install')
        self.calls.clear()
        self.cli('remove', '--dry-run')
        for args in ([], ['bogus'], ['status', 'x'], ['remove', 'x'], ['install', '--dry-run', 'x']):
            self.cli(*args, ok=False)
        self.assertFalse(self.mutations())
        self.assertTrue(all(f.exists() for f in self.files))

    def test_requires_root(self):
        self.replace(a.os, 'geteuid', lambda: self.uid + 1)
        self.assertIn('sudo', self.cli('install', ok=False))
        self.cli('remove', ok=False)
        self.cli('install', '--dry-run')
        self.assertFalse(a.LOCK.exists())

    def test_legacy_job_migration(self):
        # Byte-for-byte c32e8fd fixture; never run it. Paths only in the plist are sandboxed.
        script = '''#!/bin/sh
# local.tailnet-kit.awg-autostart — задача launchd (root): после перезагрузки macOS может держать
# legacy-демон AmneziaVPN запрещённым в фоне (в приложении Error 103), и launchd его не поднимает.
# Если plist приложения есть, а служба не загружена — загрузить её. Больше ничего не делает.
plist=/Library/LaunchDaemons/AmneziaVPN.plist
[ -f "$plist" ] || exit 0
launchctl print system/AmneziaVPN-service >/dev/null 2>&1 && exit 0
exec launchctl bootstrap system "$plist"
'''.encode()
        plist = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                 '<plist version="1.0">\n<dict>\n<key>Label</key>\n<string>local.tailnet-kit.awg-autostart</string>\n'
                 '<key>ProgramArguments</key>\n<array>\n<string>/bin/sh</string>\n'
                 f'<string>{a.SCRIPT}</string>\n</array>\n<key>RunAtLoad</key>\n<true/>\n'
                 '<key>StartInterval</key>\n<integer>60</integer>\n</dict>\n</plist>\n').encode()
        self.loaded = True
        for path, data, mode in [(a.SCRIPT, script, 0o755), (a.PLIST, plist, 0o644)]:
            path.write_bytes(data)
            path.chmod(mode)
        for path, data in [(a.SCRIPT, script), (a.PLIST, plist)]:
            path.write_bytes(data + b' ')
            self.cli('remove-legacy', ok=False)
            path.write_bytes(data)
        for op in ('install', 'remove', 'check-absent', 'check-compatible'):
            self.cli(op, ok=False)
        self.cli('remove-legacy', '--dry-run')
        self.assertFalse(self.mutations())
        self.fail['bootout'] = 5
        self.cli('remove-legacy', ok=False)
        self.assertEqual(a.SCRIPT.read_bytes(), script)
        self.assertEqual(a.PLIST.read_bytes(), plist)
        self.loaded = True
        self.fail.clear()
        self.cli('remove-legacy')
        self.assertEqual(self.mutations(), ['bootout', 'bootout'])
        self.assertFalse(a.SCRIPT.exists() or a.PLIST.exists())
        self.cli('check-compatible')
        self.cli('install')
        self.cli('remove-legacy', ok=False)
        self.cli('check-compatible')
        self.assertTrue(self.loaded)

    def test_preview_rejects_bad_lock(self):
        a.LOCK.symlink_to(a.APP)
        self.cli('install', '--dry-run', ok=False)
        self.assertFalse(self.mutations())

    def test_concurrent_manager(self):
        with a.locked():
            self.cli('install', ok=False)
        self.assertFalse(self.mutations())
        self.cli('install')
        with a.locked():
            self.cli('remove', ok=False)
        self.assertEqual(self.mutations(), ['bootstrap'])

    def test_stop_requires_both_success_and_absence(self):
        for fail in [{'bootout': 5}, {'stays-loaded': True}]:
            self.fail = {}
            self.cli('install')
            self.fail = fail
            self.cli('remove', ok=False)
            self.assertTrue(all(f.exists() for f in self.files))
            self.fail = {}
            self.cli('remove')

    def test_rollback(self):
        for fail in [{'bootstrap': 5}, {'bootstrap': 5, 'stays-absent': True}, {'stays-absent': True}]:
            self.fail = fail
            self.cli('install', ok=False)
            self.assertFalse(self.loaded)
            self.assertFalse(any(f.exists() for f in self.files))

    def test_rollback_ambiguous(self):
        self.fail = {'bootstrap': 5, 'stays-loaded': True}
        self.cli('install', ok=False)
        self.assertTrue(all(f.exists() for f in self.files))

    def test_partial_or_foreign(self):
        for file in self.files:
            for kind in ('foreign', 'symlink', 'hardlink'):
                if kind == 'foreign':
                    file.write_bytes(b'other')
                elif kind == 'symlink':
                    file.symlink_to(a.APP)
                else:
                    os.link(a.APP, file)
                for op in ('install', 'remove'):
                    self.cli(op, ok=False)
                    self.assertTrue(file.exists())
                file.unlink()
        self.assertFalse(self.mutations())
        self.assertEqual(a.APP.read_bytes(), self.app)

    def test_loaded_collision(self):
        self.loaded = True
        self.cli('remove', ok=False)
        self.cli('install', ok=False)
        self.assertFalse(self.mutations())

    def test_untrusted_registration_or_bytes(self):
        self.cli('install')
        self.fail['print-out'] = '\tpath = /another.plist\n'
        self.cli('remove', ok=False)
        self.fail.clear()
        for file in self.files:
            data = file.read_bytes()
            file.write_bytes(data + b' ')
            self.cli('remove', ok=False)
            file.write_bytes(data)
        self.assertEqual(self.mutations(), ['bootstrap'])

    def test_unknown_state(self):
        self.fail['print'] = 5
        for op in ('status', 'install', 'remove'):
            self.cli(op, ok=False)
        self.assertFalse(self.mutations())

    def test_partial_write_rollback(self):
        link = os.link

        def fail_second(src, dest):
            if dest == a.SCRIPT:
                dest.write_bytes(b'other')
            link(src, dest)
        self.replace(a.os, 'link', fail_second)
        self.cli('install', ok=False)
        self.assertFalse(a.HELPER.exists())
        self.assertEqual(a.SCRIPT.read_bytes(), b'other')
        self.assertFalse(self.mutations())

    def start(self):
        self.cli('install')
        self.calls.clear()
        for f in self.files:
            os.utime(f, (900, 900))
        self.replace(a, '__file__', str(a.HELPER))

    def worker(self):
        with contextlib.redirect_stderr(io.StringIO()):
            return a.main(['--boot'])

    def test_no_start_at_install(self):
        self.cli('install')
        self.replace(a, '__file__', str(a.HELPER))
        self.assertEqual(self.worker(), 0)
        self.assertFalse(self.vendor)

    def test_one_attempt_per_boot(self):
        self.start()
        self.assertEqual(self.worker(), 0)
        self.assertTrue(self.vendor)
        self.vendor = False  # manual stop
        self.worker()
        self.assertEqual(self.mutations(), ['bootstrap'])

    def test_loaded_service_is_left_alone(self):
        self.start()
        self.vendor = True
        self.assertEqual(self.worker(), 0)
        self.vendor = False
        self.worker()
        self.assertFalse(self.mutations())

    def test_age_bounds(self):
        self.start()
        for age in (-1, 180, 181, 179):
            self.now = self.boot + age
            self.worker()
            self.assertEqual(self.vendor, age == 179)

    def test_policy_or_status_unknown(self):
        for fail in ({'vendor-print': 5}, {'print-disabled': 5}, {'--verify': 1},
                     {'print-disabled-out': ''}, {'-n': 1}):
            with self.subTest(fail=fail):
                self.fail = fail
                self.cli('install', '--dry-run', ok=not ('--verify' in fail or 'print-disabled' in fail
                                                         or 'print-disabled-out' in fail))
        self.fail.clear()
        self.start()
        self.fail['vendor-print'] = 5
        self.assertNotEqual(self.worker(), 0)
        self.assertFalse(self.mutations())

    def test_policy_change(self):
        self.start()
        self.policy = 'disabled'
        self.worker()
        self.assertFalse(self.mutations())

    def test_verify_bootstrap_result(self):
        self.start()
        self.fail['app-stays-absent'] = True
        self.assertNotEqual(self.worker(), 0)
        self.worker()
        self.assertEqual(self.mutations(), ['bootstrap'])

    def test_vendor_identity(self):
        self.start()
        a.APP.write_bytes(plistlib.dumps(dict(plistlib.loads(self.app), EnvironmentVariables={'X': 'Y'})))
        self.assertNotEqual(self.worker(), 0)
        self.assertFalse(self.mutations())

    def test_non_executable_service(self):
        a.BIN.chmod(0o644)
        self.cli('install', '--dry-run', ok=False)
        self.assertFalse(self.mutations())

    def test_duplicate_plist_key(self):
        a.APP.write_bytes(self.app.replace(b'<dict>', b'<dict><key>Label</key><string>other</string>'))
        self.cli('install', ok=False)
        self.assertFalse(self.mutations())

    def test_missing_app(self):
        a.APP.unlink()
        self.cli('install', ok=False)
        self.assertFalse(self.mutations())


    def test_foreign_lock_or_link(self):
        a.LOCK.write_bytes(b'other')
        a.LOCK.chmod(0o600)
        self.cli('install', ok=False)
        self.assertEqual(a.LOCK.read_bytes(), b'other')
        a.LOCK.unlink()
        a.LOCK.symlink_to(a.APP)
        self.cli('install', ok=False)
        self.assertFalse(self.mutations())

    def test_invalid_signature_at_boot(self):
        self.start()
        self.fail['--verify'] = 1
        self.assertNotEqual(self.worker(), 0)
        self.assertFalse(self.mutations())

    def test_second_boot(self):
        self.start()
        self.assertEqual(self.worker(), 0)
        self.vendor = False
        self.session = '22222222-2222-2222-2222-222222222222'
        self.assertEqual(self.worker(), 0)
        self.assertTrue(self.vendor)

    def test_user_disabled(self):
        for policy in ('disabled', 'false', 'unknown', 'enabled\n"AmneziaVPN-service" => disabled'):
            self.policy = policy
            self.cli('install', ok=False)
        self.assertFalse(self.mutations())


if __name__ == '__main__':
    unittest.main()
