"""Exercise the journal on disk and simulate Darwin's route command boundary."""
import errno
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from relay import sync

IP = '8.8.8.8'
OLD = ('192.168.1.1', 'en0')
NEW = ('192.168.2.1', 'en1')
BOOT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
HEADER = 'Routing tables\n\nInternet:\nDestination Gateway Flags Netif Expire\n'
PREVIOUS = '192.168.1.4'
CURRENT = '192.168.1.2'  # en0's address now; routes created earlier may keep an older one


class Routes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / 'private'
        self.table = {}
        self.scoped = {}  # kernel copies made for interface-bound lookups
        self.clones = {}  # kernel clones of host routes for interface-bound sockets: WASCLONED|IFSCOPE, with Expire
        self.source = {}  # stale source addresses kept by routes; fresh routes use CURRENT
        self.mutations = []
        self.twin_after_add = False   # kernel's interface-bound copy appears right after our add
        self.foreign_after_add = False  # somebody replaces our route right after our add
        self.transient = False        # a dynamic 5-column duplicate shows up for our owned route
        self.boot = BOOT
        p = patch.object(sync, 'output', side_effect=self.command)
        p.start()
        self.addCleanup(p.stop)
        self.real_interface_address = sync.interface_address
        for name, kw in (('interface_address', {'return_value': CURRENT}),
                         ('route_source', {'side_effect': lambda ip: self.source.get(ip, CURRENT)})):
            p = patch.object(sync, name, **kw)
            p.start()
            self.addCleanup(p.stop)

    def command(self, *args):
        if args == ('/usr/sbin/sysctl', '-n', 'kern.bootsessionuuid'):
            return self.boot + '\n'
        if args == ('/usr/sbin/netstat', '-rna', '-f', 'inet'):
            text = (HEADER + 'default 192.168.1.1 UGScg en0\n'
                    + ''.join('%s %s %s %s\n' % (ip, gw, flags, dev) for ip, (gw, dev, flags) in self.table.items())
                    + ''.join('%s %s UGHSI %s\n' % (ip, *pair) for ip, pair in self.scoped.items())
                    + ''.join('%s %s UGHW3Ig %s 1514\n' % (ip, *pair) for ip, pair in self.clones.items()))
            if self.transient:
                text = text.replace(f'{IP} {OLD[0]} UGHS en0\n', f'{IP} {OLD[0]} UGHW en0 18\n')
            return text
        route, numeric, op, host, *rest = args
        self.assertEqual((route, numeric, host), ('/sbin/route', '-n', '-host'))
        if rest[0] == '-ifscope':
            dev, ip, gw = rest[1:]
            self.assertEqual(op, 'delete')
            self.mutations.append((op, ip, gw, dev, 'scoped'))
            self.assertEqual(self.scoped.pop(ip), (gw, dev))
            return f'{op} host {ip}: gateway {gw}\n'
        ip, gw, ifp, dev = rest
        self.assertEqual(ifp, '-ifp')
        self.mutations.append((op, ip, gw, dev))
        if op == 'add':
            self.assertNotIn(ip, self.table)
            self.table[ip] = gw, dev, 'UGHS'
            self.source.pop(ip, None)
            if ip == IP and self.twin_after_add:
                self.scoped[ip] = (gw, dev)
            if ip == IP and self.foreign_after_add:
                self.table[ip] = (*NEW, 'UGHS')
        else:
            self.assertEqual(op, 'delete')
            self.assertEqual(self.table.pop(ip), (gw, dev, 'UGHS'))
        return f'{op} host {ip}: gateway {gw}\n'

    def apply(self, desired, finish=None, *, adopt=False):
        with sync.route_journal(self.state) as journal:
            sync.reconcile(journal, desired, finish, adopt_stale=adopt)

    def test_matching_unexpected_scoped_flags_block_cleanup(self):
        self.apply({IP: OLD})
        self.mutations.clear()
        self.scoped[IP] = OLD
        def changed(*args):
            return self.command(*args).replace('UGHSI', 'UGHRI')
        with patch.object(sync, 'output', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'scoped conflict'):
                self.apply({})
        self.assertEqual(self.mutations, [])
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertEqual(journal.owned, {IP: OLD})

    def test_scoped_cleanup_conflict_keeps_ownership_until_retry(self):
        self.apply({IP: OLD})
        self.mutations.clear()
        self.scoped[IP] = NEW
        for extra in ('', f'{IP} {OLD[0]} UGHSI en0\n'):
            def snapshot(*args):
                result = self.command(*args)
                return result + extra if args[0] == '/usr/sbin/netstat' else result
            with self.subTest(extra=extra), patch.object(sync, 'output', side_effect=snapshot):
                with self.assertRaisesRegex(ValueError, 'scoped conflict'):
                    self.apply({})
                self.assertFalse(self.mutations)
                with sync.route_journal(self.state, readonly=True) as journal:
                    self.assertEqual(journal.owned, {IP: OLD})
        self.scoped.clear()
        self.apply({})
        self.assertEqual(self.mutations, [('delete', IP, *OLD)])
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertFalse(journal.owned)

    def test_gateway_prefers_one_unscoped_default_or_explicit_interface(self):
        primary = 'default 192.168.1.1 UGScg en0\n'
        secondary = 'default 192.168.2.1 UGScIg en1\n'
        for table in (primary + secondary, secondary + primary):
            self.assertEqual(sync.gateway('auto', table), ('en0', OLD[0]))
            self.assertEqual(sync.gateway('en1', table), ('en1', NEW[0]))
        for table in (primary + secondary.replace('Ig', 'g'), secondary,
                      primary.replace('UGScg','UGRS'), primary.replace('UGScg','GS')):
            with self.assertRaises(ValueError):
                sync.gateway('auto', table)

    def test_derp_map_rejects_noncanonical_entries(self):
        for invalid in [134744072, True, '127.0.0.1', '224.0.0.2', '10.0.0.1']:
            with self.assertRaises(ValueError):
                sync.addresses({'Regions': {'1': {'Nodes': [{'IPv4': invalid}]}}})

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

    def test_scoped_conflicts_are_order_independent(self):
        from itertools import permutations
        rows = [f'{IP} {OLD[0]} UGHS en0', f'{IP} {OLD[0]} UGHSI en0',
                f'{IP} {NEW[0]} UGHSI en1']
        for order in permutations(rows):
            with self.subTest(order=order), patch.object(sync, 'output', return_value=HEADER + '\n'.join(order)):
                self.assertIs(sync.live_routes()[IP], sync.CONFLICT)

    def test_own_scoped_copy_is_dropped_before_repair_and_cleanup(self):
        self.apply({IP: OLD})
        self.scoped[IP] = OLD  # the kernel's copy of our route for an interface-bound socket
        self.source[IP] = PREVIOUS
        self.apply({IP: OLD})
        self.assertEqual(self.mutations[1:], [('delete', IP, *OLD, 'scoped'),
                                              ('delete', IP, *OLD), ('add', IP, *OLD)])
        self.assertFalse(self.scoped)
        self.apply({})
        self.assertEqual(self.mutations[-1], ('delete', IP, *OLD))
        self.assertFalse(self.table)

    def test_foreign_scoped_copy_defers_repair_and_keeps_ownership(self):
        self.apply({IP: OLD})
        self.scoped[IP] = NEW  # another gateway and interface: not a copy of our route
        self.source[IP] = PREVIOUS
        self.apply({IP: OLD})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])  # skipped, still owned
        self.scoped.clear()
        self.apply({IP: OLD})
        self.assertEqual(self.mutations[1:], [('delete', IP, *OLD), ('add', IP, *OLD)])

    def test_kernel_scoped_clones_are_cache_not_conflicts(self):
        # macOS clones a host route for every interface-bound socket lookup:
        # RTF_WASCLONED|RTF_IFSCOPE with an Expire column ("UGHW3Ig en0 1514").
        # route(8) cannot create the W flag, so it is never someone's setting.
        for flags, tail in (('UGHW3Ig', '1514'), ('UGHWIig', ''), ('UGHW3Ig', '0')):
            row = f'{IP} {OLD[0]} {flags} {OLD[1]}' + (f' {tail}' if tail else '')
            with self.subTest(row=row), patch.object(sync, 'output', return_value=HEADER + 'default 192.168.1.1 UGScg en0\n' + row + '\n'):
                self.assertNotIn(IP, sync.live_routes())
                self.assertNotIn(IP, sync.parse_routes()[1])
                self.assertEqual(sync.preview_sources([IP], OLD)['absent'], 1)
        # A static scoped twin (no W) is still the kernel's copy of our route.
        self.scoped[IP] = OLD
        self.assertEqual(sync.parse_routes()[1], {IP: OLD})
        self.assertIs(sync.live_routes()[IP], sync.CONFLICT)
        # An unscoped dynamic duplicate stays a conflict, as before.
        with patch.object(sync, 'output', return_value=HEADER + f'{IP} {OLD[0]} UGHW en0 18\n'):
            self.assertIs(sync.live_routes()[IP], sync.CONFLICT)
        # A link-layer clone on another interface (L, "link#N") claims the address.
        with patch.object(sync, 'output', return_value=HEADER + f'default {OLD[0]} UGScg en0\n{IP} {OLD[0]} UGHS en0\n{IP} link#4 UHLWI en1 !\n'):
            self.assertIs(sync.live_routes()[IP], sync.CONFLICT)

    def test_orphaned_kernel_clone_does_not_block_recreate_or_cleanup(self):
        # After DHCP moves the interface address the kernel drops the parent
        # host route but keeps the clones held by open sockets. The next run
        # must see "absent", re-add the route and still be able to clean up.
        self.apply({IP: OLD})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])
        del self.table[IP]  # the kernel purged the route bound to the old address
        self.clones[IP] = OLD  # Tailscale's socket keeps its clone alive
        self.apply({IP: OLD})
        self.assertEqual(self.mutations[1:], [('add', IP, *OLD)])
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, {IP: OLD})
        self.apply({})  # remove must not be blocked by the clone
        self.assertEqual(self.mutations[-1], ('delete', IP, *OLD))
        self.assertFalse(self.table)
        self.assertTrue(self.clones)  # cache is left alone

    def test_copy_appearing_during_save_reports_incomplete_cleanup(self):
        self.apply({IP: OLD})
        save = sync.Journal.save
        def race(journal):
            self.scoped[IP] = OLD
            save(journal)
        with patch.object(sync.Journal, 'save', race):
            with self.assertRaisesRegex(ValueError, 'cleanup interrupted'):
                self.apply({})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])  # nothing deleted under a changed table
        self.assertIn(IP, self.table)
        self.apply({})  # ownership was already released; a healthy orphan is left alone
        self.assertEqual(self.mutations, [('add', IP, *OLD)])
        self.assertIn(IP, self.table)
        self.assertEqual(self.scoped, {IP: OLD})

    def test_scoped_delete_refused_raises_and_keeps_parent(self):
        self.apply({IP: OLD})
        self.scoped[IP] = OLD
        self.source[IP] = PREVIOUS
        def refuse(*args):
            if args[:5] == ('/sbin/route', '-n', 'delete', '-host', '-ifscope'):
                return f'delete host {IP}: gateway {OLD[0]}: not in table\n'
            return self.command(*args)
        with patch.object(sync, 'output', side_effect=refuse):
            with self.assertRaisesRegex(ValueError, 'scoped route delete not confirmed'):
                self.apply({IP: OLD})
        self.assertIn(IP, self.table)
        self.assertEqual(self.scoped, {IP: OLD})
        self.apply({IP: OLD})
        self.assertEqual(self.mutations[-3:], [('delete', IP, *OLD, 'scoped'),
                                               ('delete', IP, *OLD), ('add', IP, *OLD)])

    def test_retired_relay_leaves_with_its_scoped_copy_at_journal_capacity(self):
        owned = {f'8.8.{i // 256}.{i % 256}': OLD for i in range(1024)}
        with sync.route_journal(self.state) as journal:
            journal.owned = owned
            journal.save()
        self.table = {ip: (*OLD, 'UGHS') for ip in owned}
        retired = '8.8.0.1'
        self.scoped[retired] = OLD
        desired = owned.copy()
        del desired[retired]
        desired[IP] = OLD

        self.apply(desired)
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, desired)
        self.assertEqual(self.mutations, [('delete', retired, *OLD, 'scoped'),
                                          ('delete', retired, *OLD), ('add', IP, *OLD)])
        self.assertNotIn(retired, self.table)
        self.assertFalse(self.scoped)

    def test_inconclusive_socket_probes_do_not_recreate_healthy_routes(self):
        self.apply({IP: OLD})
        for code in (errno.EACCES, errno.EMFILE, errno.ENETUNREACH):
            with self.subTest(code=code), patch.object(sync, 'route_source', side_effect=OSError(code, 'probe failed')):
                self.apply({IP: OLD})
                self.assertEqual(self.mutations, [('add', IP, *OLD)])

    def test_ifconfig_failure_does_not_trigger_repair(self):
        self.apply({IP: OLD})
        with patch.object(sync, 'interface_address', side_effect=OSError('unavailable')):
            self.apply({IP: OLD})
            self.assertIsNone(sync.source_is_stale(IP, OLD, {}))
        self.assertEqual(len(self.mutations), 1)

    def test_repairs_one_host_at_a_time_and_checks_source_again(self):
        other = '9.9.9.9'
        desired = {IP: OLD, other: OLD}
        self.apply(desired)
        with patch.object(sync, 'route_source', side_effect=[PREVIOUS, CURRENT] * 2) as probe:
            self.apply(desired)
        self.assertEqual(self.mutations[2:], [(op, ip, *OLD) for ip in desired for op in ('delete', 'add')])
        self.assertEqual([c.args[0] for c in probe.call_args_list], [IP, IP, other, other])

    def test_unverified_repair_stops_before_touching_next_relay(self):
        desired = {IP: OLD, '9.9.9.9': OLD}
        self.apply(desired)
        for result in (PREVIOUS, PermissionError(errno.EACCES, 'denied')):
            with sync.route_journal(self.state) as journal:
                first = next(iter(journal.owned))
            self.mutations.clear()
            with patch.object(sync, 'route_source', side_effect=[PREVIOUS, result]):
                with self.assertRaisesRegex(ValueError, 'source'):
                    self.apply(desired)
            self.assertEqual(self.mutations, [('delete', first, *OLD), ('add', first, *OLD)])
            with sync.route_journal(self.state) as journal:
                self.assertEqual(journal.owned, desired)

    def test_stale_source_left_alone_when_unverifiable_but_repaired_when_unusable(self):
        self.apply({IP: OLD})
        self.source[IP] = PREVIOUS
        with patch.object(sync, 'interface_address', return_value=None):
            self.apply({IP: OLD})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])
        with patch.object(sync, 'route_source', side_effect=[OSError(errno.EADDRNOTAVAIL, 'unavailable'), CURRENT]):
            self.apply({IP: OLD})
        self.assertEqual(self.mutations[1:], [('delete', IP, *OLD), ('add', IP, *OLD)])
        self.assertIn('healthy=1', self.preview())

    def preview(self):
        import contextlib
        lines = io.StringIO()
        plan = (OLD[1], OLD[0], [IP, '9.9.9.9'], None)
        with patch.object(sync.sys, 'argv', ['sync.py', 'auto']), \
             patch.object(sync, 'STATE', self.state), patch.object(sync, 'plan', return_value=plan), \
             contextlib.redirect_stdout(lines), contextlib.redirect_stderr(lines):
            sync.main()
        return lines.getvalue()

    def test_check_routes_requires_healthy_live_snapshot(self):
        import contextlib
        with patch.object(sync.sys, 'argv', ['sync.py', '--check-routes', 'en0']), \
             patch.object(sync, 'STATE', self.state), patch.object(sync, 'plan', return_value=('en0', OLD[0], [IP], None)), \
             contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(ValueError):
                sync.main()
            self.table[IP] = (*OLD, 'UGHS')
            sync.main()
            self.assertFalse(self.state.exists())
            self.assertFalse(self.mutations)

    def test_preview_counts_only_owned_repairs_and_never_writes(self):
        self.apply({IP: OLD})
        self.table['9.9.9.9'] = (*OLD, 'UGHS')
        self.source = dict.fromkeys(self.table, PREVIOUS)
        journal = self.state / 'owned.json'
        original = journal.read_bytes()
        result = self.preview()
        self.assertIn('stale-owned=1', result)
        self.assertIn('stale-unmanaged=1', result)
        self.scoped[IP] = OLD
        self.assertIn('stale-owned=1', self.preview())
        self.boot = 'bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee'
        self.scoped.clear()
        self.assertIn('stale-unmanaged=2', self.preview())
        self.assertEqual(original, journal.read_bytes())
        self.assertEqual(len(self.mutations), 1)

    def test_preview_unreadable_or_absent_journal(self):
        self.table[IP] = (*OLD, 'UGHS')
        self.source[IP] = PREVIOUS
        self.assertIn('stale-unmanaged=1', self.preview())
        self.assertFalse(self.state.exists())
        with patch.object(sync, 'route_journal', side_effect=PermissionError('denied')):
            self.assertIn('stale-unverified=1', self.preview())
        with patch.object(sync, 'interface_address', return_value=None):
            self.assertIn('unknown=1', self.preview())
        self.assertFalse(self.mutations)

    def test_preview_only_checks_routes_with_the_planned_pair(self):
        self.source[IP] = PREVIOUS
        self.table[IP] = (*OLD, 'UGHS')
        self.table['9.9.9.9'] = (*NEW, 'UGHS')
        self.assertIn('other-path=1', self.preview())
        sync.route_source.assert_called_once_with(IP)

    def test_interface_address_is_read_from_ifconfig_for_the_gateway_subnet(self):
        text = ('en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n'
                '\tether 02:00:00:00:00:00\n'
                '\tinet6 fe80::10ce:658d:40e2:c3a4%en0 prefixlen 64 secured scopeid 0xf\n'
                '\tinet 192.168.1.2 netmask 0xffffff00 broadcast 192.168.1.255\n'
                '\tinet 10.1.2.3 netmask 0xfffffe00 broadcast 10.1.3.255\n'
                '\tstatus: active\n')
        with patch.object(sync, 'output', return_value=text), \
             patch.object(sync, 'interface_address', self.real_interface_address):
            self.assertEqual(sync.interface_address('en0', '192.168.1.1'), '192.168.1.2')
            self.assertEqual(sync.interface_address('en0', '10.1.2.99'), '10.1.2.3')
            self.assertIsNone(sync.interface_address('en0', '172.16.0.1'))
            with patch.object(sync, 'route_source', return_value=PREVIOUS):
                self.assertTrue(sync.source_is_stale(IP, OLD, {}))  # argument order matters
            self.assertFalse(sync.source_is_stale(IP, OLD, {}))
            with patch.object(sync, 'output', return_value=text.replace(
                    '\tstatus', '\tinet 192.168.1.3 netmask 0xffffff00 broadcast 192.168.1.255\n\tstatus')):
                self.assertIsNone(sync.interface_address('en0', '192.168.1.1'))  # ambiguous

    def test_failed_repair_restores_owned_route_without_touching_scoped_neighbor(self):
        self.apply({IP: OLD, '9.9.9.9': OLD})
        self.source[IP] = PREVIOUS
        self.scoped['9.9.9.9'] = OLD
        refused = []
        def race(*args):
            if args[:5] == ('/sbin/route', '-n', 'add', '-host', IP) and not refused:
                refused.append(1)
                return f'add host {IP}: gateway {OLD[0]}: File exists\n'
            return self.command(*args)
        with patch.object(sync, 'output', side_effect=race):
            with self.assertRaisesRegex(ValueError, 'not confirmed'):
                self.apply({IP: OLD, '9.9.9.9': OLD})
        self.assertEqual(self.mutations[2:], [('delete', IP, *OLD), ('add', IP, *OLD)])
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS'), '9.9.9.9': (*OLD, 'UGHS')})
        self.apply({})
        self.assertNotIn(IP, self.table)
        self.assertFalse(self.scoped)  # the healthy neighbor left together with its own copy

    def test_individual_approval_is_rechecked_and_not_reused(self):
        other = '9.9.9.9'
        self.table = {ip: (*OLD, 'UGHS') for ip in (IP, other)}
        self.source = dict.fromkeys(self.table, PREVIOUS)
        def approve(ip, pair):
            if ip == IP:
                self.source.pop(ip)  # recovered during the prompt
                return True
            return False
        with sync.route_journal(self.state) as journal:
            sync.reconcile(journal, dict.fromkeys(self.table, OLD), confirm=approve)
            self.assertFalse(self.mutations)
            sync.reconcile(journal, dict.fromkeys(self.table, OLD), confirm=lambda ip, pair: ip == other)
            self.assertEqual(journal.owned, {other: OLD})

    def test_default_preserves_stale_unmanaged_even_on_cleanup(self):
        self.table[IP] = (*OLD, 'UGHS')
        self.source[IP] = PREVIOUS
        self.apply({IP: OLD})
        self.apply({})
        self.assertFalse(self.mutations)
        self.assertIn(IP, self.table)

    def test_owned_scope_gateway_switch_and_preview(self):
        self.apply({IP: OLD})
        self.scoped[IP] = OLD
        self.assertIn('healthy=1', self.preview())
        self.apply({IP: NEW})
        self.assertEqual(self.table, {IP: (*NEW, 'UGHS')})
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, {IP: NEW})

    def test_multiple_scopes_block_writes_in_both_orders(self):
        self.apply({IP: OLD})
        self.mutations.clear()
        for pairs in ((OLD, NEW), (NEW, OLD)):
            rows = ''.join(f'{IP} {gw} UGHSI {dev}\n' for gw, dev in pairs)
            def snapshot(*args):
                if args[0] == '/usr/sbin/netstat':
                    return self.command(*args) + rows
                return self.command(*args)
            with patch.object(sync, 'output', side_effect=snapshot) as cmd:
                self.apply({IP: NEW})
                self.assertFalse(any(c.args[0] == '/sbin/route' for c in cmd.call_args_list))

    def test_stale_unmanaged_route_with_our_pair_is_adopted(self):
        self.table[IP] = (*OLD, 'UGHS')  # e.g. left by a previous version without a journal
        self.source[IP] = PREVIOUS
        self.apply({IP: OLD}, adopt=True)
        self.assertEqual(self.mutations, [('delete', IP, *OLD), ('add', IP, *OLD)])
        self.apply({})  # owned now: cleanup removes it
        self.assertEqual(self.mutations[-1], ('delete', IP, *OLD))
        self.assertFalse(self.table)

    def test_healthy_unmanaged_route_is_not_adopted(self):
        self.table[IP] = (*OLD, 'UGHS')
        self.apply({IP: OLD}, adopt=True)
        self.apply({})
        self.assertFalse(self.mutations)
        self.assertIn(IP, self.table)

    def test_stale_unmanaged_route_with_another_pair_is_untouched(self):
        self.table[IP] = (*NEW, 'UGHS')
        self.source[IP] = PREVIOUS
        self.apply({IP: OLD}, adopt=True)
        self.apply({})
        self.assertFalse(self.mutations)
        self.assertEqual(self.table, {IP: (*NEW, 'UGHS')})

    def test_unverifiable_source_does_not_adopt(self):
        self.table[IP] = (*OLD, 'UGHS')
        self.source[IP] = PREVIOUS
        with patch.object(sync, 'interface_address', return_value=None):
            self.apply({IP: OLD}, adopt=True)
        self.assertFalse(self.mutations)
        self.assertIn(IP, self.table)

    def test_matching_successor_before_add_not_adopted(self):
        def race(*args):
            result = self.command(*args)
            if args[0] == '/usr/sbin/netstat':
                self.table[IP] = (*OLD, 'UGHS')
            return result
        with patch.object(sync, 'output', side_effect=race):
            self.apply({IP: OLD})
        self.apply({})
        self.assertFalse(self.mutations)
        self.assertIn(IP, self.table)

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

    def test_apply_requires_confirmed_absence_of_legacy_daemon(self):
        import contextlib
        errors = io.StringIO()
        with patch.object(sync.sys, 'argv', ['sync.py', '--apply']), \
             patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid', return_value=0), \
             patch.object(os.path, 'lexists', return_value=False), patch.object(sync.subprocess, 'run') as launch, \
             patch.object(sync, 'route_journal') as journal, patch.object(sync, 'plan', return_value=(OLD[1], OLD[0], [IP], None)), \
             patch.object(sync, 'reconcile') as reconcile, contextlib.redirect_stderr(errors):
            for rc in (0, 5):
                launch.return_value.returncode = rc
                with self.assertRaises(SystemExit, msg=f'launchctl status {rc}') as stopped:
                    sync.main()
                self.assertEqual(stopped.exception.code, 2)
                journal.assert_not_called()
                reconcile.assert_not_called()
            self.assertIn('launchctl', errors.getvalue())
            launch.return_value.returncode = 113
            sync.main()
            reconcile.assert_called_once()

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

    # --- hardening after the v1.1.0 review ---

    def test_matching_kernel_twin_after_add_is_not_a_conflicting_successor(self):
        # The kernel creates the interface-bound copy on the next bound lookup,
        # which may precede our post-add netstat; it carries our exact pair.
        self.twin_after_add = True
        self.apply({IP: OLD})
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, {IP: OLD})
        self.scoped.clear()
        self.apply({})
        self.assertFalse(self.table)

    def test_foreign_tuple_after_add_fails_without_adopting_or_deleting_it(self):
        self.foreign_after_add = True
        with self.assertRaisesRegex(ValueError, 'postcondition failed'):
            self.apply({IP: OLD})
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, {})
        self.assertEqual(self.table, {IP: (*NEW, 'UGHS')})  # the foreign route is left alone

    def test_ambiguous_row_keeps_ownership_and_defers_writes(self):
        self.apply({IP: OLD})
        self.transient = True  # dynamic duplicate (5 columns, W flag) for our owned route
        self.apply({IP: OLD})
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, {IP: OLD})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])
        self.transient = False
        self.apply({})
        self.assertFalse(self.table)

    def test_cleanup_refuses_to_leave_an_ambiguous_owned_route_silently(self):
        self.apply({IP: OLD})
        self.transient = True
        with self.assertRaisesRegex(ValueError, 'ambiguous route'):
            self.apply({})
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, {IP: OLD})
        self.transient = False
        self.apply({})
        self.assertFalse(self.table)

    def test_adopt_stale_requires_apply(self):
        import contextlib
        errors = io.StringIO()
        with patch.object(sync.sys, 'argv', ['sync.py', '--adopt-stale', 'auto']), \
             patch.object(sync, 'STATE', self.state), contextlib.redirect_stderr(errors):
            with self.assertRaises(SystemExit) as stopped:
                sync.main()
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn('--adopt-stale requires --apply', errors.getvalue())
        self.assertFalse(self.state.exists())

    def _pf_main(self, plan, reconcile):
        import contextlib
        from unittest.mock import mock_open
        helper = '/Library/PrivilegedHelperTools/local.tailnet-kit.relays.py'
        job = {'ProgramArguments': ['/usr/bin/python3', '-I', helper, '--apply', 'auto', '--pf', 'utun5']}
        calls = []
        with patch.object(sync.sys, 'argv', ['sync.py', '--apply', 'auto', '--pf', 'utun5']), \
             patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid', return_value=0), \
             patch.object(sync, '__file__', helper), patch.object(sync, 'ANCHOR', 'local.tailnet-kit.relays'), \
             patch.object(os.path, 'lexists', return_value=False), patch.object(sync.subprocess, 'run') as launch, \
             patch.object(sync, 'route_journal'), patch.object(sync, 'pf_ready'), \
             patch.object(sync, 'plan', plan), patch.object(sync, 'reconcile', reconcile), \
             patch.object(sync, 'pf_load', side_effect=lambda rules, check=False: calls.append(rules)), \
             patch.object(sync.plistlib, 'load', return_value=job), patch('builtins.open', mock_open()), \
             contextlib.redirect_stderr(io.StringIO()):
            launch.return_value.returncode = 113
            with self.assertRaises(ValueError):
                sync.main()
        return calls

    def test_pf_anchor_is_not_withdrawn_when_this_run_never_loaded(self):
        calls = self._pf_main(plan=MagicMock(side_effect=ValueError('cli timeout')), reconcile=MagicMock())
        self.assertEqual(calls, [])  # the previous run's rules and routes stay consistent

    def test_pf_anchor_is_withdrawn_after_this_run_loaded_and_failed(self):
        def failing_reconcile(journal, desired, finish=None, **kw):
            finish()  # rules were loaded in this run
            raise ValueError('route add postcondition failed')
        calls = self._pf_main(plan=MagicMock(return_value=('en0', OLD[0], [IP], 'anchor "x" {\n}\n')),
                              reconcile=MagicMock(side_effect=failing_reconcile))
        self.assertEqual(calls[-1], '')

    def test_malformed_derp_map_raises_value_error_not_traceback(self):
        for data in ({'Regions': []}, {'Regions': {'1': {'Nodes': 'x'}}}, {'Regions': {'1': {'Nodes': ['x']}}},
                     {'Regions': {'1': [{'IPv4': '1.1.1.1'}]}}, [], 'x'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                sync.addresses(data)


if __name__ == '__main__':
    unittest.main()
