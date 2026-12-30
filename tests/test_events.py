"""No system services, network or platform frameworks. Exercise the installed contract."""
import contextlib
import fcntl
import io
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from relay import events as e


class Timing(unittest.TestCase):
    def test_quiet_edge_burst_and_no_spontaneous_runs(self):
        q = e.Pending()
        self.assertIsNone(q.due)
        q.note(0)
        self.assertEqual(q.due, 3)
        q.note(2)
        self.assertEqual(q.due, 5)
        self.assertFalse(q.take(4.999))
        self.assertTrue(q.take(5))
        self.assertFalse(q.take(5.001))
        self.assertFalse(q.take(300))

    def test_storm_is_bounded_and_trailing_event_survives(self):
        q = e.Pending()
        starts = []
        for now in range(71):
            q.note(now)
            if q.take(now):
                starts.append(now)
        self.assertEqual(starts, [12, 42])
        self.assertFalse(q.take(71.999))
        self.assertTrue(q.take(72))
        self.assertFalse(q.take(73))

    def test_event_loop_only_dispatches_after_signal_or_wake_gap(self):
        current = [0, 0]
        steps = iter([(1, 0, False), (2, 0, True), (4, 0, True), (7, 0, False),
                      (33, 0, False), (34, 900, False), (37, 900, False)])
        calls = []

        def wait(seconds):
            self.assertGreater(seconds, 0)
            self.assertLessEqual(seconds, 10)
            current[0], current[1], changed = next(steps)
            return changed

        with self.assertRaises(StopIteration):
            e.loop(wait, lambda: calls.append(current[0]) or True, lambda: current[0], lambda: sum(current))
        self.assertEqual(calls, [7, 37])

    def test_only_busy_requeues_and_retries_end(self):
        for responses, expected in [([True], [3]), ([False], [3]), ([None, True], [3, 33]), ([None]*4, [3, 33, 63, 93])]:
            clock = [0]
            calls = []

            def wait(delay):
                if clock[0] > 170:
                    raise StopIteration
                clock[0] += delay
                return False

            def dispatch():
                calls.append(clock[0])
                return responses.pop(0)

            def signal(delay):
                if not clock[0]:
                    clock[0] = 0.0001
                    return True
                return wait(delay)

            with self.assertRaises(StopIteration):
                e.loop(signal, dispatch, lambda: clock[0], lambda: clock[0])
            self.assertEqual(list(map(round, calls)), expected)

    def test_filters_are_narrow_and_interval_remains(self):
        for suffix in ('Global/IPv4', 'Interface/en0/AirPort', 'Interface/en12/Link',
                       'Interface/en1/IPv4', 'Service/test-id/DHCP', 'Service/test-id/IPv4'):
            self.assertTrue(any(re.fullmatch(p, 'State:/Network/' + suffix) for p in e.PATTERNS))
        for suffix in ('Interface/utun0/Link', 'Global/DNS', 'Service/test-id/Proxy', 'Interface/en1/IPv4/X'):
            self.assertFalse(any(re.fullmatch(p, 'State:/Network/' + suffix) for p in e.PATTERNS))
        self.assertIn('^State:/IOKit/SystemPowerCapabilities$', e.PATTERNS)
        job = plistlib.loads((ROOT/'relay/job.plist').read_bytes())
        self.assertEqual(job['StartInterval'], 300)
        self.assertTrue(job['RunAtLoad'] and job['WatchPaths'])


