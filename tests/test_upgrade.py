"""upgrade.sh: preflight and fetch, remove with old files, fast-forward, reinstall."""
import os
import re
import plistlib
import select
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

UPGRADE = Path(__file__).resolve().parent.parent / 'upgrade.sh'
MSG = Path(__file__).resolve().parent.parent / 'tools' / 'msg.sh'
SYNC = Path(__file__).resolve().parent.parent / 'relay' / 'sync.py'
SERVER = 'demo.invalid:9443:100.100.1.2'
FETCH = 'git fetch --no-tags --no-recurse-submodules -- source refs/heads/main'
MERGE = 'git merge --ff-only --no-overwrite-ignore ' + 'a' * 40
GIT = '''#!/bin/sh
# stand-in for git: record every mutation, including a fetch before removal.
printf '%s\\n' "git $*" >> "$KIT_CONF_DIR/git.log"
case $1 in -C) shift 2;; esac
case $1 in -c) shift 2;; esac
case $1 in
  rev-parse) case $2 in
    --show-toplevel) printf '%s\\n' "${GIT_TREE_OUT-$KIT_CONF_DIR}"; exit "${GIT_TREE_RC:-0}";;
    --absolute-git-dir) printf '%s/.git\\n' "$KIT_CONF_DIR";;
    --verify) if [ "$3" = 'HEAD^{commit}' ]; then
                if [ -f "$KIT_CONF_DIR/merged" ]; then printf '%s' aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa;
                else printf '%s' bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb; fi; exit 0; fi
              printf '%s\\n' aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa;;
    *) exit 99;;
  esac;;
  symbolic-ref) printf 'refs/heads/main\\n';;
  for-each-ref) case $2 in
    *remotename*) printf 'source\\n';;
    *remoteref*) printf 'refs/heads/main\\n';;
    *) exit 99;;
  esac;;
  ls-files|merge-base|read-tree|diff) exit 0;;
  ls-tree) shift 4; for file do printf '100644 blob %s\\t%s\\000' "$file" "$file"; done;;
  cat-file) [ "$2" = -e ] || cat "$KIT_CONF_DIR/$3";;
  status) printf '%s' "${GIT_STATUS_OUT-}"; exit "${GIT_STATUS_RC:-0}";;
  update-index) exit "${GIT_REFRESH_RC:-0}";;
  fetch) printf '%s\\n' "git $*" >> "$KIT_CONF_DIR/calls"; exit "${GIT_FETCH_RC:-0}";;
  merge) printf '%s\\n' "git $*" >> "$KIT_CONF_DIR/calls"; [ "${GIT_MERGE_RC:-0}" != 0 ] || touch "$KIT_CONF_DIR/merged"; exit "${GIT_MERGE_RC:-0}";;
  *) exit 99;;
esac
'''
MANAGE = '#!/bin/sh\nprintf "%s\\n" "manage $*" >> "$KIT_CONF_DIR/calls"\nexit "${MANAGE_RC:-0}"\n'
INSTALL = ('#!/bin/sh\nif [ "$1" = --dry-run ]; then exit "${PREFLIGHT_RC:-0}"; fi\n'
           'printf "%s\\n" "install $*" >> "$KIT_CONF_DIR/calls"\nexit "${INSTALL_RC:-0}"\n')
SUDO = ('#!/bin/sh\n[ -n "${SUDO_RC:-}" ] && exit "$SUDO_RC"\n'
        '# Like sudo: VAR=value words open the command line and then leave it.\n'
        'printf "%s\\n" "$*" >> "$KIT_CONF_DIR/sudo.log"\n'
        'while [ "$#" -gt 0 ]; do case $1 in *=*) export "$1"; shift;; *) break;; esac; done\n'
        'exec "$@"\n')


