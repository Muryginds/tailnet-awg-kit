"""Exercise the journal on disk and simulate Darwin's route command boundary."""
import errno
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root for the relay package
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

    def test_blocked_plan_revokes_lost_ownership_before_retry(self):
        root = self.state.parent
        other = '9.9.9.9'
        for cause in ('pending', 'capacity', 'ambiguous', 'scope'):
            for change in ('absent', 'drifted'):
                with self.subTest(cause=cause, change=change):
                    self.state = root / (cause + change)
                    self.table.clear()
                    self.scoped.clear()
                    self.transient = False
                    self.apply({IP: OLD, other: OLD})
                    if cause == 'pending':
                        self.scoped[IP] = NEW
                        self.apply({other: OLD})
                        self.scoped.clear()
                    elif cause == 'capacity':
                        with sync.route_journal(self.state) as journal:
                            journal.pending = {f'8.8.{i // 256}.{i % 256}': OLD for i in range(1024)}
                            self.table.update({ip: (*OLD, 'UGHS') for ip in journal.pending})
                            journal.save()
                    elif cause == 'ambiguous':
                        self.transient = True
                    else:
                        self.scoped[IP] = NEW
                    if change == 'absent':
                        del self.table[other]
                    else:
                        self.table[other] = (*NEW, 'UGHS')
                    self.mutations.clear()
                    with self.assertRaisesRegex(ValueError, 'cleanup blocked|too many unresolved'):
                        self.apply({IP: NEW} if cause == 'capacity' else {})
                    with sync.route_journal(self.state, readonly=True) as journal:
                        self.assertNotIn(other, journal.owned)
                    self.transient = False
                    self.scoped.clear()
                    self.table = {other: (*OLD, 'UGHS')}  # foreign successor
                    self.apply({})
                    self.assertIn(other, self.table)
                    self.assertFalse(self.mutations)

    def test_adoption_reserves_before_delete_even_for_unmanaged_routes(self):
        self.apply({})  # An existing journal can be readable but not writable.
        self.table[IP] = (*OLD, 'UGHS')
        self.source[IP] = PREVIOUS
        for mode in ({'confirm': lambda ip, pair: True}, {'adopt_stale': True}):
            with self.subTest(mode=list(mode)), sync.route_journal(self.state) as journal:
                with patch.object(sync.Journal, 'save', side_effect=OSError('read only')):
                    with self.assertRaises((ValueError, OSError)):
                        sync.reconcile(journal, {IP: OLD}, **mode)
                self.assertEqual(self.mutations, [])
                self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})

    def test_adoption_preserves_reservation_until_replacement_is_verified(self):
        self.apply({})
        self.table[IP] = (*OLD, 'UGHS')
        self.source[IP] = PREVIOUS
        seen = []
        def observe(*args):
            if args[0] == '/sbin/route':
                loaded = sync.Journal(self.state / 'owned.json', None, BOOT)
                loaded.load(readonly=True)
                seen.append((args[2], loaded.owned, loaded.pending))
            return self.command(*args)
        with patch.object(sync, 'output', side_effect=observe):
            self.apply({IP: OLD}, adopt=True)
        self.assertEqual(seen, [(op, {}, {IP: OLD}) for op in ('delete', 'add')])
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertEqual(journal.owned, {IP: OLD})
            self.assertFalse(journal.pending)

    def test_scoped_cleanup_reserves_before_touching_either_route(self):
        self.apply({IP: OLD})
        self.scoped[IP] = OLD
        self.mutations.clear()
        with patch.object(sync.Journal, 'save', side_effect=OSError('read only')):
            with self.assertRaisesRegex(OSError, 'read only'):
                self.apply({})
        self.assertFalse(self.mutations)
        self.assertEqual(self.scoped, {IP: OLD})
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})

    def test_scoped_cleanup_stops_on_lost_parent_even_if_it_returns(self):
        root = self.state.parent
        original = sync.parse_routes
        for step in (2, 3):  # recheck before scoped delete, postcheck afterwards
            for plan in ({}, {IP: OLD}, {IP: NEW}):
                with self.subTest(step=step, plan=plan):
                    self.state = root / f'{step}-{plan.get(IP, (None,))[0]}'
                    self.table.clear()
                    self.scoped.clear()
                    self.apply({IP: OLD})
                    self.mutations.clear()
                    self.scoped[IP] = OLD
                    self.source[IP] = PREVIOUS
                    snapshots = []
                    def race():
                        hosts, scopes = original()
                        snapshots.append(hosts)
                        if len(snapshots) == step:
                            del hosts[IP]  # next read is a matching successor
                        return hosts, scopes
                    with patch.object(sync, 'parse_routes', side_effect=race):
                        with self.assertRaises(ValueError):
                            self.apply(plan)
                    with sync.route_journal(self.state, readonly=True) as journal:
                        self.assertFalse(journal.owned)
                        self.assertEqual(journal.pending, {IP: OLD})
                    with self.assertRaisesRegex(ValueError, 'manual inspection'):
                        self.apply({})
                    expected = [] if step == 2 else [('delete', IP, *OLD, 'scoped')]
                    self.assertEqual(self.mutations, expected)

    def test_retirement_at_capacity_with_ambiguous_row(self):
        owned = {f'8.8.{i // 256}.{i % 256}': OLD for i in range(1024)}
        with sync.route_journal(self.state) as journal:
            journal.owned = owned
            journal.save()
        self.table = {ip: (*OLD, 'UGHS') for ip in owned}
        retired = '8.8.0.1'
        self.table[retired] = (*OLD, 'UGHW')
        desired = owned.copy()
        del desired[retired]
        desired[IP] = OLD
        self.apply(desired)
        self.apply(desired)  # real loader must accept the new journal
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, desired)
        self.assertEqual(self.mutations, [('add', IP, *OLD)])
        self.assertIn(retired, self.table)

    def test_refuse_unreadable_journal_before_replace(self):
        self.apply({IP: OLD})
        with sync.route_journal(self.state) as journal:
            journal.owned = {f'8.8.{i // 256}.{i % 256}': OLD for i in range(1025)}
            with self.assertRaisesRegex(ValueError, 'invalid route list'):
                journal.save()
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, {IP: OLD})

    def test_rollback_drops_verified_twin_first(self):
        self.twin_after_add = True
        with self.assertRaisesRegex(ValueError, 'PF failed'):
            self.apply({IP: OLD}, MagicMock(side_effect=ValueError('PF failed')))
        self.assertEqual(self.mutations, [('add', IP, *OLD), ('delete', IP, *OLD, 'scoped'),
                                          ('delete', IP, *OLD)])
        self.apply({})
        self.assertFalse(self.table or self.scoped)

    def test_rollback_remembers_parent_lost_while_undoing_another_add(self):
        other = '9.9.9.9'
        def fail():
            del self.table[IP]
            raise ValueError('PF failed')
        def successor(*args):
            reply = self.command(*args)
            if args[:5] == ('/sbin/route', '-n', 'delete', '-host', other):
                self.table[IP] = (*OLD, 'UGHS')
                self.scoped[IP] = OLD
            return reply
        with patch.object(sync, 'output', side_effect=successor):
            with self.assertRaises(ValueError):
                self.apply({IP: OLD, other: OLD}, fail)
        self.assertEqual(self.mutations, [('add', IP, *OLD), ('add', other, *OLD), ('delete', other, *OLD)])
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertFalse(journal.owned)
        self.apply({})
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})
        self.assertEqual(self.scoped, {IP: OLD})

    def test_cleanup_snapshots_revoke_neighbor_without_readoption(self):
        other = '9.9.9.9'
        root = self.state.parent
        original = sync.parse_routes
        # Scoped recheck, scoped postcheck, unscoped guard and delete postcheck.
        for step in (2, 3, 4, 5):
            for plan in ({}, {IP: OLD}):
                with self.subTest(step=step, plan=plan):
                    self.state = root / f'{step}-{bool(plan)}'
                    self.table.clear()
                    self.apply({other: OLD, IP: OLD})
                    self.mutations.clear()
                    self.scoped[other] = OLD
                    self.source[IP] = PREVIOUS
                    def race():
                        hosts, scopes = original()
                        if reads.call_count == step:
                            if step % 2:
                                hosts[IP] = NEW
                            else:
                                del hosts[IP]
                        return hosts, scopes
                    with patch.object(sync, 'parse_routes', side_effect=race) as reads:
                        self.apply(plan, adopt=bool(plan))
                    with sync.route_journal(self.state, readonly=True) as journal:
                        self.assertFalse(journal.owned or journal.pending)
                    self.apply({})
                    self.assertEqual(self.mutations, [('delete', other, *OLD, 'scoped'), ('delete', other, *OLD)])
                    self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})

    def test_recheck_after_publishing_neighbor_loss_before_delete(self):
        other = '9.9.9.9'
        self.apply({IP: OLD, other: OLD})
        self.mutations.clear()
        save = sync.Journal.save
        def race(journal):
            save(journal)
            if IP in journal.pending:
                if other in journal.owned:
                    self.table.pop(other, None)
                else:
                    self.scoped[IP] = NEW  # conflict during the second save
        with patch.object(sync.Journal, 'save', race):
            with self.assertRaises(ValueError):
                self.apply({})
        self.assertFalse(self.mutations)
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertFalse(journal.owned)
            self.assertEqual(journal.pending, {IP: OLD})

    def test_ambiguous_neighbor_snapshot_does_not_revoke_ownership(self):
        other = '9.9.9.9'
        self.apply({other: OLD, IP: OLD})
        original = sync.parse_routes
        def race():
            hosts, scopes = original()
            if reads.call_count == 2:
                hosts[IP] = sync.CONFLICT
            return hosts, scopes
        with patch.object(sync, 'parse_routes', side_effect=race) as reads:
            self.apply({IP: OLD})
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertEqual(journal.owned, {IP: OLD})

    def test_rollback_stops_at_first_lost_parent_even_if_tuple_returns(self):
        original = sync.parse_routes
        root = self.state.parent
        # First rollback snapshot, scoped recheck, and scoped postcheck.
        for step, replacement in ((1, None), (1, NEW), (2, None), (3, NEW)):
            with self.subTest(step=step, replacement=replacement):
                self.state = root / f'case-{step}-{replacement is None}'
                self.table.clear()
                self.scoped.clear()
                self.mutations.clear()
                self.twin_after_add = step > 1
                snapshots = []
                finish = MagicMock(side_effect=ValueError('PF failed'))
                def race():
                    hosts, scopes = original()
                    if finish.called:
                        snapshots.append(hosts)
                        if len(snapshots) == step:
                            if replacement is None:
                                del hosts[IP]
                            else:
                                hosts[IP] = replacement
                    return hosts, scopes  # every subsequent snapshot matches again
                with patch.object(sync, 'parse_routes', side_effect=race):
                    with self.assertRaisesRegex(ValueError, 'rollback incomplete'):
                        self.apply({IP: OLD}, finish)
                self.assertEqual(len(snapshots), step)
                with sync.route_journal(self.state, readonly=True) as journal:
                    self.assertFalse(journal.owned)
                    self.assertEqual(journal.pending, {IP: OLD})
                self.scoped.clear()
                with self.assertRaisesRegex(ValueError, 'manual inspection'):
                    self.apply({})
                expected = [('add', IP, *OLD)]
                if step == 3:
                    expected.append(('delete', IP, *OLD, 'scoped'))
                self.assertEqual(self.mutations, expected)

    def test_retired_conflict_requires_inspection_not_deletion(self):
        self.apply({IP: OLD})
        self.scoped[IP] = NEW
        self.apply({'9.9.9.9': OLD})
        self.scoped.clear()
        with self.assertRaisesRegex(ValueError, 'manual inspection'):
            self.apply({})
        self.assertIn(IP, self.table)
        del self.table[IP]  # externally resolved
        self.apply({})
        self.assertFalse(self.table)

    def test_late_ambiguity_never_authorizes_a_second_delete(self):
        self.apply({IP: OLD})
        original = sync.parse_routes
        def changed():
            self.transient = True
            return original()
        with patch.object(sync, 'parse_routes', side_effect=[original(), changed()]):
            with self.assertRaisesRegex(ValueError, 'cleanup interrupted'):
                self.apply({})
        self.transient = False
        with self.assertRaisesRegex(ValueError, 'manual inspection'):
            self.apply({})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])
        self.table.clear()
        self.apply({})

    def test_delete_postcheck_keeps_inspection_notice(self):
        self.apply({IP: OLD})
        def successor(*args):
            response = self.command(*args)
            if args[0] == '/sbin/route':
                self.table[IP] = (*OLD, 'UGHS')
            return response
        with patch.object(sync, 'output', side_effect=successor):
            with self.assertRaisesRegex(ValueError, 'postcondition'):
                self.apply({})
        with self.assertRaisesRegex(ValueError, 'manual inspection'):
            self.apply({})
        self.assertIn(IP, self.table)
        self.assertEqual(len(self.mutations), 2)

    def test_rollback_refuses_foreign_scope_and_adoption(self):
        def fail():
            self.scoped[IP] = NEW
            raise ValueError('PF failed')
        with self.assertRaisesRegex(ValueError, 'rollback incomplete'):
            self.apply({IP: OLD}, fail)
        self.assertEqual(self.scoped, {IP: NEW})
        self.scoped.clear()
        self.source[IP] = PREVIOUS
        self.apply({IP: OLD}, adopt=True)
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertFalse(journal.owned)
            self.assertEqual(journal.pending, {IP: OLD})
        with self.assertRaisesRegex(ValueError, 'manual inspection'):
            self.apply({})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])
        self.boot = 'bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee'
        self.apply({})
        self.assertIn(IP, self.table)

    def test_reserve_inspection_slot_before_touching_scoped_copy(self):
        self.apply({IP: OLD})
        self.scoped[IP] = OLD
        with sync.route_journal(self.state) as journal:
            journal.pending = {f'8.8.{i // 256}.{i % 256}': OLD for i in range(1024)}
            self.table.update({ip: (*OLD, 'UGHS') for ip in journal.pending})
            journal.save()
        with self.assertRaisesRegex(ValueError, 'too many unresolved'):
            self.apply({IP: NEW})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])
        with sync.route_journal(self.state) as journal:
            self.assertEqual(journal.owned, {IP: OLD})
            self.assertEqual(len(journal.pending), 1024)

    def test_rollback_checks_remaining_capacity_before_dropping_twin(self):
        pending = {f'8.8.{i // 256}.{i % 256}': OLD for i in range(1023)}
        self.table = {ip: (*OLD, 'UGHS') for ip in pending}
        with sync.route_journal(self.state) as journal:
            journal.pending = pending
            journal.save()
        other = '9.9.9.9'
        self.twin_after_add = True
        def fail():
            self.scoped[other] = NEW  # first rollback consumes the last slot
            raise ValueError('PF failed')
        with self.assertRaisesRegex(ValueError, 'rollback incomplete.*too many unresolved'):
            self.apply({IP: OLD, other: OLD}, fail)
        self.assertEqual(self.mutations, [('add', IP, *OLD), ('add', other, *OLD)])
        self.assertEqual(self.scoped, {IP: OLD, other: NEW})
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertEqual(journal.owned, {IP: OLD})
            self.assertEqual(journal.pending, {**pending, other: OLD})

    def test_rollback_never_adds_an_unjournalable_parent(self):
        owned = {f'8.8.{i // 256}.{i % 256}': OLD for i in range(1024)}
        with sync.route_journal(self.state) as journal:
            journal.owned = owned
            journal.save()
        self.table = {ip: (*OLD, 'UGHS') for ip in owned}
        self.table[IP] = (*OLD, 'UGHS')
        self.source[IP] = PREVIOUS
        desired = owned.copy()
        del desired['8.8.0.1']
        desired[IP] = OLD
        with self.assertRaisesRegex(ValueError, 'rollback incomplete.*no journal capacity'):
            self.apply(desired, MagicMock(side_effect=ValueError('failed')), adopt=True)
        with sync.route_journal(self.state) as journal:
            self.assertEqual(set(self.table), set(journal.owned))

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
        with self.assertRaisesRegex(ValueError, 'manual inspection'):
            self.apply({})  # ownership was released; never delete the lookalike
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

    def test_pending_is_separate_from_health_and_unknown_when_unreadable(self):
        import contextlib
        self.assertIn('pending=0', self.preview().splitlines())
        self.assertFalse(self.state.exists())
        self.table[IP] = (*OLD, 'UGHS')
        with sync.route_journal(self.state) as journal:
            journal.pending = {IP: OLD, '1.1.1.1': OLD}  # also count retired notices
            journal.save()
        before = journal.path.read_bytes()
        self.assertIn('pending=2', self.preview().splitlines())
        with patch.object(sync.sys, 'argv', ['sync.py', '--check-routes']), \
             patch.object(sync, 'STATE', self.state), patch.object(sync, 'plan', return_value=('en0', OLD[0], [IP], None)), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            sync.main()
        self.assertIn('pending=2', out.getvalue().splitlines())
        self.assertIn('healthy=1 ', out.getvalue())
        with patch.object(sync, 'route_journal', side_effect=PermissionError('private')):
            self.assertIn('pending=unknown', self.preview().splitlines())
        self.assertEqual(journal.path.read_bytes(), before)
        self.assertFalse(self.mutations)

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
        with self.assertRaisesRegex(ValueError, 'manual inspection'):
            self.apply({})
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertFalse(journal.owned)
            self.assertEqual(journal.pending, {IP: OLD})
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})
        del self.table[IP]  # externally resolved
        self.apply({})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])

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

    def test_failed_owned_save_keeps_notice_if_rollback_cannot_delete(self):
        save = sync.Journal.save
        root = self.state.parent
        for failure in ('delete', 'guard', 'all writes', 'none'):
            with self.subTest(failure=failure):
                self.state = root / failure
                self.table.clear()
                self.scoped.clear()
                self.mutations.clear()
                def disk_full(journal):
                    if IP in journal.owned or (failure == 'all writes' and IP in self.table):
                        if failure == 'guard':
                            self.scoped[IP] = NEW
                        raise OSError('disk full')
                    save(journal)
                def command(*args):
                    if failure == 'delete' and args[:3] == ('/sbin/route', '-n', 'delete'):
                        return 'delete refused\n'
                    return self.command(*args)
                with patch.object(sync.Journal, 'save', disk_full), patch.object(sync, 'output', side_effect=command):
                    if failure == 'none':
                        with self.assertRaisesRegex(OSError, 'disk full'):
                            self.apply({IP: OLD})
                        self.assertEqual(self.mutations, [('add', IP, *OLD), ('delete', IP, *OLD)])
                        self.apply({})
                        continue
                    with self.assertRaisesRegex(ValueError, 'rollback incomplete'):
                        self.apply({IP: OLD})
                self.scoped.clear()
                with self.assertRaisesRegex(ValueError, 'manual inspection'):
                    self.apply({})
                with sync.route_journal(self.state, readonly=True) as journal:
                    self.assertFalse(journal.owned)
                    self.assertEqual(journal.pending, {IP: OLD})
                self.assertEqual(self.mutations, [('add', IP, *OLD)])
                self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})

    def test_failed_inspection_reservation_never_issues_add(self):
        self.apply({})
        with patch.object(sync.Journal, 'save', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                self.apply({IP: OLD})
        self.assertFalse(self.mutations)
        self.apply({})

    def test_failed_adoption_reservation_does_not_leak_into_rollback(self):
        other = '9.9.9.9'
        self.table[other] = (*OLD, 'UGHS')
        self.source[other] = PREVIOUS
        save = sync.Journal.save
        failed = False
        def fail_once(journal):
            nonlocal failed
            if other in journal.pending and not failed:
                failed = True
                raise OSError('disk full')
            save(journal)
        with patch.object(sync.Journal, 'save', fail_once):
            with self.assertRaisesRegex(OSError, 'disk full'):
                self.apply({IP: OLD, other: OLD}, adopt=True)
        self.assertEqual(self.mutations, [('add', IP, *OLD), ('delete', IP, *OLD)])
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertFalse(journal.owned)
            self.assertEqual(journal.pending, {})
        self.apply({})
        self.assertEqual(self.table, {other: (*OLD, 'UGHS')})

    def test_failed_rollback_reservation_preserves_unpublished_add_notice(self):
        other = '9.9.9.9'
        save = sync.Journal.save
        failures = []
        def fail_twice(journal):
            if other in self.table and len(failures) < 2:
                failures.append(other in journal.pending)
                raise OSError('disk full')
            save(journal)
        with patch.object(sync.Journal, 'save', fail_twice):
            with self.assertRaisesRegex(ValueError, 'rollback incomplete'):
                self.apply({IP: OLD, other: OLD})
        self.assertEqual(failures, [False, True])  # ownership save, then rollback reservation
        self.assertEqual(self.mutations, [('add', IP, *OLD), ('add', other, *OLD), ('delete', IP, *OLD)])
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertFalse(journal.owned)
            self.assertEqual(journal.pending, {other: OLD})

    def test_failed_cleanup_reservation_respects_replace_boundary(self):
        other = '9.9.9.9'
        root = self.state.parent
        fsync = os.fsync
        for published in (False, True):
            with self.subTest(published=published):
                self.state = root / str(published)
                self.table.clear()
                self.apply({IP: OLD, other: OLD})
                self.mutations.clear()
                failed = False
                def fail_once(fd):
                    nonlocal failed
                    if other in journal.pending and not failed and (fd == journal.directory) == published:
                        failed = True
                        raise OSError('fsync failed')
                    fsync(fd)
                with sync.route_journal(self.state) as journal, patch.object(os, 'fsync', fail_once):
                    with self.assertRaisesRegex(OSError, 'fsync failed'):
                        sync.reconcile(journal, {})
                self.assertEqual(self.mutations, [('delete', IP, *OLD), ('add', IP, *OLD)])
                with sync.route_journal(self.state, readonly=True) as journal:
                    self.assertEqual(journal.owned, {IP: OLD} if published else {IP: OLD, other: OLD})
                    self.assertEqual(journal.pending, {other: OLD} if published else {})

    def test_failed_new_gateway_reservation_does_not_block_restoring_old(self):
        self.apply({IP: OLD})
        save = sync.Journal.save
        def fail_new(journal):
            if journal.pending.get(IP) == NEW:
                raise OSError('disk full')
            save(journal)
        with patch.object(sync.Journal, 'save', fail_new):
            with self.assertRaisesRegex(OSError, 'disk full'):
                self.apply({IP: NEW})
        self.assertEqual(self.mutations, [('add', IP, *OLD), ('delete', IP, *OLD), ('add', IP, *OLD)])
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertEqual(journal.owned, {IP: OLD})
            self.assertFalse(journal.pending)

    def test_gateway_rollback_after_confirmed_new_route_disappears(self):
        root = self.state.parent
        foreign = ('192.168.3.1', 'en2')
        for conflict in ('none', 'parent', 'scoped', 'late scoped'):
            with self.subTest(conflict=conflict):
                self.state = root / conflict
                self.table.clear()
                self.scoped.clear()
                self.apply({IP: OLD})
                self.mutations.clear()
                expected = [('delete', IP, *OLD), ('add', IP, *NEW)]
                def race(*args):
                    reply = self.command(*args)
                    if self.mutations == expected:
                        if args[0] == '/sbin/route':
                            del self.table[IP]  # NEW vanished before the first postcheck
                        elif args[0] == '/usr/sbin/netstat':
                            if conflict == 'parent':
                                self.table[IP] = (*foreign, 'UGHS')
                            elif conflict == 'scoped':
                                self.scoped[IP] = foreign
                    return reply
                save = sync.Journal.save
                def reserve(journal):
                    save(journal)
                    if conflict == 'late scoped' and self.mutations == expected and journal.pending.get(IP) == OLD:
                        self.scoped[IP] = foreign
                error = 'postcondition failed' if conflict == 'none' else 'rollback incomplete'
                with patch.object(sync, 'output', side_effect=race), patch.object(sync.Journal, 'save', reserve):
                    with self.assertRaisesRegex(ValueError, error):
                        self.apply({IP: NEW})
                with sync.route_journal(self.state, readonly=True) as journal:
                    if conflict == 'none':
                        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})
                        self.assertEqual(journal.owned, {IP: OLD})
                        self.assertFalse(journal.pending)
                        expected.append(('add', IP, *OLD))
                    else:
                        self.assertFalse(journal.owned)
                        if conflict != 'late scoped':
                            self.assertEqual(journal.pending, {IP: NEW})
                        self.assertEqual(self.table, {IP: (*foreign, 'UGHS')} if conflict == 'parent' else {})
                        self.assertEqual(self.scoped, {} if conflict == 'parent' else {IP: foreign})
                self.assertEqual(self.mutations, expected)

    def test_unreadable_add_postcheck_never_authorizes_rollback_delete(self):
        original = sync.parse_routes
        def fail_once():
            if self.table and not failed:
                failed.append(IP)
                raise ValueError('unreadable postcheck')
            return original()
        failed = []
        with patch.object(sync, 'parse_routes', side_effect=fail_once):
            with self.assertRaisesRegex(ValueError, 'unreadable postcheck'):
                self.apply({IP: OLD})
        self.assertEqual(self.mutations, [('add', IP, *OLD)])
        with self.assertRaisesRegex(ValueError, 'manual inspection'):
            self.apply({})
        self.assertIn(IP, self.table)

    def test_sigterm_during_stale_probe_stops_before_reservation(self):
        import signal
        probe = sync.source_is_stale

        def interrupt(ip, pair, addresses):
            stale = probe(ip, pair, addresses)
            if stale:
                os.kill(os.getpid(), signal.SIGTERM)
            return stale

        for owned in ({}, {IP: OLD}):
            with self.subTest(owned=owned):
                self.table[IP] = (*OLD, 'UGHS')
                self.source[IP] = PREVIOUS
                self.mutations.clear()
                with sync.route_journal(self.state) as journal:
                    journal.owned = owned.copy()
                    journal.save()
                    with sync.defer_termination() as check_stop, \
                         patch.object(sync, 'source_is_stale', side_effect=interrupt), \
                         patch.object(journal, 'save', wraps=journal.save) as save:
                        with self.assertRaisesRegex(InterruptedError, 'SIGTERM'):
                            sync.reconcile(journal, {IP: OLD}, adopt_stale=not owned, check_stop=check_stop)
                        self.assertFalse(self.mutations)
                        save.assert_not_called()
                with sync.route_journal(self.state, readonly=True) as journal:
                    self.assertEqual(journal.owned, owned)
                    self.assertFalse(journal.pending)

    def test_sigterm_during_adoption_guard_cancels_and_rolls_back_prior_add(self):
        import signal
        other = '9.9.9.9'
        self.table[IP] = (*OLD, 'UGHS')
        self.source[IP] = PREVIOUS
        snapshot = sync.parse_routes

        def interrupt():
            routes = snapshot()
            if IP in journal.pending:
                os.kill(os.getpid(), signal.SIGTERM)
            return routes

        with sync.route_journal(self.state) as journal, sync.defer_termination() as check_stop, \
             patch.object(sync, 'parse_routes', side_effect=interrupt):
            with self.assertRaisesRegex(InterruptedError, 'SIGTERM'):
                sync.reconcile(journal, {other: OLD, IP: OLD}, adopt_stale=True, check_stop=check_stop)
        self.assertEqual(self.mutations, [('add', other, *OLD), ('delete', other, *OLD)])
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS')})
        with sync.route_journal(self.state, readonly=True) as journal:
            self.assertFalse(journal.owned)
            self.assertFalse(journal.pending)

    def test_sigterm_during_mutation_rolls_back_before_next_route(self):
        import contextlib
        import signal
        old_handler = signal.signal(signal.SIGTERM, signal.SIG_IGN)  # safe even without the CLI handler
        self.addCleanup(signal.signal, signal.SIGTERM, old_handler)
        command = sync.route_command

        def interrupt(op, ip, pair):
            command(op, ip, pair)
            # After the kernel change, before registering its inverse. Also
            # deliver TERM during rollback: it must not interrupt the inverse.
            os.kill(os.getpid(), signal.SIGTERM)

        for op, ips in [('add', [IP, '9.9.9.9']), ('delete', ['9.9.9.9'])]:
            with self.subTest(op=op):
                if op == 'delete':
                    self.apply({IP: OLD})
                self.mutations.clear()
                before = self.table.copy()
                with sync.route_journal(self.state) as journal, \
                     patch.object(sync.sys, 'argv', ['sync.py', '--apply']), \
                     patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid', return_value=0), \
                     patch.object(os.path, 'lexists', return_value=False), patch.object(sync.subprocess, 'run') as launch, \
                     patch.object(sync, 'route_journal', return_value=contextlib.nullcontext(journal)), \
                     patch.object(sync, 'plan', return_value=(OLD[1], OLD[0], ips, None)), \
                     patch.object(sync, 'route_command', side_effect=interrupt):
                    launch.return_value.returncode = 113
                    with self.assertRaisesRegex(InterruptedError, 'SIGTERM'):
                        sync.main()
                self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
                self.assertEqual(self.table, before)
                self.assertEqual(self.mutations, [(op, IP, *OLD), ('delete' if op == 'add' else 'add', IP, *OLD)])
                with sync.route_journal(self.state) as journal:
                    self.assertEqual(journal.owned, {ip: OLD for ip in before})
                    self.assertFalse(journal.pending)

    def test_wait_idle_cli_only_takes_privileged_lock(self):
        import contextlib
        with patch.object(sync.sys, 'argv', ['sync.py', '--wait-idle']), \
             patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid') as uid, \
             patch.object(sync, 'STATE', self.state), patch.object(sync, 'route_lock') as lock, \
             patch.object(sync, 'plan', side_effect=AssertionError('unexpected plan')), \
             contextlib.redirect_stderr(io.StringIO()):
            uid.return_value = 501
            with self.assertRaises(SystemExit):
                sync.main()
            lock.assert_not_called()
            uid.return_value = 0
            sync.main()
            lock.assert_called_once_with(self.state, wait=120)
            lock.return_value.__enter__.assert_called_once()
            lock.return_value.__exit__.assert_called_once()
            sync.output.assert_not_called()

    def test_stop_barrier_blocks_new_writer_under_lock_only(self):
        marker = self.state.parent / (sync.ANCHOR + '.manage') / 'stopping'
        marker.parent.mkdir()
        lock = sync.fcntl.flock

        def start_stop(fd, flags):
            lock(fd, flags)
            marker.touch()

        with patch.object(sync.fcntl, 'flock', side_effect=start_stop):
            with self.assertRaisesRegex(ValueError, 'stopping'):
                with sync.route_journal(self.state, applying=True):
                    self.fail('started while stopping')
        self.assertFalse((self.state / 'owned.json').exists())
        self.apply({})  # cleanup remains possible
        marker.unlink()
        with sync.route_journal(self.state, applying=True) as journal:
            sync.reconcile(journal, {IP: OLD})
        self.assertIn(IP, self.table)

    def test_stop_barrier_waits_on_writer_or_times_out_without_loading(self):
        import time
        with sync.route_journal(self.state) as writer:
            before = writer.path.read_bytes()
            with patch.object(time, 'monotonic', side_effect=[0, 61]), \
                 patch.object(sync, 'output', side_effect=AssertionError('unexpected probe')):
                with self.assertRaisesRegex(TimeoutError, 'busy'):
                    with sync.route_lock(self.state, wait=60):
                        self.fail('overlapping locks')
            with patch.object(time, 'sleep', side_effect=lambda _: sync.fcntl.flock(writer.directory, sync.fcntl.LOCK_UN)) as slept:
                with sync.route_lock(self.state, wait=60):
                    slept.assert_called_once()
            self.assertEqual(writer.path.read_bytes(), before)

    def test_delayed_installed_apply_rechecks_job_under_writer_lock(self):
        import contextlib
        from unittest.mock import call
        helper = f'/Library/PrivilegedHelperTools/{sync.ANCHOR}.py'
        plist = self.state.parent / 'job.plist'
        original = sync.route_journal
        uid = os.geteuid()

        @contextlib.contextmanager
        def delayed(*, applying):
            # Removal can finish (including clearing stopping) before we get the lock.
            if change == 'remove':
                plist.unlink()
            elif change == 'replace':
                job['ProgramArguments'].append('--adopt-stale')
                plist.write_bytes(sync.plistlib.dumps(job))
            elif change == 'legacy':
                launch.return_value.returncode = 0
            with patch.object(os, 'geteuid', return_value=uid), original(self.state, applying=applying) as journal:
                yield journal

        for pf in (False, True):
            for change in ('remove', 'replace', 'legacy', 'unchanged', '--migrate', '--adopt-stale'):
                args = ['--apply', 'auto'] + (['--pf', 'utun5'] if pf else [])
                if change == '--adopt-stale':
                    args.append(change)
                job = {'Label': sync.ANCHOR, 'TailnetKitFormat': 1,
                       'ProgramArguments': ['/usr/bin/python3', '-I', helper, *args]}
                plist.write_bytes(sync.plistlib.dumps(job))
                if change == '--migrate':
                    args.append(change)  # foreground only
                self.apply({})
                self.mutations.clear()
                with self.subTest(pf=pf, change=change), patch.object(sync, '__file__', helper), \
                     patch.object(sync.sys, 'argv', [helper, *args]), patch.object(sync.sys, 'platform', 'darwin'), \
                     patch.object(sync.sys.stdin, 'isatty', return_value=True), patch.object(os, 'geteuid', return_value=0), \
                     patch.object(os.path, 'lexists', return_value=False), patch.object(sync.subprocess, 'run') as launch, \
                     patch.object(sync, 'open', create=True, side_effect=lambda path, mode: plist.open(mode)), \
                     patch.object(sync, 'route_journal', delayed), patch.object(sync, 'pf_ready') as ready, \
                     patch.object(sync, 'pf_load') as load, contextlib.redirect_stderr(io.StringIO()), \
                     patch.object(sync, 'plan', return_value=(OLD[1], OLD[0], [IP], 'rules' if pf else None)) as plan:
                    launch.return_value.returncode = 113
                    if change in ('remove', 'replace', 'legacy'):
                        with self.assertRaises((FileNotFoundError, SystemExit)):
                            sync.main()
                        plan.assert_not_called()
                        ready.assert_not_called()
                        load.assert_not_called()
                        self.assertFalse(self.mutations)
                    else:
                        sync.main()
                        self.assertEqual(self.mutations, [('add', IP, *OLD)])
                        self.assertEqual(load.call_args_list, [call('rules', check=True), call('rules')] if pf else [])

    def test_apply_requires_confirmed_absence_of_legacy_daemon(self):
        import contextlib
        errors = io.StringIO()
        with patch.object(sync.sys, 'argv', ['sync.py', '--apply']), \
             patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid', return_value=0), \
             patch.object(os.path, 'lexists', return_value=False), patch.object(sync.subprocess, 'run') as launch, \
             patch.object(sync, 'route_journal') as journal, patch.object(sync, 'plan', return_value=(OLD[1], OLD[0], [IP], None)), \
             patch.object(sync, 'reconcile') as reconcile, contextlib.redirect_stderr(errors):
            journal.return_value.__enter__.return_value.path = self.state / 'owned.json'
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
            journal.assert_called_once_with(applying=True)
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

    def _pf_main(self, plan, reconcile, journal=None, anchor=None, success=False):
        import contextlib
        from unittest.mock import mock_open
        helper = '/Library/PrivilegedHelperTools/local.tailnet-kit.relays.py'
        job = {'ProgramArguments': ['/usr/bin/python3', '-I', helper, '--apply', 'auto', '--pf', 'utun5']}
        calls = []

        def load(rules, check=False):
            calls.append(rules)
            if anchor is not None and not check:
                anchor.append(rules)

        with patch.object(sync.sys, 'argv', ['sync.py', '--apply', 'auto', '--pf', 'utun5']), \
             patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid', return_value=0), \
             patch.object(sync, '__file__', helper), patch.object(sync, 'ANCHOR', 'local.tailnet-kit.relays'), \
             patch.object(os.path, 'lexists', return_value=False), patch.object(sync.subprocess, 'run') as launch, \
             patch.object(sync, 'route_journal') as store, patch.object(sync, 'pf_ready'), \
             patch.object(sync, 'plan', plan), patch.object(sync, 'reconcile', reconcile), \
             patch.object(sync, 'pf_load', side_effect=load), \
             patch.object(sync.plistlib, 'load', return_value=job), patch('builtins.open', mock_open()), \
             contextlib.redirect_stderr(io.StringIO()):
            launch.return_value.returncode = 113
            if journal is None:
                store.return_value.__enter__.return_value.path = self.state / 'owned.json'
            else:
                store.return_value.__enter__.return_value = journal
            with contextlib.nullcontext() if success else self.assertRaises(ValueError):
                sync.main()
        return calls

    def test_pending_pf_target_blocks_rotation_before_any_route_change(self):
        retired, new = '9.9.9.9', '1.1.1.1'
        self.apply({IP: OLD, retired: OLD})
        before = self.table.copy()
        self.mutations.clear()
        with sync.route_journal(self.state) as journal:
            journal.pending[IP] = journal.owned.pop(IP)
            journal.save()
            rules = 'table <ts_derp> const { 8.8.8.8, 1.1.1.1 }\n'
            plan = MagicMock(return_value=(NEW[1], NEW[0], [IP, new], rules))
            previous = 'table <ts_derp> const { 8.8.8.8, 9.9.9.9 }\n'
            anchor = [previous]
            calls = self._pf_main(plan, sync.reconcile, journal, anchor)
            self.assertEqual(calls, [rules])  # dry-run only: previous PF rules remain
            self.assertEqual(anchor, [previous])
            self.assertEqual(self.mutations, [])
            self.assertEqual(self.table, before)
        with sync.route_journal(self.state, readonly=True) as stored:
            self.assertEqual(stored.owned, {retired: OLD})
            self.assertEqual(stored.pending, {IP: OLD})
        del self.table[IP]  # once resolved externally, rotation must work again
        with sync.route_journal(self.state) as journal:
            self._pf_main(plan, sync.reconcile, journal, anchor, success=True)
        self.assertEqual(anchor, [previous, rules])
        self.assertEqual(self.table, {IP: (*NEW, 'UGHS'), new: (*NEW, 'UGHS')})
        with sync.route_journal(self.state, readonly=True) as stored:
            self.assertEqual(stored.owned, {IP: NEW, new: NEW})
            self.assertFalse(stored.pending)

    def test_pending_target_never_commits_pf_rules(self):
        def pending(journal, desired, finish=None, **kw):
            journal.pending = {IP: OLD}
            finish()
        rules = 'anchor "x" {\n}\n'
        calls = self._pf_main(plan=MagicMock(return_value=(NEW[1], NEW[0], [IP], rules)),
                              reconcile=MagicMock(side_effect=pending))
        self.assertEqual(calls, [rules])  # dry-run only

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


    # --- issue #8: bounded retry of a transient failure inside one --apply run ---

    def _retry_main(self, argv, plan, reconcile, check_stop=None, job_args=None, on_sleep=None):
        import contextlib
        from unittest.mock import mock_open
        helper = '/Library/PrivilegedHelperTools/local.tailnet-kit.relays.py'
        job = {'ProgramArguments': ['/usr/bin/python3', '-I', helper] + (job_args if job_args is not None else argv)}
        sleeps = []

        def pause(seconds):
            sleeps.append(seconds)
            if on_sleep:
                on_sleep()

        err = io.StringIO()
        with patch.object(sync.sys, 'argv', ['sync.py'] + argv), \
             patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid', return_value=0), \
             patch.object(sync, '__file__', helper), patch.object(sync, 'ANCHOR', 'local.tailnet-kit.relays'), \
             patch.object(os.path, 'lexists', return_value=False), patch.object(sync.subprocess, 'run') as launch, \
             patch.object(sync, 'route_journal') as store, patch.object(sync, 'plan', plan), patch.object(sync, 'reconcile', reconcile), \
             patch.object(sync.time, 'sleep', side_effect=pause), \
             patch.object(sync.plistlib, 'load', return_value=job), patch('builtins.open', mock_open()), \
             contextlib.redirect_stderr(err):
            launch.return_value.returncode = 113
            store.return_value.__enter__.return_value.path = self.state / 'owned.json'
            failure = None
            try:
                if check_stop is None:
                    sync.main()
                else:
                    with patch.object(sync, 'defer_termination') as defer:
                        defer.return_value.__enter__.return_value = check_stop
                        sync.main()
            except (OSError, ValueError, InterruptedError) as exc:
                failure = exc
        return plan.call_count, sleeps, err.getvalue(), failure

    def test_retry_cannot_turn_an_unconfirmed_delete_into_success(self):
        import contextlib
        import subprocess
        self.apply({IP: OLD})
        self.mutations.clear()
        plan = (NEW[1], NEW[0], [IP], None)
        route_command = sync.route_command
        with sync.route_journal(self.state) as journal, \
             patch.object(sync.sys, 'argv', ['sync.py', '--apply', 'auto', '--retry', '3']), \
             patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid', return_value=0), \
             patch.object(os.path, 'lexists', return_value=False), patch.object(sync.subprocess, 'run') as launch, \
             patch.object(sync, 'route_journal', return_value=contextlib.nullcontext(journal)), \
             patch.object(sync, 'plan', return_value=plan) as plans, patch.object(sync.time, 'sleep') as sleep, \
             patch.object(sync, 'route_command', side_effect=subprocess.TimeoutExpired('route', 30)) as command, \
             contextlib.redirect_stderr(io.StringIO()):
            launch.return_value.returncode = 113
            with self.assertRaises(subprocess.TimeoutExpired):
                sync.main()
            command.assert_called_once_with('delete', IP, OLD)
            plans.assert_called_once()
            sleep.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'manual inspection'):
                sync.main()  # a later invocation must not report this pending destination as repaired
            command.assert_called_once()
            sleep.assert_not_called()
            # One uncertain route must not starve unrelated, healthy relays.
            plans.return_value = (NEW[1], NEW[0], [IP, '9.9.9.9'], None)
            command.side_effect = route_command
            with self.assertRaisesRegex(ValueError, 'manual inspection'):
                sync.main()
        with sync.route_journal(self.state, readonly=True) as stored:
            self.assertEqual(stored.pending, {IP: OLD})
            self.assertEqual(stored.owned, {'9.9.9.9': NEW})
        self.assertEqual(self.table, {IP: (*OLD, 'UGHS'), '9.9.9.9': (*NEW, 'UGHS')})
        self.assertEqual(self.mutations, [('add', '9.9.9.9', *NEW)])

    def test_apply_retries_a_transient_failure_then_succeeds(self):
        plan = MagicMock(side_effect=[ValueError('no logged-in user'), ('en0', OLD[0], [], '')])
        calls, sleeps, err, failure = self._retry_main(['--apply', 'auto', '--retry', '2'], plan, MagicMock())
        self.assertEqual((calls, sleeps, failure), (2, [1] * 20, None))
        self.assertIn('retry 1 of 2', err)

    def test_apply_retry_is_bounded_and_sleeps_between_attempts(self):
        plan = MagicMock(side_effect=OSError('network down'))
        calls, sleeps, err, failure = self._retry_main(['--apply', 'auto', '--retry', '2'], plan, MagicMock())
        self.assertIsInstance(failure, OSError)  # the last failure is reported, not swallowed
        self.assertEqual((calls, sleeps), (3, [1] * 40))

    def test_apply_without_retry_fails_at_once(self):
        plan = MagicMock(side_effect=OSError('network down'))
        calls, sleeps, err, failure = self._retry_main(['--apply', 'auto'], plan, MagicMock())
        self.assertIsInstance(failure, OSError)
        self.assertEqual((calls, sleeps), (1, []))

    def test_retry_ends_when_a_stop_was_requested(self):
        plan = MagicMock(side_effect=[ValueError('no logged-in user'), ('en0', OLD[0], [], '')])
        stop = MagicMock(side_effect=[None, InterruptedError('SIGTERM: stopping route update')])
        calls, sleeps, err, failure = self._retry_main(['--apply', 'auto', '--retry', '3'], plan, MagicMock(), check_stop=stop)
        self.assertIsInstance(failure, InterruptedError)
        self.assertEqual((calls, sleeps), (1, []))

    def test_stop_during_backoff_prevents_next_plan_and_apply(self):
        import signal
        marker = self.state.parent / (sync.ANCHOR + '.manage') / 'stopping'
        marker.parent.mkdir()
        original = signal.signal(signal.SIGTERM, signal.SIG_IGN)
        self.addCleanup(signal.signal, signal.SIGTERM, original)
        for stop in (lambda: os.kill(os.getpid(), signal.SIGTERM), marker.touch):
            with self.subTest(stop=stop):
                plan = MagicMock(side_effect=[ValueError('DHCP'), ('en0', OLD[0], [IP], None)])
                apply = MagicMock()
                calls, sleeps, _, failure = self._retry_main(['--apply', 'auto', '--retry', '3'], plan, apply, on_sleep=stop)
                self.assertIsInstance(failure, InterruptedError)
                self.assertEqual((calls, sum(sleeps)), (1, 1))
                apply.assert_not_called()

    def test_retry_cli_rejects_duplicate_and_noncanonical_counts(self):
        for extra in (['--retry', '03'], ['--retry', '3', '--retry', '2'], ['--retry=+1']):
            plan = MagicMock(return_value=('en0', OLD[0], [], None))
            with self.subTest(extra=extra):
                with self.assertRaises(SystemExit) as stopped:
                    self._retry_main(['--apply', 'auto'] + extra, plan, MagicMock(), job_args=['--apply', 'auto'])
                self.assertEqual(stopped.exception.code, 2)
                plan.assert_not_called()

    def test_retry_flag_rules(self):
        import contextlib
        for argv in (['--apply', 'auto', '--retry', '6'], ['--retry', '1', 'auto'], ['--apply', 'auto', '--retry', '-1']):
            with self.subTest(argv=argv), patch.object(sync.sys, 'argv', ['sync.py'] + argv), \
                 patch.object(sync.sys, 'platform', 'darwin'), patch.object(os, 'geteuid', return_value=0), \
                 contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as stopped:
                    sync.main()
            self.assertEqual(stopped.exception.code, 2)
        plan = MagicMock(return_value=('en0', OLD[0], [], ''))
        self.assertEqual(self._retry_main(['--apply', 'auto', '--retry', '0'], plan, MagicMock(), job_args=['--apply', 'auto'])[:2], (1, []))

    def test_installed_job_rejects_malformed_retry_before_planning(self):
        for extra in (['--retry'], ['--retry', 'oops'], ['--retry', '9'], ['--retry', '-1'],
                      ['--retry', 3], ['--retry', '3', '--retry', '2'], ['--retry', '03']):
            plan = MagicMock(return_value=('en0', OLD[0], [], None))
            with self.subTest(extra=extra):
                with self.assertRaises(SystemExit) as stopped:
                    self._retry_main(['--apply', 'auto'], plan, MagicMock(), job_args=['--apply', 'auto'] + extra)
                self.assertEqual(stopped.exception.code, 2)
                plan.assert_not_called()

    def test_installed_job_may_differ_in_the_retry_flag_only(self):
        # manage.sh applies once before bootstrap without the plist's --retry (found in the local test);
        # retry is a timing knob, so only the applied configuration must match.
        plan = MagicMock(return_value=('en0', OLD[0], [], ''))
        self.assertEqual(self._retry_main(['--apply', 'auto'], plan, MagicMock(), job_args=['--apply', 'auto', '--retry', '3'])[0], 1)
        plan = MagicMock(return_value=('en0', OLD[0], [], ''))
        self.assertEqual(self._retry_main(['--apply', 'auto', '--retry', '3'], plan, MagicMock(), job_args=['--apply', 'auto'])[0], 1)
        plan = MagicMock(return_value=('en0', OLD[0], [], ''))
        with self.assertRaises(SystemExit) as stopped:
            self._retry_main(['--apply', 'auto', '--retry', '3'], plan, MagicMock(), job_args=['--apply', 'auto', '--pf', 'utun9'])
        self.assertEqual(stopped.exception.code, 2)


class ConfirmMigrationLanguage(unittest.TestCase):
    def test_prompt_follows_language(self):
        import builtins
        for lang, needle, absent in (('ru', 'Пересоздать', 'Recreate'), ('en', 'Recreate', 'Пересоздать')):
            with self.subTest(lang=lang):
                seen = {}
                def fake_input(prompt):
                    seen['p'] = prompt
                    return 'y'
                with patch.dict(os.environ, {'KIT_LANG': lang}), patch.object(builtins, 'input', fake_input):
                    ok = sync.confirm_migration('8.8.8.8', ('192.168.1.1', 'en0'))
                self.assertTrue(ok)
                self.assertIn(needle, seen['p'])
                self.assertNotIn(absent, seen['p'])


if __name__ == '__main__':
    unittest.main()
