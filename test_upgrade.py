"""upgrade.sh: remove the service with its own files, git pull --ff-only, then sh install.sh --yes; never from another tree."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

UPGRADE = Path(__file__).with_name('upgrade.sh')
MSG = Path(__file__).with_name('tools') / 'msg.sh'
SYNC = Path(__file__).with_name('relay') / 'sync.py'
SERVER = 'demo.invalid:9443:100.100.1.2'
GIT = '''#!/bin/sh
# stand-in for git: the read-only checks answer from the environment; pull is recorded.
printf '%s\\n' "git $*" >> "$KIT_CONF_DIR/git.log"
case $1 in -C) shift 2;; esac
case $1 in
  rev-parse) [ "${GIT_TREE_RC:-0}" = 0 ] && printf '%s\\n' "${GIT_TREE_OUT-true}"; exit "${GIT_TREE_RC:-0}";;
  diff) case "$*" in *--cached*) exit "${GIT_CACHED_RC:-${GIT_DIFF_RC:-0}}";; esac
        exit "${GIT_DIFF_RC:-0}";;
  pull) printf '%s\\n' "git $*" >> "$KIT_CONF_DIR/calls"; exit "${GIT_PULL_RC:-0}";;
  *) exit 99;;
esac
'''
MANAGE = '#!/bin/sh\nprintf "%s\\n" "manage $*" >> "$KIT_CONF_DIR/calls"\nexit "${MANAGE_RC:-0}"\n'
INSTALL = '#!/bin/sh\nprintf "%s\\n" "install $*" >> "$KIT_CONF_DIR/calls"\nexit "${INSTALL_RC:-0}"\n'
SUDO = '#!/bin/sh\n[ -n "${SUDO_RC:-}" ] && exit "$SUDO_RC"\nexec "$@"\n'


class Upgrade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = self.d = Path(tmp.name)
        (d / 'bin').mkdir()
        (d / 'tools').mkdir()
        (d / 'relay').mkdir()
        self.script = d / 'upgrade.sh'
        self.script.write_text(UPGRADE.read_text())
        shutil.copy(MSG, d / 'tools/msg.sh')
        shutil.copy(SYNC, d / 'relay/sync.py')
        self.calls = d / 'calls'
        self.installed = d / 'installed.py'
        self.manage = d / 'manage.sh'
        self.install = d / 'install.sh'
        self.git = d / 'git'
        self.manage.write_text(MANAGE)
        self.install.write_text(INSTALL)
        self.git.write_text(GIT)
        tools = {'sudo': SUDO, 'id': '#!/bin/sh\nprintf "%s\\n" "${ID_U:-501}"\n', 'uname': '#!/bin/sh\nprintf Darwin\n'}
        for name, text in tools.items():
            (d / 'bin' / name).write_text(text)
        for f in [d / 'bin' / name for name in tools] + [self.manage, self.install, self.git]:
            f.chmod(0o755)
        base = {k: v for k, v in os.environ.items() if not k.startswith(('KIT_', 'GIT_'))}
        self.env = {**base, 'PATH': f"{d / 'bin'}:{os.environ['PATH']}", 'KIT_CONF_DIR': str(d), 'KIT_TEST': '1', 'KIT_LANG': 'ru',
                    'KIT_INSTALLED_SYNC': str(self.installed), 'KIT_MANAGE': str(self.manage),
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

    def reset(self):
        for name in ('calls', 'git.log'):
            (self.d / name).unlink(missing_ok=True)

    def install_identical(self):
        shutil.copy(self.d / 'relay/sync.py', self.installed)

    def install_foreign(self):
        self.installed.write_text((self.d / 'relay/sync.py').read_text() + '# another build\n')

    def test_identical_tree_removes_pulls_and_installs(self):
        self.install_identical()
        r = self.upgrade()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.actions(), ['manage remove', 'git pull --ff-only', 'install --yes'])
        self.assertEqual(self.git_calls()[-1], f'git -C {self.d} pull --ff-only')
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
                self.assertEqual([c for c in self.git_calls() if ' pull ' in c], [])

    def test_no_installed_service_skips_remove(self):
        r = self.upgrade()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.actions(), ['git pull --ff-only', 'install --yes'])
        self.assertIn('Установленная служба: не найдена (шаг 1 пропускается).', r.stdout)

    def test_pull_failure_keeps_files_and_explains(self):
        self.install_identical()
        r = self.upgrade(GIT_PULL_RC='1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('sh install.sh --yes', r.stderr)
        self.assertIn('уже удалена', r.stderr)
        self.assertEqual(self.actions(), ['manage remove', 'git pull --ff-only'])

    def test_pull_failure_without_a_service_does_not_claim_removal(self):
        r = self.upgrade(GIT_PULL_RC='1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('sh install.sh --yes', r.stderr)
        self.assertIn('Ничего не удалено', r.stderr)
        self.assertEqual(self.actions(), ['git pull --ff-only'])

    def test_dirty_tree_is_refused(self):
        self.install_identical()
        r = self.upgrade(GIT_DIFF_RC='1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('git stash', r.stderr)
        self.assertEqual(self.actions(), [])
        self.assertEqual(self.git_calls()[-1], f'git -C {self.d} diff --quiet --exit-code')

    def test_staged_changes_are_refused_too(self):
        self.install_identical()
        r = self.upgrade(GIT_CACHED_RC='1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('git stash', r.stderr)
        self.assertEqual(self.git_calls()[-1], f'git -C {self.d} diff --quiet --exit-code --cached')
        self.assertEqual(self.actions(), [])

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

    def test_remove_failure_stops_before_pull(self):
        self.install_identical()
        r = self.upgrade(MANAGE_RC='3')
        self.assertEqual(r.returncode, 3)
        self.assertIn('ничего не изменено', r.stderr)
        self.assertEqual(self.actions(), ['manage remove'])
        self.assertTrue(self.installed.exists())

    def test_sudo_failure_is_reported_the_same_way(self):
        self.install_identical()
        r = self.upgrade(SUDO_RC='1')
        self.assertEqual(r.returncode, 1)
        self.assertIn('ничего не изменено', r.stderr)
        self.assertEqual(self.actions(), [])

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

    def test_dry_run_changes_nothing(self):
        self.install_identical()
        r = self.upgrade('--dry-run')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for needle in ('1. Удалить службу обходных маршрутов к реле (sudo).', '2. Обновить файлы: git pull --ff-only.',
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
        probe = subprocess.run(['git', '-C', str(self.d), 'rev-parse', '--is-inside-work-tree'], capture_output=True)
        if probe.returncode == 0:
            self.skipTest('the sandbox is inside a git checkout')
        r = self.upgrade(KIT_TEST='0')
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.git_calls(), [])  # the stand-in was ignored: the real git refused the sandbox


if __name__ == '__main__':
    unittest.main()