class Upgrade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = self.d = Path(tmp.name).resolve()
        (d / 'bin').mkdir()
        (d / 'tools').mkdir()
        (d / 'relay').mkdir()
        self.script = d / 'upgrade.sh'
        self.script.write_text(UPGRADE.read_text())
        (d / 'awg-autostart.sh').write_text('test "$*" = check-absent || exit 99\nexit "${AUTO_RC:-0}"\n')
        shutil.copy(UPGRADE.with_name('config.py'), d / 'config.py')
        shutil.copy(UPGRADE.with_name('profile.py'), d / 'profile.py')
        (d / 'hosts').touch()
        shutil.copy(MSG, d / 'tools/msg.sh')
        (d / 'relay/sync.py').write_text('import sys\nassert "--apply" not in sys.argv\n')
        for file in ('relay/events.py', 'relay/job.plist', 'relay/manage.sh', 'relay/awg-autostart-job.sh', 'tools/upgrade.py', 'tools/ipv6.py'):
            if (UPGRADE.parent / file).is_file():
                shutil.copy(UPGRADE.parent / file, d / file)
        (d / 'kit.sh').write_text('exit "${VERIFY_RC:-0}"\n')
        shutil.copy(SYNC.with_name('autostart.py'), d / 'relay/autostart.py')
        self.calls = d / 'calls'
        self.installed = d / 'installed.py'
        self.manage = d / 'manage.sh'
        self.install = d / 'install.sh'
        self.git = d / 'git'
        self.manage.write_text(MANAGE)
        self.install.write_text(INSTALL)
        self.git.write_text(GIT)
        tools = {'launchctl': '#!/bin/sh\ncase $2 in system/local.tailnet-kit.events) exit "${EVENTS_RC:-113}";; esac\nexit "${JOB_RC:-113}"\n', 'sudo': SUDO, 'id': '#!/bin/sh\nprintf "%s\\n" "${ID_U:-501}"\n', 'uname': '#!/bin/sh\nprintf Darwin\n'}
        for name, text in tools.items():
            (d / 'bin' / name).write_text(text)
        for f in [d / 'bin' / name for name in tools] + [self.manage, self.install, self.git]:
            f.chmod(0o755)
        base = {k: v for k, v in os.environ.items() if not k.startswith(('KIT_', 'GIT_'))}
        self.env = {**base, 'PATH': f"{d / 'bin'}:{os.environ['PATH']}", 'KIT_CONF_DIR': str(d), 'KIT_TEST': '1', 'KIT_LANG': 'ru',
                    'GIT_ALLOW_PROTOCOL': 'file', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
                    'KIT_HOSTS_FILE': str(d / 'hosts'), 'KIT_INSTALLED_SYNC': str(self.installed), 'KIT_MANAGE': str(self.manage),
                    'KIT_INSTALL': str(self.install), 'KIT_GIT': str(self.git)}

    def upgrade(self, *args, **env):
        return subprocess.run(['sh', str(self.script), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              env={**self.env, **env})

    def actions(self):
        """What changed or would change the system, in order: the service, the files, the install."""
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def git_calls(self):
        log = self.d / 'git.log'
        return log.read_text().splitlines() if log.exists() else []

    def sudo_calls(self):
        log = self.d / 'sudo.log'
        return log.read_text().splitlines() if log.exists() else []

    def reset(self):
        for name in ('calls', 'git.log', 'sudo.log', 'merged'):
            (self.d / name).unlink(missing_ok=True)

    def current_installation(self):
        stub = self.d / 'kit.sh'
        stub.write_text('printf "%s\\n" "$*" >> "$KIT_CONF_DIR/probes"\nexit "${VERIFY_RC:-0}"\n')
        template = self.d / 'relay/job.plist'
        shutil.copy(SYNC.with_name('job.plist'), template)
        installed = self.d / 'installed.plist'
        job = plistlib.loads(template.read_bytes())
        job['ProgramArguments'][4] = 'en7'
        installed.write_bytes(plistlib.dumps(job, fmt=plistlib.FMT_BINARY))
        self.env['KIT_INSTALLED_PLIST'] = str(installed)
        self.clone()
        return installed

    def test_candidate_observer_mismatch_is_rejected_before_removal(self):
        self.current_installation()
        observer = self.d / 'relay/events.py'
        observer.write_bytes(observer.read_bytes() + b'\n# inconsistent observer\n')
        self.upstream_version('bad-observer', self.base)
        self.assert_rejected()
        self.assertEqual(self.sudo_calls(), [])
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)

    def test_candidate_bad_job_is_rejected_before_removal(self):
        self.current_installation()
        template = self.d / 'relay/job.plist'
        job = plistlib.loads(template.read_bytes())
        job['RunAtLoad'] = False
        template.write_bytes(plistlib.dumps(job))
        self.upstream_version('bad-job', self.base)
        self.assert_rejected()
        self.assertEqual(self.sudo_calls(), [])

    def test_candidate_does_not_merge_after_branch_switch_at_remove(self):
        self.with_options()
        self.manage.write_text('git -C "$KIT_REPO" checkout -q -b other || exit 7\n' + MANAGE)
        r = self.upgrade(KIT_REPO=str(self.repo), KIT_LANG='en')
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(self.actions(), ['manage remove'])
        self.assertEqual(self.local_git(self.repo, 'symbolic-ref', 'HEAD'), 'refs/heads/other')
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)

    def test_events_block_upgrade_even_when_only_registered_or_partial(self):
        self.install_identical()
        for rc, file in [('0', None), ('5', None), ('113', 'events.py'), ('113', 'events.plist')]:
            with self.subTest(rc=rc, file=file):
                if file:
                    (self.d/file).symlink_to('absent')
                try:
                    for args in [(), ('--dry-run',)]:
                        r = self.upgrade(*args, EVENTS_RC=rc, KIT_LANG='en')
                        self.assertEqual(r.returncode, 2, r.stderr)
                        self.assertIn('events-status', r.stderr)
                        self.assertEqual(self.actions(), [])
                        self.assertEqual(self.sudo_calls(), [])
                finally:
                    if file:
                        (self.d/file).unlink()

    def test_candidate_refuses_loaded_or_unknown_job_without_files(self):
        self.clone()
        self.installed.unlink()
        Path(self.env['KIT_INSTALLED_PLIST']).unlink()
        self.upstream_version('new', self.base)
        for rc in ('0', '5'):
            with self.subTest(rc=rc):
                r = self.upgrade(JOB_RC=rc)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertEqual(self.actions(), [])
                self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)

    def test_recovery_never_reports_success_if_verify_fails(self):
        self.with_options()
        self.simulate_removal()
        r = self.upgrade(INSTALL_RC='4', VERIFY_RC='1', KIT_LANG='en')
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)
        self.assertIn('manual recovery', r.stderr)
        self.assertNotIn('restored', r.stderr)
        self.assertEqual((self.d / 'probes').read_text(), 'verify en7\n')

    def test_candidate_preflight_runs_fetched_installer_before_sudo(self):
        self.current_installation()
        self.install.write_text('test "$1" = --dry-run || exit 99\n'
                                'printf "%s\\n" "$*" > "$KIT_CONF_DIR/preview"\nexit 9\n')
        self.upstream_version('bad', self.base)
        self.install.write_text(INSTALL)  # old installer still passes
        r = self.upgrade(KIT_LANG='en')
        self.assertEqual(self.actions(), [])
        self.assertEqual(self.sudo_calls(), [])
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn('candidate', r.stderr)
        self.assertEqual((self.d / 'preview').read_text().strip(), '--dry-run --yes --interface en7')
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)

    def test_candidate_checks_ipv6_helper_before_removal(self):
        self.current_installation()
        (self.d / 'tools/ipv6.py').write_text('broken syntax!\n')
        self.upstream_version('bad-ipv6', self.base)
        self.assert_rejected()
        self.assertEqual(self.sudo_calls(), [])
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)

    def test_candidate_preflight_rejects_bad_manager_and_failed_route_plan(self):
        self.current_installation()
        manager = self.d / 'relay/manage.sh'
        original = manager.read_bytes()
        for fault in ('syntax', 'route'):
            with self.subTest(fault=fault):
                manager.write_bytes(b'if then\n' if fault == 'syntax' else original)
                if fault == 'route':
                    (self.d / 'relay/sync.py').write_text('raise SystemExit(9)\n')
                self.upstream_version(fault, self.base)
                self.assert_rejected()
                self.assertEqual(self.sudo_calls(), [])
                self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)

    def with_options(self):
        plist = self.current_installation()
        job = plistlib.loads(plist.read_bytes())
        job['ProgramArguments'][5:5] = ['--pf', 'utun12', '--adopt-stale']
        plist.write_bytes(plistlib.dumps(job))
        self.upstream_version('next', self.base)
        return plist

    def test_candidate_inherits_unless_explicitly_overridden(self):
        self.with_options()
        plan = self.upgrade('--dry-run')
        self.assertIn('--interface en7 --pf utun12 --adopt-stale', plan.stdout)
        self.assertFalse((self.repo / '.git/FETCH_HEAD').exists())
        r = self.upgrade()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.actions(), ['manage remove', 'install --yes --interface en7 --pf utun12 --adopt-stale'])
        self.reset()
        r = self.upgrade('--interface', 'auto', '--pf', 'utun3', '--adopt-stale')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.actions(), ['manage remove', 'install --yes --interface auto --pf utun3 --adopt-stale'])

    def test_candidate_refuses_ambiguous_installed_job_or_options(self):
        plist = self.with_options()
        for opts in (('--pf', 'en2'), ('--pf', 'utun1', '--pf', 'utun2'), ('--pf', '--dry-run')):
            self.assert_rejected(*opts)
        plist.write_bytes(b'invalid')
        self.assert_rejected('--interface', 'auto')
        self.assertEqual(self.sudo_calls(), [])

    def test_recovery_restores_clean_checkout_and_old_options_and_can_retry(self):
        plist = self.with_options()
        self.simulate_removal()
        conf = self.repo / 'local.conf'
        conf.write_bytes(b'personal file\n')
        r = self.upgrade('--interface', 'en5', INSTALL_RC='4', KIT_LANG='en')
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.actions(), ['manage remove', 'install --yes --interface en5 --pf utun12 --adopt-stale',
                                          'manage install en7 --pf utun12 --adopt-stale'])
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)
        self.assertEqual((self.d / 'probes').read_text(), 'verify en7\n')
        self.assertIn('restored', r.stderr)
        self.assertEqual(conf.read_bytes(), b'personal file\n')
        self.assertTrue(self.installed.is_file() and plist.is_file())
        self.reset()
        self.assertEqual(self.upgrade().returncode, 0)
        self.assertEqual(self.actions(), ['manage remove', 'install --yes --interface en7 --pf utun12 --adopt-stale'])

    def simulate_removal(self):
        self.manage.write_text(r'''case $1 in
remove) mv "$KIT_INSTALLED_SYNC" "$KIT_INSTALLED_SYNC.saved" &&
        mv "$KIT_INSTALLED_PLIST" "$KIT_INSTALLED_PLIST.saved" || exit 31;;
install) mv "$KIT_INSTALLED_SYNC.saved" "$KIT_INSTALLED_SYNC" &&
         mv "$KIT_INSTALLED_PLIST.saved" "$KIT_INSTALLED_PLIST" || exit 32;;
esac
''' + MANAGE)

    def test_recovery_stops_on_local_edits_or_uncertain_service(self):
        self.with_options()
        self.simulate_removal()
        self.install.write_text('if [ "$1" != --dry-run ]; then printf local > "$KIT_REPO/version"; fi\n' + INSTALL)
        r = self.upgrade(INSTALL_RC='4', KIT_LANG='en', KIT_REPO=str(self.repo))
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual((self.repo / 'version').read_text(), 'local')
        self.assertEqual(len(self.actions()), 2)
        self.assertIn('manual recovery', r.stderr)
        self.assertNotIn('restored', r.stderr)

    def test_recovery_preserves_branch_switched_during_path_check(self):
        self.with_options()
        self.simulate_removal()
        self.git.write_text('''#!/bin/sh
case "$*" in
  *--diff-filter=A*"$BASE_SHA"*) git -C "$2" checkout -q -b other || exit 80;;
esac
exec git "$@"
''')
        r = self.upgrade(INSTALL_RC='4', KIT_GIT=str(self.git), BASE_SHA=self.base, KIT_LANG='en')
        self.assertEqual(r.returncode, 4, r.stderr)
        target = self.local_git(self.remote, 'rev-parse', 'HEAD')
        self.assertEqual(self.local_git(self.repo, 'symbolic-ref', 'HEAD'), 'refs/heads/other')
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'other'), target, 'foreign branch moved')
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'main'), target)
        self.assertEqual((self.repo / 'version').read_text(), 'next')
        self.assertIn('manual recovery', r.stderr)
        self.assertEqual(len(self.actions()), 2)

    def test_recovery_rechecks_branch_under_lock_and_aborts_on_read_error(self):
        self.with_options()
        self.simulate_removal()
        self.git.write_text('''#!/bin/sh
case "$3:$FAULT" in
  update-ref:switch) git -C "$2" checkout -q -b other || exit 80;;
  read-tree:io) if [ "$4" = -u ]; then touch "$KIT_CONF_DIR/io"; exit 90; fi;;
esac
exec git "$@"
''')
        target = self.local_git(self.remote, 'rev-parse', 'HEAD')
        for fault in ('switch', 'io'):
            with self.subTest(fault=fault):
                if fault == 'io':
                    self.local_git(self.repo, 'checkout', '-q', 'main')
                    self.local_git(self.repo, 'read-tree', '-u', '-m', target, self.base)
                    self.local_git(self.repo, 'update-ref', 'refs/heads/main', self.base, target)
                    for p in (self.installed, Path(self.env['KIT_INSTALLED_PLIST'])):
                        Path(str(p) + '.saved').rename(p)
                    self.reset()
                r = self.upgrade(INSTALL_RC='4', KIT_GIT=str(self.git), FAULT=fault, KIT_LANG='en')
                self.assertEqual(r.returncode, 4, r.stderr)
                self.assertIn('manual recovery', r.stderr)
                self.assertEqual((self.d / 'io').exists(), fault == 'io')
                self.assertEqual(self.local_git(self.repo, 'rev-parse', 'other'), target)
                self.assertEqual(self.local_git(self.repo, 'rev-parse', 'main'), target)
                self.assertEqual((self.repo / 'version').read_text(), 'next')
                self.assertEqual(len(self.actions()), 2)
                self.assertEqual(list((self.repo / '.git').rglob('*.lock')), [])

    def test_no_service_post_merge_edits_are_not_a_failed_merge(self):
        self.current_installation()
        self.installed.unlink()
        Path(self.env['KIT_INSTALLED_PLIST']).unlink()
        target = self.upstream_version('new', self.base)
        hook = self.repo / '.git/hooks/post-merge'
        hook.parent.mkdir(exist_ok=True)
        hook.write_text('#!/bin/sh\nprintf local > version\n')
        hook.chmod(0o755)
        r = self.upgrade(KIT_LANG='en')
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), target)
        self.assertEqual((self.repo / 'version').read_text(), 'local')
        self.assertEqual(self.actions(), [])
        self.assertIn('git status', r.stderr)
        self.assertNotIn('Files were not updated', r.stderr)
        self.assertNotIn('sh install.sh --yes', r.stderr)

    def test_recovery_never_overwrites_a_remaining_service(self):
        plist = self.with_options()
        old = plist.read_bytes()
        r = self.upgrade(INSTALL_RC='4', KIT_LANG='en')  # the stub leaves both files behind
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(len(self.actions()), 2)
        self.assertIn('manual recovery', r.stderr)
        self.assertEqual(plist.read_bytes(), old)
        self.assertEqual((self.repo / 'version').read_text(), 'next')

    def test_equal_commit_verifies_installed_interface_without_reinstall(self):
        self.current_installation()
        for args in ((), ('--yes',)):
            r = self.upgrade(*args, KIT_LANG='en')
            self.assertEqual(self.actions(), [])
            self.assertEqual(self.sudo_calls(), [])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('up to date', r.stdout)
            self.assertTrue((self.repo / '.git/FETCH_HEAD').is_file())
        self.assertEqual((self.d / 'probes').read_text().splitlines(), ['verify en7'] * 2)
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)

    def test_equal_commit_checks_installed_relay_options_before_verify(self):
        plist = self.current_installation()
        original = plist.read_bytes()
        probes = self.d / 'probes'
        for dev, options, rc in (
            ('en7', ['--pf', 'utun0'], 0),
            ('en7', ['--pf', 'utun10', '--adopt-stale'], 0),
            ('auto', ['--adopt-stale'], 0),
            ('en7', ['--pf'], 2),
            ('en7', ['--pf', 'utun'], 2),
            ('en7', ['--pf', 'en0'], 2),
            ('en7', ['--pf', 'utun2x'], 2),
            ('en7', ['--adopt-stale', '--pf', 'utun1'], 2),
            ('en7', ['--pf', 'utun0', '--pf', 'utun1'], 2),
            ('en7', ['--pf', 'utun0', '--adopt-stale', '--extra'], 2),
            ('en7x', ['--pf', 'utun0'], 2),
        ):
            with self.subTest(dev=dev, options=options):
                job = plistlib.loads(original)
                job['ProgramArguments'][4:5] = [dev, *options]
                before = plistlib.dumps(job)
                plist.write_bytes(before)
                probes.unlink(missing_ok=True)
                r = self.upgrade('--yes', KIT_LANG='en')
                self.assertEqual(self.actions(), [])
                self.assertEqual(self.sudo_calls(), [])
                self.assertEqual(plist.read_bytes(), before)
                self.assertEqual(r.returncode, rc, r.stderr)
                calls = probes.read_text().splitlines() if probes.exists() else []
                self.assertEqual(calls, [f'verify {dev}'] if rc == 0 else [])
                if rc:
                    self.assertIn('not replaced', r.stderr)

    def test_equal_commit_does_not_hide_failed_or_uncertain_checks(self):
        plist = self.current_installation()
        for fault in ('verify', 'changed', 'broken', 'missing'):
            with self.subTest(fault=fault):
                if fault == 'changed':
                    job = plistlib.loads(plist.read_bytes())
                    job['StartInterval'] = 1
                    plist.write_bytes(plistlib.dumps(job))
                if fault == 'broken':
                    plist.write_bytes(b'bad')
                if fault == 'missing':
                    plist.unlink()
                r = self.upgrade(VERIFY_RC='1' if fault == 'verify' else '0', KIT_LANG='en')
                self.assertEqual(self.actions(), [])
                self.assertEqual(self.sudo_calls(), [])
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('not replaced', r.stderr)
                self.assertNotIn('up to date', r.stdout)

    def test_equal_commit_explicit_interface_is_not_a_noop(self):
        self.current_installation()
        r = self.upgrade('--interface', 'auto')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.actions(), ['manage remove', 'install --yes --interface auto'])

    def test_equal_commit_missing_service_still_installs(self):
        self.clone()
        self.installed.unlink()
        self.assert_rejected()  # a surviving plist is not an absent installation
        Path(self.env['KIT_INSTALLED_PLIST']).unlink()
        r = self.upgrade()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.actions(), ['install --yes'])

    def test_upgrade_requires_absence(self):
        self.install_identical()
        for lang, interval, source, unsafe in (
            ('ru', 'с интервалом 60 секунд', 'только из отдельной копии новой версии', 'из каталога установленной версии'),
            ('en', '60-second job', 'only from a separate copy of the new version', 'with the matching version'),
        ):
            for args in (['--dry-run'], []):
                with self.subTest(KIT_LANG=lang, args=args):
                    result = self.upgrade(*args, KIT_LANG=lang, AUTO_RC='1')
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(self.actions(), [])
                    self.assertIn('FAQ', result.stderr)
                    self.assertNotIn(unsafe, result.stderr)
                    self.assertIn(interval, result.stderr)
                    self.assertIn('sh awg-autostart.sh remove-legacy --dry-run', result.stderr)
                    self.assertIn(source, result.stderr)

    def test_upgrade_instructions_only_for_verified_job(self):
        self.install_identical()
        for lang in ('ru', 'en'):
            for args in (['--dry-run'], []):
                with self.subTest(lang=lang, args=args):
                    for rc in ('1', '3'):
                        result = self.upgrade(*args, KIT_LANG=lang, AUTO_RC=rc)
                        self.assertEqual(result.returncode, 2)
                        self.assertEqual(self.actions(), [])
                        sequence = f'sudo KIT_LANG={lang} sh awg-autostart.sh remove && sh upgrade.sh && sh install.sh --awg-autostart'
                        self.assertEqual(sequence in result.stderr, rc == '3', result.stderr)
                        if rc == '3':
                            self.assertIn('sh awg-autostart.sh remove --dry-run', result.stderr)
                            self.assertNotIn('remove-legacy', result.stderr)

    def test_install_excluded_through_fetch_and_merge(self):
        from test_autostart import Autostart
        self.install_identical()
        fixture = Autostart()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.env['KIT_INSTALLED_SYNC'] = str(fixture.d / 'installed.py')
        shutil.copy(self.installed, self.env['KIT_INSTALLED_SYNC'])
        self.git.write_text(GIT.replace('fetch) printf', 'fetch) printf F; read -r answer || exit 99; printf')
                            .replace('merge) printf', 'merge) printf M; read -r answer || exit 99; printf'))
        with subprocess.Popen(['sh', self.script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=self.env) as proc:
            try:
                for stage in (b'F', b'M'):
                    # The installer and upgrader really contend on the same inode.
                    while True:
                        self.assertTrue(select.select([proc.stdout], [], [], 5)[0])
                        chunk = os.read(proc.stdout.fileno(), 8192)
                        self.assertTrue(chunk, 'upgrade exited before critical section')
                        if chunk.endswith(stage):
                            break
                    fixture.cli('install', ok=False)
                    self.assertFalse(fixture.mutations())
                    proc.stdin.write(b'continue\n')
                    proc.stdin.flush()
                _, err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, err)
            finally:
                if proc.poll() is None:
                    proc.kill()
        fixture.cli('install')
        self.assertEqual(fixture.mutations(), ['bootstrap'])

    def install_identical(self):
        shutil.copy(self.d / 'relay/sync.py', self.installed)
        if 'KIT_INSTALLED_PLIST' not in self.env:
            job = plistlib.loads((self.d / 'relay/job.plist').read_bytes())
            job['ProgramArguments'][4] = 'auto'
            plist = self.d / 'installed.plist'
            plist.write_bytes(plistlib.dumps(job))
            self.env['KIT_INSTALLED_PLIST'] = str(plist)

    def install_foreign(self):
        self.installed.write_text((self.d / 'relay/sync.py').read_text() + '# another build\n')

    def test_identical_helper_with_new_commit_fetches_removes_merges_and_installs(self):
        self.install_identical()
        r = self.upgrade()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.actions(), [FETCH, 'manage remove', MERGE, 'install --yes'])
        self.assertIn(f'git -C {self.d} {MERGE[4:]}', self.git_calls())
        self.assertEqual(self.git_calls()[-1], f'git -C {self.d} status --porcelain --untracked-files=no')
        for call in self.git_calls():
            self.assertTrue(call.startswith(f'git -C {self.d} '), call)

    def test_foreign_tree_is_refused(self):
        self.install_foreign()
        for lang, needle in (('ru', 'не из этого каталога'), ('en', 'not the directory the service was installed from')):
            with self.subTest(KIT_LANG=lang):
                r = self.upgrade(KIT_LANG=lang)
                self.assertEqual(r.returncode, 2)
                self.assertIn(needle, r.stderr)
                self.assertEqual(self.actions(), [])
                self.assertEqual([c for c in self.git_calls() if ' fetch ' in c], [])

    def test_missing_helper_directory_does_not_open_a_lock(self):
        parent = self.d / 'absent helpers'
        self.assertFalse(parent.exists())
        r = self.upgrade(KIT_INSTALLED_SYNC=str(parent / 'helper.py'))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.actions(), [FETCH, MERGE, 'install --yes'])
        self.assertEqual(self.sudo_calls(), [])
        self.assertFalse(parent.exists())

    def test_no_installed_service_skips_remove(self):
        r = self.upgrade()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.actions(), [FETCH, MERGE, 'install --yes'])
        self.assertIn('Установленная служба: не найдена (шаг 1 пропускается).', r.stdout)

    def test_failed_fetch_stops_before_remove(self):
        self.install_identical()
        r = self.upgrade(GIT_FETCH_RC='1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('git fetch', r.stderr)
        self.assertEqual(self.actions(), [FETCH])

    def test_merge_failure_keeps_files_and_explains(self):
        self.install_identical()
        self.simulate_removal()
        r = self.upgrade(GIT_MERGE_RC='1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('восстановлены и проверены', r.stderr)
        self.assertEqual(self.actions(), [FETCH, 'manage remove', MERGE, 'manage install auto'])
        self.assertEqual(self.sudo_calls()[-1], f'KIT_LANG=ru sh {self.manage} install auto')

    def test_merge_failure_without_a_service_does_not_claim_removal(self):
        r = self.upgrade(GIT_MERGE_RC='1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('sh install.sh --yes', r.stderr)
        self.assertIn('Ничего не удалено', r.stderr)
        self.assertEqual(self.actions(), [FETCH, MERGE])

    def test_dirty_tree_is_refused(self):
        self.install_identical()
        r = self.upgrade(GIT_STATUS_OUT=' M kit.sh\n')
        self.assertEqual(r.returncode, 2)
        self.assertIn('git stash', r.stderr)
        self.assertEqual(self.actions(), [])
        self.assertEqual(self.git_calls()[-1], f'git -C {self.d} status --porcelain --untracked-files=no')

    def test_staged_changes_are_refused_too(self):
        self.install_identical()
        r = self.upgrade(GIT_STATUS_OUT='M  kit.sh\n')
        self.assertEqual(r.returncode, 2)
        self.assertIn('git stash', r.stderr)
        self.assertEqual(self.git_calls()[-1], f'git -C {self.d} status --porcelain --untracked-files=no')
        self.assertEqual(self.actions(), [])

    def test_failed_cleanliness_check_is_refused(self):
        self.install_identical()
        r = self.upgrade(GIT_STATUS_RC='128', GIT_STATUS_OUT='fatal: not a git repository\n')
        self.assertEqual(r.returncode, 2)
        self.assertIn('git stash', r.stderr)
        self.assertEqual(self.actions(), [])

    def test_failed_index_refresh_stops_before_removal(self):
        self.install_identical()
        r = self.upgrade(GIT_REFRESH_RC='1')
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('Безопасное обновление fast-forward невозможно', r.stderr)
        self.assertEqual(self.actions(), [FETCH])

    def test_index_refresh_comes_right_before_read_tree(self):
        self.install_identical()
        self.upgrade()
        calls = self.git_calls()
        refresh = calls.index(f'git -C {self.d} update-index --refresh')
        self.assertLess(calls.index(f'git -C {self.d} status --porcelain --untracked-files=no'), refresh)
        self.assertLess(refresh, calls.index(f'git -C {self.d} read-tree --dry-run -m -u HEAD ' + 'a' * 40))

    def test_not_a_git_checkout_is_refused(self):
        self.install_identical()
        for env in ({'GIT_TREE_RC': '128'}, {'GIT_TREE_OUT': 'false'}, {'GIT_TREE_OUT': ''}):  # not a repo, bare, no answer
            with self.subTest(env=env):
                self.reset()
                r = self.upgrade(**env)
                self.assertEqual(r.returncode, 2)
                self.assertIn('git', r.stderr)
                self.assertEqual(self.actions(), [])
                self.assertEqual(len(self.git_calls()), 1)  # nothing else is asked of git

    def test_remove_failure_stops_before_merge(self):
        self.install_identical()
        r = self.upgrade(MANAGE_RC='3')
        self.assertEqual(r.returncode, 3)
        self.assertIn('файлы не заменены', r.stderr)
        self.assertEqual(self.actions(), [FETCH, 'manage remove'])
        self.assertTrue(self.installed.exists())

    def test_sudo_failure_is_reported_the_same_way(self):
        self.install_identical()
        r = self.upgrade(SUDO_RC='1')
        self.assertEqual(r.returncode, 1)
        self.assertIn('файлы не заменены', r.stderr)
        self.assertEqual(self.actions(), [FETCH])

    # (environment, resolved language); the third case is outside the catalog and falls back to the ru_* locale.
    LANG_CASES = (({'KIT_LANG': 'ru'}, 'ru'), ({'KIT_LANG': 'en'}, 'en'),
                  ({'KIT_LANG': 'de', 'LANG': 'ru_RU.UTF-8', 'LC_ALL': ''}, 'ru'))

    def test_service_removal_carries_the_selected_language(self):
        # Check the explicit language even when sudo might preserve the locale.
        self.install_identical()
        for env, lang in self.LANG_CASES:
            with self.subTest(**env):
                self.reset()
                r = self.upgrade(**env)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(self.actions(), [FETCH, 'manage remove', MERGE, 'install --yes'])
                self.assertEqual(self.sudo_calls(), [f'KIT_LANG={lang} sh {self.manage} remove'])

    def test_install_exit_code_is_passed_through(self):
        r = self.upgrade(INSTALL_RC='4')
        self.assertEqual(r.returncode, 4)
        self.assertEqual(self.actions()[-1], 'install --yes')

    def test_install_options_pass_through_in_order(self):
        r = self.upgrade('--dry-run', '--server', SERVER, '--interface', 'en5')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'3. Выполнить: sh install.sh --yes --server {SERVER} --interface en5', r.stdout)
        self.assertEqual(self.actions(), [])
        r = self.upgrade('--server', SERVER, '--adopt-stale')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.actions()[-1], f'install --yes --server {SERVER} --adopt-stale')
        self.reset()
        r = self.upgrade('--server', SERVER, '--dry-run')  # --dry-run anywhere still means a dry run
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f'sh install.sh --yes --server {SERVER}', r.stdout)
        self.assertEqual(self.actions(), [])

    def assert_rejected(self, *args):
        self.reset()
        r = self.upgrade(*args)
        self.assertEqual(self.actions(), [])
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertTrue(r.stderr)

    def test_bad_options_never_remove(self):
        self.install_identical()
        for flag in ('--server', '--interface', '--awg-conf'):
            for value in ((), ('',), ('--dry-run',), ('--yes',), ('-h',)):
                with self.subTest(flag=flag, value=value):
                    self.assert_rejected('--yes', flag, *value)
        for args in (('--interface', 'bogus'), ('--interface', 'en'), ('--interface', 'en3x'),
                     ('--server', 'example.invalid:0:100.100.1.2'), ('--server', 'demo.invalid:443:192.0.2.1'),
                     ('--server', 'demo.invalid:443'), ('--server', 'invalid', '--server', SERVER),
                     ('--migrate', '--adopt-stale'), ('--adopt-stale', '--migrate'),
                     ('--adopt-stale', '--adopt-stale'), ('--migrate', '--yes')):
            with self.subTest(args=args):
                self.assert_rejected(*args)
        r = self.upgrade('--migrate', '--dry-run', '--interface', 'auto')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.actions(), [])

    def test_config_preflight_follows_install_without_writes(self):
        self.install_identical()
        conf = self.d / 'local.conf'
        conf.write_text('broken\n')
        self.assert_rejected()
        r = self.upgrade('--server', SERVER, '--dry-run')  # replacing, not reusing
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(conf.read_text(), 'broken\n')
        (self.d / 'hosts').write_text('192.0.2.1 demo.invalid\n')
        self.assert_rejected('--server', SERVER)
        (self.d / 'hosts').write_text('')
        conf.unlink()
        conf.symlink_to(self.d / 'missing')
        self.assert_rejected('--server', SERVER)
        self.assert_rejected()
        conf.unlink()
        conf.write_text('HOST=demo.invalid\nPORT=9443\nPEER_IP=100.100.1.2\n')
        r = self.upgrade('--dry-run')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('demo.invalid', r.stdout + r.stderr)

    def test_installer_preflight_failure_keeps_service(self):
        self.install_identical()
        r = self.upgrade(PREFLIGHT_RC='1')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn('manage remove', self.actions())
        self.assertFalse(any(action.startswith('git merge') for action in self.actions()))

    def test_profile_requires_readable_input_and_free_output(self):
        self.install_identical()
        profiles = tempfile.TemporaryDirectory()
        self.addCleanup(profiles.cleanup)
        src = Path(profiles.name) / 'my profile.conf'
        out = Path(profiles.name) / 'my profile-split.conf'
        self.assert_rejected('--awg-conf', str(src))
        self.assert_rejected('--awg-conf', str(self.d))
        src.write_text('not for display\n')
        self.assert_rejected('--awg-conf', str(src))
        src.write_text('[Interface]\n[Peer]\nAllowedIPs = 192.0.2.0/24\n# not for display\n')
        inside = self.d / 'inside.conf'
        shutil.copy(src, inside)
        self.assert_rejected('--awg-conf', str(inside))
        out.touch()
        self.assert_rejected('--awg-conf', str(src))
        out.unlink()
        out.symlink_to(self.d / 'missing')
        self.assert_rejected('--awg-conf', str(src))
        out.unlink()
        r = self.upgrade('--interface', 'en12', '--awg-conf', str(src), '--yes')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.actions()[-1], f'install --yes --interface en12 --awg-conf {src} --yes')
        self.assertNotIn('not for display', r.stdout + r.stderr)
        self.assertFalse(out.exists())

    def test_awg_conf_output_name_survives_a_dot_in_the_directory(self):
        self.install_identical()
        profiles = tempfile.TemporaryDirectory()
        self.addCleanup(profiles.cleanup)
        outside = Path(profiles.name) / 'my.profiles'
        outside.mkdir()
        src = outside / 'original'
        src.write_text('[Interface]\n[Peer]\nAllowedIPs = 192.0.2.0/24\n')
        (Path(profiles.name) / 'my-split.conf').write_text('the old %.* naming would land here\n')
        r = self.upgrade('--awg-conf', str(src), '--yes')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.actions()[-1], f'install --yes --awg-conf {src} --yes')

    def test_dry_run_changes_nothing(self):
        self.install_identical()
        r = self.upgrade('--dry-run')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for needle in ('1. Удалить службу обходных маршрутов к реле (sudo).', '2. Обновить файлы до проверенного коммита: git merge --ff-only.',
                       '3. Выполнить: sh install.sh --yes', 'установлена из этого каталога'):
            self.assertIn(needle, r.stdout)
        self.assertEqual(self.actions(), [])
        self.assertTrue(self.installed.exists())
        self.install_foreign()
        r = self.upgrade('--dry-run')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('ДРУГОГО каталога', r.stdout)
        self.assertEqual(self.actions(), [])
        self.installed.unlink()
        Path(self.env['KIT_INSTALLED_PLIST']).unlink()
        r = self.upgrade('--dry-run')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('не найдена', r.stdout)
        self.assertEqual(self.actions(), [])

    def test_language_follows_kit_lang(self):
        for lang, needle in (('en', '1. Remove the relay route service (sudo).'), ('ru', '1. Удалить службу обходных маршрутов к реле (sudo).')):
            with self.subTest(KIT_LANG=lang):
                r = self.upgrade('--dry-run', KIT_LANG=lang, LANG='en_US.UTF-8')
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(needle, r.stdout)
                self.assertNotRegex(r.stdout, '[\u0400-\u04ff]' if lang == 'en' else 'Remove the relay')
        for lang, russian in (('ru_RU.UTF-8', True), ('C', False)):
            with self.subTest(LANG=lang):
                r = self.upgrade('--dry-run', KIT_LANG='', LANG=lang)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(bool(re.search('[\u0400-\u04ff]', r.stdout)), russian)

    def test_help_and_unknown_options(self):
        for flag in ('-h', '--help'):
            with self.subTest(flag=flag):
                r = self.upgrade(flag)
                self.assertEqual(r.returncode, 0)
                self.assertIn('Использование: sh upgrade.sh [--dry-run]', r.stderr)
                self.assertIn('--dry-run   показать состояние и план', r.stderr)
                self.assertEqual(self.git_calls(), [])
        for bad in ('--bogus', '--server', '-x', 'plain'):
            with self.subTest(bad=bad):
                r = self.upgrade(bad)
                self.assertEqual(r.returncode, 2)
                self.assertIn('Использование: sh upgrade.sh', r.stderr)
                self.assertEqual(self.git_calls(), [])

    def test_refuses_to_run_as_root(self):
        r = self.upgrade(ID_U='0')
        self.assertEqual(r.returncode, 1)
        self.assertIn('без sudo', r.stderr)
        self.assertEqual(self.git_calls(), [])

    def test_seams_need_kit_test(self):
        probe = subprocess.run(['git', '-C', str(self.d), 'rev-parse', '--is-inside-work-tree'], capture_output=True, env=self.env)
        if probe.returncode == 0:
            self.skipTest('the sandbox is inside a git checkout')
        r = self.upgrade(KIT_TEST='0')
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.git_calls(), [])  # the stand-in was ignored: the real git refused the sandbox

    def local_git(self, path, *args, data=None):
        return subprocess.run(['git', '-C', str(path), *args], input=data, capture_output=True,
                              env=self.env, check=True).stdout.decode().strip()

    def upstream_version(self, version, parent=None):
        # Build a synthetic remote entirely in the sandbox, without a working tree or push.
        files = {name: (self.d / name).read_bytes() for name in
                 ('upgrade.sh', 'tools/msg.sh', 'config.py', 'relay/sync.py', 'install.sh', 'awg-autostart.sh',
                  'relay/autostart.py')}
        for name in ('kit.sh', 'relay/events.py', 'relay/job.plist', 'relay/manage.sh', 'profile.py', 'relay/awg-autostart-job.sh', 'tools/upgrade.py', 'tools/ipv6.py'):
            if (self.d / name).is_file():
                files[name] = (self.d / name).read_bytes()
        files['.gitignore'] = b'*.conf\n'
        files['version'] = version.encode()
        if parent:
            files['new file'] = files['new.conf'] = b'upstream\n'
        stream = b'commit refs/heads/main\ncommitter Test <test@example.invalid> 1700000000 +0000\ndata 3\nkit\n'
        if parent:
            stream += f'from {parent}\n'.encode()
        for name, content in files.items():
            stream += f'M 100644 inline {name}\ndata {len(content)}\n'.encode() + content + b'\n'
        self.local_git(self.remote, 'fast-import', '--quiet', '--force', data=stream + b'\ndone\n')
        return self.local_git(self.remote, 'rev-parse', 'HEAD')

    def clone(self):
        self.install_identical()
        self.env['KIT_GIT'] = 'git'
        self.remote = self.d / 'upstream.git'
        self.repo = self.d / 'working copy'
        self.local_git(self.d, 'init', '--bare', '-b', 'main', self.remote)
        self.base = self.upstream_version('old')
        self.local_git(self.d, 'clone', '--origin', 'source', self.remote, self.repo)
        self.script = self.repo / 'upgrade.sh'

    def test_nested_copy_in_valid_parent_is_not_a_checkout(self):
        self.clone()
        nested = self.repo / 'extracted'
        shutil.copytree(self.repo, nested, ignore=shutil.ignore_patterns('.git', 'extracted'))
        self.script = nested / 'upgrade.sh'
        self.assert_rejected()
        self.assertFalse((self.repo / '.git/FETCH_HEAD').exists())

    def test_missing_upstream_and_detached_head(self):
        self.clone()
        self.local_git(self.repo, 'config', '--unset', 'branch.main.merge')
        self.assert_rejected()
        self.local_git(self.repo, 'config', 'branch.main.merge', 'refs/heads/main')
        self.local_git(self.repo, 'update-ref', '--no-deref', 'HEAD', self.base)
        self.assert_rejected()

    def test_stale_tracking_ref_is_not_a_fetch(self):
        self.clone()
        self.local_git(self.remote, 'update-ref', '-d', 'refs/heads/main')
        self.assert_rejected()
        self.remote.rename(self.d / 'offline')
        self.assert_rejected()

    def test_non_fast_forward_is_refused(self):
        self.clone()
        self.upstream_version('unrelated')
        self.assert_rejected()
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)

    def test_incomplete_merge_is_refused_even_with_clean_files(self):
        self.clone()
        (self.repo / '.git/MERGE_HEAD').write_text(self.base + '\n')
        self.assert_rejected()

    def test_upstream_without_installer_is_refused(self):
        self.clone()
        self.local_git(self.remote, 'fast-import', '--quiet', data=(
            'commit refs/heads/main\ncommitter Test <test@example.invalid> 1700000001 +0000\n'
            f'data 3\nkit\nfrom {self.base}\nD install.sh\n\ndone\n').encode())
        self.assert_rejected()

    def test_untracked_and_ignored_collisions_are_refused(self):
        self.clone()
        self.upstream_version('new', self.base)
        for name in ('new file', 'new.conf'):
            with self.subTest(name=name):
                path = self.repo / name
                path.write_text('keep')
                self.assert_rejected()
                self.assertEqual(path.read_text(), 'keep')
                self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), self.base)
                path.unlink()

    def test_real_clone_dry_run_then_pinned_fast_forward(self):
        self.clone()
        target = self.upstream_version('new', self.base)
        link = self.d / 'link'
        link.symlink_to(self.repo)
        self.script = link / 'upgrade.sh'
        # A read-only cleanliness check must not refresh the index. Git compares times to the
        # second: a plain touch lands in the same one as the clone and used to hide the refresh.
        version = self.repo / 'version'
        newer = version.stat().st_mtime_ns + 2_000_000_000
        os.utime(version, ns=(newer, newer))
        index = self.repo / '.git/index'
        before = index.read_bytes(), index.stat().st_mtime_ns
        r = self.upgrade('--dry-run')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.actions(), [])
        self.assertFalse((self.repo / '.git/FETCH_HEAD').exists())
        self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), before)
        self.assertEqual(self.local_git(self.repo, 'rev-parse', '@{u}'), self.base)
        # Make a second fetch impossible at removal; only the pinned commit can work.
        self.manage.write_text('test "$(cat "$KIT_REPO/version")" = old || exit 3\n'
                               'mv "$KIT_CONF_DIR/upstream.git" "$KIT_CONF_DIR/offline" || exit 4\n' + MANAGE)
        self.install.write_text('[ "$1" = --dry-run ] || test "$(cat "$KIT_REPO/version")" = new || exit 5\n' + INSTALL)
        r = self.upgrade('--interface', 'auto', KIT_REPO=str(self.repo))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.actions(), ['manage remove', 'install --yes --interface auto'])
        self.assertEqual(self.local_git(self.repo, 'rev-parse', 'HEAD'), target)

    def real_clone_behind_a_link(self):
        """A real clone, with the script reached through a link as the kit is installed."""
        self.clone()
        link = self.d / 'link'
        link.symlink_to(self.repo)
        self.script = link / 'upgrade.sh'

    def assert_index_untouched_by_dry_run(self, before):
        index = self.repo / '.git/index'
        self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), before)

    def assert_dry_run_refuses_dirty_tree(self):
        index = self.repo / '.git/index'
        before = index.read_bytes(), index.stat().st_mtime_ns
        r = self.upgrade('--dry-run')
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('git stash', r.stderr)
        self.assertEqual(self.actions(), [])
        self.assert_index_untouched_by_dry_run(before)

    def test_real_modified_file_is_refused_and_the_index_stays(self):
        self.real_clone_behind_a_link()
        (self.repo / 'version').write_text('edited\n')
        self.assert_dry_run_refuses_dirty_tree()

    def test_real_staged_change_is_refused_and_the_index_stays(self):
        self.real_clone_behind_a_link()
        (self.repo / 'version').write_text('edited\n')
        self.local_git(self.repo, 'add', 'version')
        self.assert_dry_run_refuses_dirty_tree()

    def test_real_untracked_file_is_not_a_change(self):
        self.real_clone_behind_a_link()
        (self.repo / 'notes.txt').write_text('local, never committed\n')
        index = self.repo / '.git/index'
        before = index.read_bytes(), index.stat().st_mtime_ns
        r = self.upgrade('--dry-run')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.actions(), [])
        self.assert_index_untouched_by_dry_run(before)


if __name__ == '__main__':
    unittest.main()
