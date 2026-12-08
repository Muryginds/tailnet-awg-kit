"""Exercise the journal on disk and simulate Darwin's route command boundary."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from relay import sync

IP = '8.8.8.8'
OLD = ('192.168.1.1', 'en0')
NEW = ('192.168.2.1', 'en1')
BOOT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
HEADER = 'Routing tables\n\nInternet:\nDestination Gateway Flags Netif Expire\n'


class Routes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / 'private'
        self.table = {}
        self.mutations = []
        self.boot = BOOT
        p = patch.object(sync, 'output', side_effect=self.command)
        p.start()
        self.addCleanup(p.stop)

    def command(self, *args):
        if args == ('/usr/sbin/sysctl', '-n', 'kern.bootsessionuuid'):
            return self.boot + '\n'
        if args == ('/usr/sbin/netstat', '-rna', '-f', 'inet'):
            return HEADER + 'default 192.168.1.1 UGScg en0\n' + ''.join(
                '%s %s %s %s\n' % (ip, gw, flags, dev)
                for ip, (gw, dev, flags) in self.table.items())
        route, numeric, op, host, ip, gw, ifp, dev = args
        self.assertEqual((route, numeric, host, ifp), ('/sbin/route', '-n', '-host', '-ifp'))
        self.mutations.append((op, ip, gw, dev))
        if op == 'add':
            self.assertNotIn(ip, self.table)
            self.table[ip] = gw, dev, 'UGHS'
        else:
            self.assertEqual(op, 'delete')
            self.assertEqual(self.table.pop(ip), (gw, dev, 'UGHS'))
        return '%s host %s: gateway %s\n' % (op, ip, gw)

    def apply(self, desired, finish=None):
        with sync.route_journal(self.state) as journal:
            sync.reconcile(journal, desired, finish)

    def test_gateway_change_and_persistent_cleanup(self):
        self.apply({IP: OLD})
        self.apply({IP: NEW})
        self.apply({IP: NEW})
        self.apply({})
        self.assertEqual(self.mutations, [('add', IP, *OLD), ('delete', IP, *OLD),
                                         ('add', IP, *NEW), ('delete', IP, *NEW)])

    def test_no_adoption_and_drift(self):
        self.table[IP] = (*OLD, 'UGHS')
        self.apply({IP: OLD})
        self.apply({})
        self.assertFalse(self.mutations)
        del self.table[IP]
        self.apply({IP: OLD})
        self.table[IP] = (*NEW, 'UGHS')
        self.apply({IP: NEW})
        self.table[IP] = (*OLD, 'UGHS')
        self.apply({})
        self.assertEqual(len(self.mutations), 1)

    def test_pf_failure_reverses_gateway_change_and_new_host(self):
        def fail():
            raise ValueError('PF failed')
        self.apply({IP: OLD})
        with self.assertRaisesRegex(ValueError, 'PF failed'):
            self.apply({IP: NEW, '9.9.9.9': NEW}, fail)
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})
        self.apply({})
        self.assertFalse(self.table)

    def test_reboot_forgets(self):
        self.apply({IP: OLD})
        self.boot = 'bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee'
        self.apply({})
        self.assertIn(IP, self.table)

    def test_scoped_dynamic_duplicate_and_covering_routes(self):
        for rows in ([f'{IP} {OLD[0]} UGHSI en0'], [f'{IP} {OLD[0]} UGHW en0 18'],
                     [f'{IP} {OLD[0]} UGHS en0', f'{IP} link#4 UHLWI en1 !'],
                     [f'{IP}/32 {OLD[0]} UGS en0']):
            with self.subTest(rows=rows), patch.object(sync, 'output', return_value=HEADER + '\n'.join(rows)):
                self.assertIs(sync.live_routes()[IP], sync.CONFLICT)
        with patch.object(sync, 'output', return_value=HEADER + '8.8.8/24 link#4 UCS en1\n'):
            self.assertNotIn(IP, sync.live_routes())

    def test_interrupted_after_kernel_add_is_not_adopted(self):
        def interrupted(*args):
            response = self.command(*args)
            if args[0] == '/sbin/route':
                raise TimeoutError('no reply')
            return response
        with patch.object(sync, 'output', side_effect=interrupted):
            with self.assertRaises(TimeoutError):
                self.apply({IP: OLD})
        self.apply({IP: OLD})
        self.apply({})
        self.assertIn(IP, self.table)
        self.assertEqual(len(self.mutations), 1)

    def test_route_error_in_stdout_rolls_back_only_prior_operations(self):
        def race(*args):
            if args[:5] == ('/sbin/route', '-n', 'add', '-host', '9.9.9.9'):
                self.table['9.9.9.9'] = (*NEW, 'UGHS')
                return 'add host 9.9.9.9: gateway 192.168.2.1: File exists\n'
            return self.command(*args)
        with patch.object(sync, 'output', side_effect=race):
            with self.assertRaisesRegex(ValueError, 'not confirmed'):
                self.apply({IP: OLD, '9.9.9.9': NEW})
        self.apply({})
        self.assertEqual(self.table, {'9.9.9.9': (*NEW, 'UGHS')})

    def test_corrupt_state_and_symlink_refused(self):
        self.apply({IP: OLD})
        journal = self.state / 'owned.json'
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        journal.write_text('{')
        with self.assertRaises(ValueError):
            self.apply({})
        journal.rename(self.state / 'other')
        journal.symlink_to('other')
        with self.assertRaises(OSError):
            self.apply({})
        self.assertIn(IP, self.table)

    def test_atomic_save_failure_rolls_back(self):
        self.apply({})
        original = os.replace
        def fail_first(src, dst):
            if IP in Path(src).read_text():
                raise OSError('disk full')
            original(src, dst)
        with patch.object(os, 'replace', side_effect=fail_first):
            with self.assertRaisesRegex(OSError, 'disk full'):
                self.apply({IP: OLD})
        self.assertFalse(self.table)
        self.apply({})

    def test_cleanup_cli_does_not_plan_or_use_tailscale(self):
        self.apply({IP: OLD})
        with sync.route_journal(self.state) as journal:
            import contextlib
            with patch.object(sync.sys, 'argv', ['sync.py', '--cleanup-owned']), \
                 patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid', return_value=0), \
                 patch.object(sync, 'route_journal', return_value=contextlib.nullcontext(journal)), \
                 patch.object(sync, 'plan', side_effect=AssertionError('unexpected plan')):
                sync.main()
        self.assertFalse(self.table)

    def test_lock_and_private_permissions(self):
        with sync.route_journal(self.state):
            with self.assertRaises(BlockingIOError):
                self.apply({IP: OLD})
        self.apply({IP: OLD})
        os.chmod(self.state, 0o755)
        with self.assertRaises(ValueError):
            self.apply({})
        self.assertIn(IP, self.table)


if __name__ == '__main__':
    unittest.main()