class Subscription(unittest.TestCase):
    def test_observe_interrupt_releases_subscription_without_traceback(self):
        for lang, stopped in [('ru', 'Наблюдение завершено'), ('en', 'Observation stopped')]:
            with self.subTest(lang=lang):
                trace = []
                out, err = io.StringIO(), io.StringIO()

                @contextlib.contextmanager
                def subscription():
                    def wait(seconds):
                        trace.append(seconds)
                        raise KeyboardInterrupt
                    try:
                        yield wait
                    finally:
                        trace.append('closed')

                with patch.object(e.sys, 'platform', 'darwin'), patch.object(e, 'subscribe', subscription), \
                        patch.object(e, 'ctl') as ctl, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    try:
                        result = e.main(['observe', lang])
                    except KeyboardInterrupt:
                        self.fail('Ctrl+C escaped observe')
                self.assertEqual(result, 130)
                self.assertEqual(trace, [0.5, 'closed'])
                ctl.assert_not_called()
                self.assertEqual(err.getvalue(), '')
                start, end = out.getvalue().splitlines()
                self.assertIn('Ctrl+C', start)
                self.assertEqual(end, stopped)

    def test_callback_and_cleanup_without_system_frameworks(self):
        released, values, callbacks = [], [], []
        result = [3]

        def run(mode, seconds, single):
            if result[0] == 4:
                callbacks[0](None, None, None)
            return result[0]

        def bind(lib, name, return_type, *args):
            def call(*args):
                if name == 'CFStringCreateWithCString':
                    values.append(args[1].decode())
                    return len(values)
                if name == 'SCDynamicStoreCreate':
                    callbacks.append(args[2])
                if name == 'CFRunLoopRunInMode':
                    return run(*args)
                if name == 'CFRelease':
                    released.append(args[0])
                if name == 'CFRunLoopRemoveSource':
                    released.append('detach')
                return {'CFArrayCreate': 20, 'SCDynamicStoreCreate': 21,
                        'SCDynamicStoreCreateRunLoopSource': 22}.get(name, 1)
            return call

        with patch.object(e.c, 'CDLL'), patch.object(e.c.c_void_p, 'in_dll', return_value=e.c.c_void_p(1)), \
                patch.object(e, 'bind', bind):
            with self.assertRaises(ValueError), e.subscribe() as wait:
                self.assertEqual(values, [e.LABEL, *e.PATTERNS])
                self.assertFalse(wait(1))
                result[0] = 4
                self.assertTrue(wait(1))
                result[0] = 3
                self.assertFalse(wait(1))
                result[0] = 1
                wait(1)
        self.assertEqual(released, ['detach', 22, 21, 20, *range(len(values), 0, -1)])


