"""Exercise the installer in a temporary filesystem with simulated launchd."""
import os, subprocess, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
OLD = 'local.tailscale-awg-bypass'
NEW = 'local.tailnet-kit.relays'
class Migration(unittest.TestCase):
    def run_case(self, reply, broken=False, tty=True, active=True, options=(), cmd='install', lang='ru'):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); d=Path(temp.name)
        for p in ('bin','Library/LaunchDaemons','Library/PrivilegedHelperTools','var/run','var/db','var/log'): (d/p).mkdir(parents=True)
        script=(ROOT/'relay/manage.sh').read_text().replace('PATH=/usr/bin:',f'PATH={d}/bin:/usr/bin:')
        for p in ('/Library/','/var/run/','/var/db/','/var/log/'): script=script.replace(p,str(d)+p)
        for p in ('/usr/bin/python3','/usr/libexec/PlistBuddy','/sbin/pfctl'): script=script.replace(p,str(d/'bin'/Path(p).name))
        script=script.replace('[ -t 0 ]','true' if tty else 'false') # opt into simulated interactive input
        (d/'manage.sh').write_text(script)
        for f in ('job.plist','sync.py','events.py'): (d/f).write_bytes((ROOT/'relay'/f).read_bytes())
        cmds={'uname':'printf Darwin','id':'printf 0','install':'shift 6; cp "$1" "$2"','PlistBuddy':f'case "$2" in "Print :Label") printf {OLD};; esac; exit 0','python3':'printf "%s\\n" "$*" >> calls; exit 0','launchctl':'''case "$1" in print) test -f "${2#system/}.active";; bootout) rm "${2#system/}.active";; bootstrap) label=$(basename "$3" .plist); [ "$label:$BROKEN" != "local.tailnet-kit.relays:True" ] && touch "$label.active";; esac'''}
        cmds['launchctl'] = cmds['launchctl'].replace('test -f "${2#system/}.active"',
            'case "$BROKEN:${2#system/}" in print:*|legacy:local.tailscale-awg-bypass) exit 5;; esac; '
            'if [ -f stopped ] && [ "$BROKEN" = unconfirmed ]; then exit 5; fi; '
            'test -f "${2#system/}.active" || exit 113; '
            'if [ "$BROKEN:${2#system/}" = after:local.tailnet-kit.relays ]; then exit 5; fi; '
            'case "$BROKEN" in exit|installed_exit) printf "last exit code = 1\\n";; '
            'late) if [ ! -f waits ] || [ "$(wc -c < waits)" -lt 65 ]; then printf "state = running\\n"; '
            'else printf "last exit code = 0\\n"; fi;; '
            'pending) printf "state = running\\n";; *) printf "last exit code = 0\\n";; esac')
        cmds['launchctl'] = cmds['launchctl'].replace('bootout) rm',
            'bootout) if [ "${2#system/}" = local.tailnet-kit.relays ]; then '
            'if [ -f barrier ] && [ -f var/run/local.tailnet-kit.relays.manage/stopping ]; then touch ordered; fi; '
            'touch stopped; if [ "$BROKEN" = still_running ]; then exit 0; fi; fi; rm')
        cmds['launchctl'] = cmds['launchctl'].replace(
            'bootout) if [ "${2#system/}" = local.tailnet-kit.relays ]; then ',
            'bootout) if [ "${2#system/}" = local.tailscale-awg-bypass ] && [ "$BROKEN" = legacy_stop ]; then exit 5; fi; '
            'if [ "${2#system/}" = local.tailnet-kit.relays ]; then ')
        cmds['pfctl'] = 'if [ "$1" = -sr ]; then printf \'%s\\n\' \'anchor "local.tailnet-kit.relays" all\'; fi'
        if broken == 'observer-edited':
            (d/'events.py').write_bytes(b'# unexpected source\n')
        if broken == 'observer-user':
            cmds['id'] = 'printf 501'
        if broken == 'observer-no-uid':
            cmds['id'] = 'printf 501; exit 1'
        if broken == 'observer-snapshot':
            # Record what the interpreter sees before and after a checkout edit.
            cmds['python3'] = ('test "$1 $2 $4" = "-I -B enable" || exit 8; '
                               'cp "$3" loaded; printf "# checkout changed\\n" >> events.py; '
                               'cp "$3" published; printf "%s" "$3" > invoked; exit 0')
        if broken == 'observer':
            (d/'local.tailnet-kit.events.active').touch()
            cmds['python3'] = 'case "$*" in *events.py*disable*) exit 7;; esac; ' + cmds['python3']
        cmds['sleep'] = 'printf x >> waits'
        cmds['python3'] = cmds['python3'].replace('exit 0',
            'case "$BROKEN:$*" in busy:*--check-routes*|routes:*--check-routes*|cleanup:*--cleanup-owned*|'
            'partial:*--check-routes*|partial:*--cleanup-owned*) exit 1;; esac; exit 0')
        cmds['python3'] = (
            'case "$*" in *--wait-idle*) test -f var/run/local.tailnet-kit.relays.manage/stopping || exit 2; '
            'touch barrier; test "$BROKEN" != busy; exit $?;; esac; ' + cmds['python3'])
        cmds['PlistBuddy'] = ('printf "%s\\n" "$*" >> edits; '
                              'if [ "$2" = "Print :TailnetKitFormat" ]; then printf "${PLIST_FORMAT:-2}"; exit 0; fi; '
                              + cmds['PlistBuddy'])
        for name,body in cmds.items(): path=d/'bin'/name; path.write_text('#!/bin/sh\n'+body+'\n'); path.chmod(0o755)
        old=d/'Library/LaunchDaemons'/(OLD+'.plist'); old.write_text('fixture')
        if active: (d/(OLD+'.active')).touch()
        if broken=='log': script=script.replace('  msg=', '  case "$*" in stopped*|rollback*) return 1;; esac\n  msg='); (d/'manage.sh').write_text(script)
        if cmd == 'remove' or broken in ('installed_exit', 'installed'):
            old.unlink()
            if broken == 'installed': (d/(OLD+'.active')).unlink()
            (d/'Library/LaunchDaemons'/(NEW+'.plist')).write_bytes((d/'job.plist').read_bytes())
            (d/'Library/PrivilegedHelperTools'/(NEW+'.py')).write_bytes((d/'sync.py').read_bytes())
            (d/(NEW+'.active')).touch()
        r=subprocess.run(['sh','manage.sh',cmd,*options],cwd=d,input='' if reply is None else reply+'\n',text=True,capture_output=True,env={**os.environ,'BROKEN':str(broken),'KIT_LANG':lang})
        return d,old,r

    def assert_install_retained(self, d):
        self.assertTrue((d/'Library/LaunchDaemons'/(NEW+'.plist')).is_file())
        self.assertTrue((d/'Library/PrivilegedHelperTools'/(NEW+'.py')).is_file())
        self.assertFalse(any((d/'var/run').iterdir()))

    def test_observer_opt_in_is_serialized_and_off_by_default(self):
        d, _, r = self.run_case('yes')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('events.py enable', (d/'calls').read_text())
        for cmd, op in [('events-on', 'enable'), ('events-off', 'disable')]:
            d, _, r = self.run_case('', 'installed', cmd=cmd)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('events.py ' + op, (d/'calls').read_text())
            self.assertFalse(any((d/'var/run').iterdir()))
            self.assertTrue((d/(NEW+'.active')).exists())

    def test_observer_runs_and_publishes_one_protected_snapshot(self):
        d, _, r = self.run_case('', 'observer-snapshot', cmd='events-on')
        self.assertEqual(r.returncode, 0, r.stderr)
        original = (ROOT/'relay/events.py').read_bytes()
        self.assertNotEqual((d/'events.py').read_bytes(), original)
        self.assertEqual((d/'loaded').read_bytes(), original)
        self.assertTrue((d/'published').read_bytes() == original, 'observer source changed after loading')
        self.assertEqual(Path((d/'invoked').read_text()), d/'var/run'/(NEW+'.manage')/'events.py')
        self.assertFalse(any((d/'var/run').iterdir()))

    def test_observer_mismatch_refused_before_interpreter(self):
        d, _, r = self.run_case('', 'observer-edited', cmd='events-on')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('events.py', r.stderr)
        self.assertFalse((d/'calls').exists())
        self.assertFalse(any((d/'var/run').iterdir()))

    def test_observer_diagnostics_require_confirmed_nonroot_before_python(self):
        for op in ('status', 'observe'):
            for mode in ('observer-edited', 'observer-no-uid', 'observer-user'):
                with self.subTest(op=op, mode=mode):
                    d, _, r = self.run_case('', mode, cmd='events-'+op)
                    self.assertFalse(any((d/'var/run').iterdir()))
                    if mode == 'observer-user':
                        self.assertEqual(r.returncode, 0, r.stderr)
                        self.assertEqual((d/'calls').read_text().splitlines(), ['-I -B events.py '+op+' ru'])
                    else:
                        self.assertFalse((d/'calls').exists(), 'unverified UID reached interpreter')
                        self.assertNotEqual(r.returncode, 0)
                        self.assertIn('sudo', r.stderr)

    def test_refused_observer_stop_keeps_worker_intact(self):
        d, _, r = self.run_case('', 'observer', cmd='remove')
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assert_install_retained(d)
        self.assertTrue((d/(NEW+'.active')).exists())
        self.assertFalse((d/'stopped').exists())

    def test_unknown_status_after_bootstrap_preserves_active_install(self):
        d, old, r = self.run_case('yes', 'after')
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue((d/(NEW+'.active')).exists())
        self.assert_install_retained(d)
        self.assertFalse(old.exists())
        self.assertFalse((d/(OLD+'.active')).exists())
        self.assertTrue(list((d/'var/db').rglob(OLD+'.plist')))
        self.assertNotIn('--cleanup-owned', (d/'calls').read_text())
        self.assertIn('manual recovery required: backup=', r.stderr)

    def test_failed_rollback_never_leaves_two_startup_plists(self):
        d, old, r = self.run_case('yes', 'partial')
        self.assertNotEqual(r.returncode, 0)
        self.assert_install_retained(d)
        self.assertFalse(old.exists())
        self.assertFalse((d/(OLD+'.active')).exists())
        self.assertTrue(list((d/'var/db').rglob(OLD+'.plist')))
        self.assertIn('manual recovery required: backup=', r.stderr)

    def test_unknown_job_status_stops_install_before_replacement(self):
        for broken in ('print', 'legacy'):
            with self.subTest(broken=broken):
                d, old, r = self.run_case('yes', broken)
                self.assertNotEqual(r.returncode, 0)
                self.assertTrue(old.exists())
                self.assertTrue((d/(OLD+'.active')).exists())
                self.assertFalse((d/(NEW+'.active')).exists())
                self.assertFalse(any((d/'var/run').iterdir()))

    def test_remove_preserves_files_on_unknown_status_or_failed_cleanup(self):
        for broken in ('print', 'still_running', 'unconfirmed', 'cleanup'):
            with self.subTest(broken=broken):
                d, _, r = self.run_case('', broken, active=False, cmd='remove')
                self.assertNotEqual(r.returncode, 0)
                self.assert_install_retained(d)
                if broken != 'cleanup':
                    self.assertEqual((d/(NEW+'.active')).exists(), broken != 'unconfirmed')
                    self.assertFalse((d/'calls').exists())
                else:
                    self.assertFalse((d/(NEW+'.active')).exists())
                    self.assertIn('--cleanup-owned', (d/'calls').read_text())

    def test_busy_writer_blocks_remove_and_install_rollback(self):
        for cmd in ('remove', 'install'):
            with self.subTest(cmd=cmd):
                d, old, r = self.run_case('yes', 'busy', active=cmd == 'install', cmd=cmd)
                self.assertNotEqual(r.returncode, 0)
                self.assertTrue((d/'barrier').exists())
                self.assertFalse((d/'stopped').exists())
                self.assertTrue((d/(NEW+'.active')).exists())
                self.assert_install_retained(d)
                self.assertFalse(old.exists())
                self.assertFalse((d/(OLD+'.active')).exists())
                self.assertNotIn('--cleanup-owned', (d/'calls').read_text() if (d/'calls').exists() else '')
                self.assertIn('retry', r.stderr)

    def test_remove_confirmed_stop_cleans_routes_and_files(self):
        d, _, r = self.run_case('', active=False, cmd='remove')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((d/(NEW+'.active')).exists())
        self.assertIn('--cleanup-owned', (d/'calls').read_text())
        self.assertTrue((d/'ordered').exists())
        for folder in ('Library/LaunchDaemons', 'Library/PrivilegedHelperTools', 'var/run'):
            self.assertFalse(any((d/folder).iterdir()))

    def test_transient_existing_failure_suggests_retry_without_removal(self):
        d, _, r = self.run_case('', 'installed_exit', active=False)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn('5 минут', r.stderr)
        self.assert_install_retained(d)
        self.assertTrue((d / (NEW + '.active')).exists())

    def test_service_failure_message_follows_language(self):
        d,_,r=self.run_case('', 'installed_exit', active=False, lang='en')
        self.assertEqual(r.returncode,4,r.stderr)
        self.assertIn('5 minutes', r.stderr)
        self.assertNotIn('5 минут', r.stderr)

    def test_first_result_after_three_retry_delays_is_not_rolled_back(self):
        d, _, r = self.run_case('yes', 'late')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len((d/'waits').read_text()), 65)
        self.assert_install_retained(d)
        self.assertNotIn('--cleanup-owned', (d/'calls').read_text())

    def test_post_install_service_and_route_checks(self):
        for broken in ('pending', 'exit', 'routes'):
            with self.subTest(broken=broken):
                d, old, r = self.run_case('yes', broken)
                self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
                self.assertIn('[FAIL]', r.stderr)
                self.assertNotIn('5 минут', r.stderr)
                if broken == 'pending':
                    self.assertEqual(len((d/'waits').read_text()), 120)
                    self.assertIn('120 с', r.stderr)
                self.assertTrue(old.exists())
                self.assertTrue((d / (OLD + '.active')).exists())
                self.assertFalse((d / (NEW + '.active')).exists())
                self.assertIn('--cleanup-owned', (d / 'calls').read_text())
                self.assertFalse(any((d / 'var/run').iterdir()))

    def test_expert_manager_preview_uses_real_sync_parser(self):
        import runpy
        from unittest.mock import patch
        for pf in ((), ('--pf', 'utun3')):
            with self.subTest(pf=pf):
                d, _, r = self.run_case('yes', options=('en7', *pf, '--adopt-stale'))
                self.assertEqual(r.returncode, 0, r.stderr)
                calls = (d / 'calls').read_text().splitlines()
                previews = [c.split()[2:] for c in calls if c.startswith('-I sync.py ')]
                self.assertEqual(len(previews), 1)
                self.assertIn('--apply ' + ' '.join(('en7', *pf, '--adopt-stale')), '\n'.join(calls))
                main = runpy.run_path(str(d / 'sync.py'))['main']
                seen = []

                def plan(args):
                    seen.append((args.interface, args.pf, args.apply, args.adopt_stale))
                    return 'en7', '192.0.2.1', [], None

                with patch.dict(main.__globals__, plan=plan, preview_sources=lambda *_: {'pending': 0}), \
                        patch('sys.argv', ['sync.py', *previews[0]]), patch('builtins.print'):
                    try:
                        main()
                    except SystemExit as exc:
                        self.fail(f'sync.py rejected manager preview {previews[0]}: {exc.code}')
                self.assertEqual(seen, [('en7', 'utun3' if pf else None, False, False)])

    def test_expert_persisted_and_used_on_first_apply(self):
        d, old, r = self.run_case('yes', options=('en5', '--adopt-stale'))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('--apply en5 --adopt-stale', (d / 'calls').read_text())
        self.assertIn('--check-routes en5', (d / 'calls').read_text())
        self.assertIn('Add :ProgramArguments:5 string --adopt-stale', (d / 'edits').read_text())

    def test_one_time_migration_never_persists(self):
        d, old, r = self.run_case('yes', options=('--migrate',))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('--apply auto --migrate', (d / 'calls').read_text())
        self.assertNotIn('--migrate', (d / 'edits').read_text())
        self.assertNotIn('--adopt-stale', (d / 'edits').read_text())
        for options in (('--adopt-stale', '--migrate'), ('--migrate', '--adopt-stale')):
            d, old, r = self.run_case('yes', options=options)
            self.assertNotEqual(r.returncode, 0)
            self.assertTrue(old.exists())

    def test_migrate_on_existing_install_fails_loudly(self):
        # The one-time migration only exists on a fresh install; an identical
        # installation must not report success without having migrated.
        d, old, r = self.run_case('yes', 'installed', options=('--migrate',))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('--migrate', r.stderr)
        self.assertIn('remove', r.stderr)
        calls = d / 'calls'
        self.assertNotIn('--migrate', calls.read_text() if calls.exists() else '')

    def test_rollback_audit_only_when_legacy_was_actively_removed(self):
        # If stopping the legacy job fails, nothing was removed and the log
        # must not claim that a rollback restored anything.
        d, old, r = self.run_case('yes', 'legacy_stop')
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(old.exists())
        log = d / 'var/log/local.tailnet-kit.install.log'
        text = log.read_text() if log.exists() else ''
        self.assertNotIn('rollback: restoring', text)
        self.assertNotIn('rollback: restored', text)
        self.assertIn('Cannot confirm stop', r.stderr)

    def test_log_failure(self):
        d,old,r=self.run_case('yes','log'); self.assertNotEqual(r.returncode,0); self.assertTrue((d/(OLD+'.active')).exists()); self.assertTrue(old.exists()); self.assertFalse(any((d/'var/run').iterdir()))
    def test_no_terminal(self):
        d,old,r=self.run_case('yes',tty=False); self.assertNotEqual(r.returncode,0); self.assertTrue(old.exists()); self.assertTrue((d/(OLD+'.active')).exists())
    def test_unloaded(self):
        d,old,r=self.run_case('yes',True,active=False); self.assertTrue(old.exists()); self.assertFalse((d/(OLD+'.active')).exists()); self.assertFalse((d/'Library/LaunchDaemons'/(NEW+'.plist')).exists()); self.assertFalse(any((d/'Library/PrivilegedHelperTools').iterdir())); self.assertFalse(any((d/'var/run').iterdir()))
    def test_failed_install_cleans_owned_routes(self):
        d,old,r=self.run_case('yes',True)
        self.assertNotEqual(r.returncode,0); self.assertIn('--cleanup-owned',(d/'calls').read_text())
    def test_replacement_confirmation(self):
        for reply, accept in [('ДА', True), (' дА ', True), ('Yes', True), ('\tyEs ', True),
                              ('Y', True), ('да', True), ('д', False), ('Д', False),
                              ('дa', False), ('y es', False), ('yes!', False), ('', False),
                              ('нет', False), ('   ', False), (None, False)]:
            with self.subTest(reply=reply):
                d, old, r = self.run_case(reply)
                self.assertEqual(r.returncode, 0 if accept else 1, r.stderr)
                self.assertEqual(old.exists(), not accept)
                self.assertEqual((d/(OLD+'.active')).exists(), not accept)
                self.assertEqual((d/(NEW+'.active')).exists(), accept)
                self.assertEqual(bool(list((d/'var/db').rglob(OLD+'.plist'))), accept)
                self.assertEqual('--apply' in (d/'calls').read_text(), accept)

    def test_confirm(self):
        d,old,r=self.run_case('yes'); self.assertEqual(r.returncode,0,r.stderr); self.assertFalse(old.exists()); self.assertTrue((d/(NEW+'.active')).exists()); self.assertTrue(list((d/'var/db').rglob(OLD+'.plist')))
    def test_decline(self):
        d,old,r=self.run_case(''); self.assertTrue(old.exists()); self.assertTrue((d/(OLD+'.active')).exists()); self.assertFalse((d/(NEW+'.active')).exists())
    def test_rollback(self):
        d,old,r=self.run_case('yes',True); self.assertNotEqual(r.returncode,0); self.assertTrue(old.exists()); self.assertTrue((d/(OLD+'.active')).exists()); self.assertFalse((d/(NEW+'.active')).exists()); self.assertIn('rollback',next((d/'var/log').glob('*.log')).read_text())
    def test_job_template_watches_the_network_and_keeps_the_interval(self):
        import plistlib
        job = plistlib.loads((ROOT / 'relay' / 'job.plist').read_bytes())
        self.assertEqual(job['TailnetKitFormat'], 2)
        self.assertEqual(job['StartInterval'], 300)  # the periodic run stays the fallback (issue #8)
        self.assertTrue(job['RunAtLoad'])
        self.assertEqual(job['WatchPaths'], ['/private/var/run/resolv.conf', '/Library/Preferences/SystemConfiguration/preferences.plist'])
        self.assertIn('--retry', job['ProgramArguments'])

    def test_remove_refuses_a_format_one_plist(self):
        from unittest.mock import patch
        with patch.dict(os.environ, PLIST_FORMAT='1'):
            d, old, r = self.run_case('', 'installed_exit', cmd='remove')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('Unrecognized or partial install', r.stderr + r.stdout)

if __name__=='__main__': unittest.main()
