"""Exercise the real manager against disposable files and a stateful launchd double."""
import contextlib
import io
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root for the relay package
from relay import autostart as a


class Autostart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = d = Path(tmp.name)
        self.calls = []
        self.loaded = self.vendor = False
        self.faults = {}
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
        self.replace(time, 'time', lambda: self.now)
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
                self.vendor = not self.faults.get('app-stays-absent')
            else:
                self.assertEqual(rest[1], str(a.PLIST))
                self.loaded = not self.faults.get('stays-absent')
        elif op == 'bootout':
            self.assertEqual(rest, ['system/local.tailnet-kit.awg-autostart'])
            self.loaded = bool(self.faults.get('stays-loaded'))
        else:
            raise AssertionError(args)
        rc = self.faults.get(op, rc)
        return subprocess.CompletedProcess(args, rc, self.faults.get(op + '-out', out), '')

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
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(a.main(['en', 'check-absent']), 3)
            self.faults['print'] = 5
            self.assertEqual(a.main(['en', 'check-absent']), 1)
            self.faults.clear()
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
        self.faults['bootout'] = 5
        self.cli('remove-legacy', ok=False)
        self.assertEqual(a.SCRIPT.read_bytes(), script)
        self.assertEqual(a.PLIST.read_bytes(), plist)
        self.loaded = True
        self.faults.clear()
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
            self.faults = {}
            self.cli('install')
            self.faults = fail
            self.cli('remove', ok=False)
            self.assertTrue(all(f.exists() for f in self.files))
            self.faults = {}
            self.cli('remove')

    def test_rollback(self):
        for fail in [{'bootstrap': 5}, {'bootstrap': 5, 'stays-absent': True}, {'stays-absent': True}]:
            self.faults = fail
            self.cli('install', ok=False)
            self.assertFalse(self.loaded)
            self.assertFalse(any(f.exists() for f in self.files))

    def test_rollback_ambiguous(self):
        self.faults = {'bootstrap': 5, 'stays-loaded': True}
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
        self.faults['print-out'] = '\tpath = /another.plist\n'
        self.cli('remove', ok=False)
        self.faults.clear()
        for file in self.files:
            data = file.read_bytes()
            file.write_bytes(data + b' ')
            self.cli('remove', ok=False)
            file.write_bytes(data)
        self.assertEqual(self.mutations(), ['bootstrap'])

    def test_unknown_state(self):
        self.faults['print'] = 5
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

    def worker(self):
        with patch.object(a, '__file__', str(a.HELPER)), contextlib.redirect_stderr(io.StringIO()):
            return a.main(['--boot'])

    def test_log_records_outcome_once_and_status_respects_permissions(self):
        self.start()
        log = a.LOCK.with_suffix('.log')
        self.assertNotIn('Last record:', self.cli('status'))
        self.assertFalse(log.exists())
        self.faults['--verify'] = 1
        self.assertNotEqual(self.worker(), 0)
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertEqual(log.read_text(), '11111111 refused: signature\n')
        self.faults.clear()
        self.assertEqual(self.worker(), 0)
        self.assertFalse(self.mutations())
        self.assertEqual(log.read_text(), '11111111 refused: signature\n')
        self.assertIn('Last record: 11111111 refused: signature', self.cli('status'))
        self.session = '22222222-2222-2222-2222-222222222222'
        self.assertEqual(self.worker(), 0)
        self.assertEqual(self.mutations(), ['bootstrap'])
        self.assertIn('22222222 bootstrapped', self.cli('status', lang='ru'))
        self.session = '33333333-3333-3333-3333-333333333333'
        self.assertEqual(self.worker(), 0)
        self.assertIn('33333333 loaded', self.cli('status'))
        self.assertEqual(len(log.read_bytes().splitlines()), 3)
        self.replace(a.os, 'geteuid', lambda: self.uid + 1)
        status = self.cli('status')
        self.assertIn('Log: sudo KIT_LANG=en sh awg-autostart.sh status', status)
        self.assertNotIn('33333333', status)
        status = self.cli('status', lang='ru')
        self.assertIn('Журнал: sudo KIT_LANG=ru sh awg-autostart.sh status', status)
        self.assertNotIn('33333333', status)

    def test_log_protects_foreign_files_and_does_not_control_boot(self):
        self.start()
        log = a.LOCK.with_suffix('.log')
        target = self.d / 'other'
        target.write_bytes(b'11111111 loaded\n')
        target.chmod(0o600)
        for i, kind in enumerate(('symlink', 'hardlink', 'foreign', 'mode', 'fifo', 'large'), 2):
            with self.subTest(kind=kind):
                if kind == 'symlink':
                    log.symlink_to(target)
                elif kind == 'hardlink':
                    os.link(target, log)
                elif kind == 'fifo':
                    os.mkfifo(log, 0o600)
                else:
                    log.write_bytes({'mode': target.read_bytes(), 'large': b'11111111 loaded\n' * 300}.get(
                        kind, b'private.invalid\n'))
                    log.chmod(0o644 if kind == 'mode' else 0o600)
                before = log.read_bytes() if kind != 'fifo' else None
                self.session = f'{i:08d}-1111-1111-1111-111111111111'
                self.vendor = False
                self.assertEqual(self.worker(), 0)
                self.assertTrue(self.vendor)
                status = self.cli('status')
                self.assertNotIn('private.invalid', status)
                self.assertNotIn('11111111 loaded', status)
                if before is not None:
                    self.assertEqual(log.read_bytes(), before)
                log.unlink()

    def test_log_bounded_and_no_raw_diagnostics(self):
        self.start()
        log = a.LOCK.with_suffix('.log')
        self.faults['print-disabled-out'] = 'private.invalid 192.0.2.1'
        for i in range(160):
            self.session = f'{i:08d}-1111-1111-1111-111111111111'
            self.assertNotEqual(self.worker(), 0)
            self.assertLessEqual(log.stat().st_size, 4096)
        self.assertTrue(log.read_bytes().endswith(b'00000159 refused: policy\n'))
        self.assertNotIn('private.invalid', log.read_text())
        self.assertNotIn('192.0.2.1', log.read_text())
        self.assertFalse(self.mutations())

    def test_log_rolls_over_exactly_at_the_size_limit(self):
        self.start()
        self.policy = 'disabled'
        log = a.LOCK.with_suffix('.log')
        previous, rollovers = b'', []
        for i in range(500):
            self.session = f'{i:08d}-1111-1111-1111-111111111111'
            self.assertNotEqual(self.worker(), 0)
            line = f'{i:08d} refused: policy\n'.encode()
            current = log.read_bytes()
            if len(previous) + len(line) > a.LOG_LIMIT:
                self.assertEqual(current, line)  # rollover restarts from this record
                self.assertNotIn(previous[:8], current)
                rollovers.append(len(previous))
            else:
                self.assertEqual(current, previous + line)
            self.assertLessEqual(len(current), a.LOG_LIMIT)
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
            self.assertIn('Last record: ' + line.decode().strip(), self.cli('status'))
            previous = current
        self.assertGreaterEqual(len(rollovers), 2)
        self.assertFalse(self.mutations())
        # Byte-exact boundary: a full or nearly full log restarts, an over-limit
        # foreign file is refused untouched.
        for n in (4095, 4096, 4097):
            with self.subTest(size=n):
                prefix = next(b'aaaaaaaa loaded\n' * x + b'bbbbbbbb refused: policy\n' * y
                              for x in range(257) for y in range(164) if 16 * x + 25 * y == n)
                log.write_bytes(prefix)
                a.boot_log('cccccccc loaded')
                self.assertEqual(log.read_bytes(),
                                 b'cccccccc loaded\n' if n <= a.LOG_LIMIT else prefix)

    def test_log_on_bad_vendor_plist(self):
        self.start()
        a.APP.write_bytes(b'not a plist')
        self.assertNotEqual(self.worker(), 0)
        self.assertIn('refused: plist', self.cli('status'))
        self.assertFalse(self.mutations())

    def test_no_start_at_install(self):
        self.cli('install')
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

    def test_unlock_delay_or_clock_change_does_not_skip_boot(self):
        self.start()
        for seq, age in enumerate((188, 600, -1, 179, 180), 1):
            with self.subTest(age=age):
                self.session = f'{seq:08d}-1111-1111-1111-111111111111'
                self.now = self.boot + age
                self.vendor = False
                self.calls.clear()
                self.assertEqual(self.worker(), 0)
                self.vendor = False  # manual stop; same boot must not revive it
                self.assertEqual(self.worker(), 0)
                self.assertEqual([c for c in self.calls if c[1] == 'bootstrap'], [
                    ('/bin/launchctl', 'bootstrap', 'system', str(a.APP))])
                self.assertEqual(a.LOCK.read_bytes(), a.MAGIC + self.session.encode())

    def test_policy_or_status_unknown(self):
        for fail in ({'vendor-print': 5}, {'print-disabled': 5}, {'--verify': 1},
                     {'print-disabled-out': ''}, {'-n': 1}):
            with self.subTest(fail=fail):
                self.faults = fail
                self.cli('install', '--dry-run', ok=not ('--verify' in fail or 'print-disabled' in fail
                                                         or 'print-disabled-out' in fail))
        self.faults.clear()
        self.start()
        self.faults['vendor-print'] = 5
        self.assertNotEqual(self.worker(), 0)
        self.assertFalse(self.mutations())

    def test_policy_change(self):
        self.start()
        self.policy = 'disabled'
        self.worker()
        self.assertFalse(self.mutations())

    def test_verify_bootstrap_result(self):
        self.start()
        self.faults['app-stays-absent'] = True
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
        self.faults['--verify'] = 1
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