class Observer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        d = self.d = Path(temp.name)
        for name in ('HELPER', 'PLIST', 'RELAY', 'JOB', 'MANAGER'):
            self.replace(e, name, d/getattr(e, name).name)
        self.replace(e, 'OWNER', os.getuid())
        self.replace(e, 'subscribe', lambda: contextlib.nullcontext(lambda t: False))
        e.RELAY.write_bytes((ROOT/'relay/sync.py').read_bytes())
        self.job = plistlib.loads((ROOT/'relay/job.plist').read_bytes())
        self.job['ProgramArguments'][2] = str(e.RELAY)
        self.job['ProgramArguments'][4:5] = ['auto', '--pf', 'utun3', '--adopt-stale']
        e.JOB.write_bytes(plistlib.dumps(self.job))
        for path in (e.RELAY, e.JOB):
            path.chmod(0o644)
        self.active = False
        self.fault = ''
        self.calls = []
        self.replace(subprocess, 'run', self.run_command)

    def replace(self, obj, key, value):
        p = patch.object(obj, key, value)
        p.start()
        self.addCleanup(p.stop)

    def run_command(self, cmd, **kwargs):
        self.assertEqual(cmd[0], '/bin/launchctl')
        self.assertLessEqual(kwargs['timeout'], 10)
        op, *args = cmd[1:]
        self.calls.append((op, *args))
        rc, out = 0, ''
        if op == 'print':
            observer = args == ['system/local.tailnet-kit.events']
            if not observer:
                self.assertEqual(args, ['system/local.tailnet-kit.relays'])
            if self.fault == 'unknown':
                rc = 5
            elif (observer and not self.active) or (not observer and self.fault == 'missing'):
                rc = 113
            else:
                file = e.PLIST if observer else e.JOB
                argv = plistlib.loads(file.read_bytes())['ProgramArguments']
                if self.fault == ('foreign-observer' if observer else 'foreign-relay'):
                    argv.append('--bogus')
                state = 'running' if observer or self.fault == 'busy' else 'not running'
                out = '\tpath = %s\n\tprogram = %s\n\targuments = {\n%s\t}\n\tstate = %s\n' % (
                    file, argv[0], ''.join('\t\t%s\n' % a for a in argv), state)
        elif op == 'bootstrap':
            self.assertEqual(args, ['system', str(e.PLIST)])
            self.active = True
            if self.fault == 'bootstrap':
                rc = 5
        elif op == 'bootout':
            self.assertEqual(args, ['system/local.tailnet-kit.events'])
            self.active = self.fault == 'still-active'
        elif op == 'kickstart':
            self.assertEqual(args, ['system/local.tailnet-kit.relays'])
            if self.fault == 'timeout':
                raise subprocess.TimeoutExpired(cmd, 3)
        else:
            self.fail(op)
        return subprocess.CompletedProcess(cmd, rc, out, '')

    def cli(self, op, success=True):
        buf = io.StringIO()
        with contextlib.ExitStack() as stack, patch.object(e.sys, 'platform', 'darwin'), \
                contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
            if op == 'enable':
                e.MANAGER.mkdir(mode=0o700)
                stack.callback(e.MANAGER.rmdir)
                for name in ('events.py', 'sync.py', 'job.plist'):
                    path = e.MANAGER/name
                    path.write_bytes((ROOT/'relay'/name).read_bytes())
                    path.chmod(0o644)
                    stack.callback(path.unlink)
                stack.enter_context(patch.object(e, '__file__', str(e.MANAGER/'events.py')))
            rc = e.main([op, 'en'])
        self.assertEqual(rc == 0, success, (op, buf.getvalue()))
        self.assertNotIn(str(self.d), buf.getvalue())
        return buf.getvalue()

    def test_missing_helper_directory_requires_confirmed_absence_for_status(self):
        parent = self.d/'missing'
        self.replace(e, 'HELPER', parent/'helper.py')
        for rc in (113, 0, 5):
            with self.subTest(rc=rc), patch.object(e, 'ctl', return_value=subprocess.CompletedProcess([], rc)) as ctl:
                out = self.cli('status', rc == 113)
                ctl.assert_called_once_with('print', 'system/' + e.LABEL)
                self.assertEqual('absent' in out, rc == 113)
        self.cli('disable', False)
        self.assertFalse(parent.exists())
        parent.symlink_to(self.d)
        self.cli('status', False)
        parent.unlink()
        parent.touch()
        self.cli('status', False)

    def test_enable_disable_idempotent_status_read_only(self):
        self.assertIn('absent', self.cli('status'))
        self.cli('enable')
        self.cli('enable')
        self.assertIn('running', self.cli('status'))
        self.assertEqual(e.HELPER.read_bytes(), Path(e.__file__).read_bytes())
        job = plistlib.loads(e.PLIST.read_bytes())
        self.assertEqual(job['ProgramArguments'][:5], ['/usr/bin/python3', '-I', '-B', str(e.HELPER), '--watch'])
        self.assertTrue(job['KeepAlive'])
        self.assertGreaterEqual(job['ThrottleInterval'], 30)
        self.cli('disable')
        self.cli('disable')
        self.assertFalse(e.HELPER.exists() or e.PLIST.exists())
        self.assertEqual([x[0] for x in self.calls if x[0] != 'print'], ['bootstrap', 'bootout'])

    def test_dispatch_requires_intact_relay_and_skips_active_or_uncertain(self):
        self.cli('enable')
        digest = plistlib.loads(e.PLIST.read_bytes())['ProgramArguments'][-1]
        for fault in ('missing', 'busy', 'unknown', 'foreign-relay', 'foreign-observer', 'manager', 'changed', 'timeout', ''):
            with self.subTest(fault=fault):
                self.calls.clear()
                self.fault = fault
                if fault == 'manager':
                    e.MANAGER.mkdir()
                if fault == 'changed':
                    e.RELAY.write_bytes(b'changed')
                self.assertIs(e.request(digest), None if fault == 'busy' else not fault)
                self.assertEqual([x for x in self.calls if x[0] != 'print'],
                                 [('kickstart', 'system/local.tailnet-kit.relays')] if fault in ('', 'timeout') else [])
                if fault == 'manager':
                    e.MANAGER.rmdir()
                if fault == 'changed':
                    e.RELAY.write_bytes((ROOT/'relay/sync.py').read_bytes())

    def test_refuse_foreign_files_and_active_registration(self):
        self.cli('enable')
        for fault in ('unknown', 'foreign-observer', 'still-active'):
            self.fault = fault
            self.cli('disable', False)
            self.assertTrue(self.active and e.PLIST.exists() and e.HELPER.exists())
        self.fault = ''
        e.HELPER.write_bytes(b'foreign')
        self.cli('disable', False)
        self.assertTrue(self.active)
        e.HELPER.unlink()
        e.HELPER.symlink_to(e.RELAY)
        self.cli('enable', False)
        self.cli('disable', False)
        self.assertTrue(e.HELPER.is_symlink() and self.active)

    def test_installed_worker_uses_no_checkout_and_read_only_never_kicks(self):
        self.cli('enable')
        digest = plistlib.loads(e.PLIST.read_bytes())['ProgramArguments'][-1]
        self.calls.clear()
        with patch.object(e, '__file__', str(e.HELPER)), patch.object(e, 'loop', lambda wait, dispatch: dispatch()):
            self.cli('--watch', False)  # a locale is not a valid pin
            with patch.object(e.sys, 'platform', 'darwin'):
                self.assertEqual(e.main(['--watch', digest]), 0)
            self.assertEqual([x for x in self.calls if x[0] == 'kickstart'], [('kickstart', 'system/'+e.TARGET)])
            self.calls.clear()
            self.assertIn('Would request', self.cli('observe'))
            self.assertEqual(self.calls, [])

    def test_missing_subscription_or_unsafe_file_never_starts(self):
        with patch.object(e, 'subscribe', side_effect=OSError):
            self.cli('enable', False)
        self.assertFalse(e.PLIST.exists() or e.HELPER.exists())
        e.JOB.chmod(0o666)
        self.cli('enable', False)
        self.assertFalse([x for x in self.calls if x[0] != 'print'])

    def test_direct_enable_from_mutable_checkout_is_refused(self):
        checkout = self.d/'checkout'
        checkout.mkdir()
        source = checkout/'events.py'
        for name in ('sync.py', 'job.plist', 'events.py'):
            (checkout/name).write_bytes((ROOT/'relay'/name).read_bytes())
        original = source.read_bytes()

        def modify(_):
            source.write_bytes(original + b'\n# changed during subscription\n')
            return False

        with patch.object(e, '__file__', str(source)), patch.object(e, 'subscribe', lambda: contextlib.nullcontext(modify)), \
                patch.object(e.sys, 'platform', 'darwin'), contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = e.main(['enable', 'en'])
        self.assertFalse(e.HELPER.exists() and e.HELPER.read_bytes() != original,
                         'modified checkout bytes reached the helper')
        self.assertNotEqual(rc, 0)
        self.assertFalse(self.active or e.PLIST.exists() or e.HELPER.exists())
        self.assertFalse([x for x in self.calls if x[0] != 'print'])

    def test_changed_snapshot_after_subscription_is_not_published(self):
        def modify(_):
            (e.MANAGER/'events.py').write_bytes(b'# changed snapshot\n')
            return False

        with patch.object(e, 'subscribe', lambda: contextlib.nullcontext(modify)):
            self.cli('enable', False)
        self.assertFalse(self.active or e.PLIST.exists() or e.HELPER.exists())
        self.assertFalse([x for x in self.calls if x[0] != 'print'])
        self.cli('enable')
        self.assertEqual(e.HELPER.read_bytes(), Path(e.__file__).read_bytes())

    def test_failed_registration_rolls_back_observer_only(self):
        self.fault = 'bootstrap'
        self.cli('enable', False)
        self.assertFalse(self.active or e.PLIST.exists() or e.HELPER.exists())
        self.assertTrue(e.JOB.exists() and e.RELAY.exists())

    def test_upgrade_lock_and_invalid_configuration_block_enable(self):
        fd = os.open(self.d, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.cli('enable', False)
        finally:
            os.close(fd)
        for fault in ('foreign-relay', 'missing', 'unknown', 'bad-args'):
            self.fault = fault
            if fault == 'bad-args':
                self.job['ProgramArguments'].append('--migrate')
                e.JOB.write_bytes(plistlib.dumps(self.job))
            self.cli('enable', False)
        self.assertFalse(self.active or e.PLIST.exists() or e.HELPER.exists())
        self.assertFalse([x for x in self.calls if x[0] != 'print'])


if __name__ == '__main__':
    unittest.main()
