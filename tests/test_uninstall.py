"""uninstall.sh: removes exactly the kit's marked hosts lines, then the service — offline sandbox only."""
import os
import subprocess
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

UNINSTALL = Path(__file__).resolve().parent.parent / 'uninstall.sh'
HOST, IP = 'host.example.invalid', '100.100.1.2'
PIN = f'# tailnet-awg-kit: имя сервера для работы под AmneziaVPN\n{IP} {HOST}'


class Uninstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        b = d / 'bin'
        b.mkdir()
        self.conf_dir = d / 'conf'
        self.conf_dir.mkdir()
        self.hosts = d / 'hosts'
        self.hosts.write_text(f'127.0.0.1 localhost\n\n{PIN}\n')
        shutil.copy(UNINSTALL.with_name('config.py'), d / 'config.py')
        self.config = self.conf_dir / 'local.conf'
        self.config.write_text(f'HOST={HOST}\nPORT=443\nPEER_IP={IP}\n')
        self.manage = d / 'manage.sh'
        self.manage.write_text('#!/bin/sh\nprintf "manage %s\\n" "$*" >> "$KIT_CONF_DIR/calls"\n')
        self.manage.chmod(0o755)
        # The script lives next to relay/manage.sh in the repository; the sandbox needs the same layout.
        (d / 'relay').mkdir()
        (d / 'relay' / 'manage.sh').write_text('#!/bin/sh\nprintf "realmanage %s\\n" "$*" >> "$KIT_CONF_DIR/calls"\n')
        (d / 'relay' / 'manage.sh').chmod(0o755)
        (d / 'tools').mkdir()
        (d / 'tools' / 'msg.sh').write_text((Path(__file__).resolve().parent.parent / 'tools' / 'msg.sh').read_text())
        self.autostart = d / 'awg-autostart.sh'
        self.autostart.write_text('#!/bin/sh\n[ "$1" = check-absent ] && exit "${AUTOSTART_ABSENT_RC:-3}"\n'
                                  'printf "autostart %s\\n" "$*" >> "$KIT_CONF_DIR/calls"\n')
        self.autostart.chmod(0o755)
        self.script = d / 'uninstall.sh'
        self.script.write_text(UNINSTALL.read_text().replace('/usr/bin/python3', sys.executable))
        (b / 'uname').write_text('#!/bin/sh\nprintf Darwin\n')
        (b / 'id').write_text('#!/bin/sh\n[ "$1" = -u ] && { printf "%s\\n" "${ID_UID:-501}"; exit 0; }; exit 1\n')
        (b / 'sudo').write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$KIT_CONF_DIR/calls"\n'
                                'if [ "$4" = unpin-apply ]; then\n'
                                '  [ -z "$EDIT_HOSTS" ] || printf "# changed\\n" >> "$KIT_HOSTS_FILE"\n'
                                '  exec "$@"\nfi\n'
                                'exit "${SUDO_RC:-0}"\n')
        for f in b.iterdir():
            f.chmod(0o755)
        self.env = {**os.environ, 'PATH': f"{b}:{os.environ['PATH']}", 'KIT_TEST': '1', 'KIT_LANG': 'ru',
                    'KIT_CONF_DIR': str(self.conf_dir), 'KIT_HOSTS_FILE': str(self.hosts), 'KIT_MANAGE': str(self.manage)}
        self.calls = self.conf_dir / 'calls'

    def run_uninstall(self, *args, **env):
        return subprocess.run(['sh', str(self.script), *args], capture_output=True, text=True,
                              env={**self.env, **env}, timeout=20)

    def calls_text(self):
        return self.calls.read_text() if self.calls.exists() else ''

    def test_autostart_failure_preserves_pin_and_relay(self):
        before = self.hosts.read_bytes()
        self.assertEqual(self.run_uninstall(SUDO_RC='5').returncode, 4)
        self.assertIn('awg-autostart.sh remove', self.calls_text())
        self.assertNotIn('unpin-apply', self.calls_text())
        self.assertNotIn('manage.sh remove', self.calls_text())
        self.assertEqual(self.hosts.read_bytes(), before)

    def test_dry_run_shows_lines_and_changes_nothing(self):
        before = self.hosts.read_text()
        r = self.run_uninstall('--dry-run')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(PIN.splitlines()[0], r.stdout)
        self.assertIn(f'{IP} {HOST}', r.stdout)
        self.assertIn('awg-autostart.sh remove', r.stdout)
        self.assertIn('manage.sh remove', r.stdout)
        self.assertEqual(self.hosts.read_text(), before)
        self.assertEqual(self.calls_text(), '')

    def test_preview_names_the_autostart_state(self):
        # present (rc 3): the remove line; absent (rc 0): says so; unknown: still plans the idempotent remove
        r = self.run_uninstall('--dry-run')
        self.assertIn('awg-autostart.sh remove', r.stdout)
        r = self.run_uninstall('--dry-run', AUTOSTART_ABSENT_RC='0')
        self.assertIn('Автозапуск уже отсутствует.', r.stdout)
        self.assertNotIn('awg-autostart.sh remove', r.stdout)
        r = self.run_uninstall('--dry-run', AUTOSTART_ABSENT_RC='1')
        self.assertIn('Состояние автозапуска не подтверждено', r.stdout)
        self.assertIn('awg-autostart.sh remove', r.stdout)
        self.assertEqual(self.calls_text(), '')  # the probe is read-only and leaves no record

    def test_preview_with_read_only_hosts_directory(self):
        etc = self.hosts.parent / 'etc'
        etc.mkdir()
        target = etc / 'hosts'
        before = self.hosts.read_bytes()
        target.write_bytes(before)
        etc.chmod(0o555)
        self.addCleanup(etc.chmod, 0o755)
        r = self.run_uninstall('--dry-run', KIT_HOSTS_FILE=str(target))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(PIN, r.stdout.replace('  ', ''))
        self.assertEqual(self.calls_text(), '')
        self.assertEqual(target.read_bytes(), before)

    def test_dry_run_without_markers_never_calls_sudo(self):
        self.hosts.write_text('127.0.0.1 localhost\n')
        r = self.run_uninstall('--dry-run')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls_text(), '')
        self.assertIn('manage.sh remove', r.stdout)

    def test_removes_only_marked_lines_and_runs_manage(self):
        self.hosts.write_text(f'127.0.0.1 localhost\n8.8.8.8 other\n\n{PIN}\n1.2.3.4 later\n')
        r = self.run_uninstall()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.hosts.read_text(), '127.0.0.1 localhost\n8.8.8.8 other\n1.2.3.4 later\n')
        calls = self.calls_text()
        self.assertLess(calls.index(f'sh {self.autostart} remove'), calls.index('unpin-apply'))
        self.assertLess(calls.index(f'sh {self.autostart} remove'), calls.index(f'sh {self.manage} remove'))
        self.assertIn(f'sh {self.manage} remove', calls)

    def test_trailing_marker_variant_is_removed(self):
        self.hosts.write_text(f'127.0.0.1 localhost\n{IP} {HOST} # tailnet-awg-kit\n')
        self.run_uninstall()
        self.assertEqual(self.hosts.read_text(), '127.0.0.1 localhost\n')

    def test_ambiguous_markers_stop_before_sudo(self):
        marker = PIN.splitlines()[0]
        for text in ('# tailnet-awg-kit: pin\n# a user comment', marker, marker + '\n\n192.0.2.7 printer',
                     marker + '\n::1 localhost', PIN + ' alias', PIN.replace(IP, '100.100.1.3'),
                     PIN.replace(HOST, 'another.invalid'), PIN + '\n' + PIN,
                     '192.0.2.7 printer # tailnet-awg-kit', PIN + ' # hand edited'):
            with self.subTest(text=text):
                before = ('127.0.0.1 localhost\n' + text + '\n').encode()
                self.hosts.write_bytes(before)
                for args in ((), ('--dry-run',)):
                    r = self.run_uninstall(*args)
                    self.assertEqual(self.hosts.read_bytes(), before)
                    self.assertEqual(self.calls_text(), '')
                    self.assertNotEqual(r.returncode, 0)

    def test_missing_config_does_not_authorize_unpin(self):
        self.config.unlink()
        before = self.hosts.read_bytes()
        r = self.run_uninstall()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.calls_text(), '')
        self.assertEqual(self.hosts.read_bytes(), before)

    def test_edit_during_elevation_is_not_overwritten(self):
        before = self.hosts.read_bytes()
        r = self.run_uninstall(EDIT_HOSTS='1')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn('manage.sh remove', self.calls_text())
        self.assertEqual(self.hosts.read_bytes(), before + b'# changed\n')

    def test_unrelated_bytes_survive(self):
        prefix = b'# personal\xff\r\n \t\n\n'
        suffix = b'::1 localhost'
        self.hosts.write_bytes(prefix + b'\n' + PIN.encode() + b'\n' + suffix)
        r = self.run_uninstall()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.hosts.read_bytes(), prefix + suffix)

    def test_nothing_marked_is_a_noop(self):
        self.hosts.write_text('127.0.0.1 localhost\n')
        r = self.run_uninstall()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('нечего удалять', r.stdout)
        self.assertNotIn('unpin-apply', self.calls_text())
        self.assertIn('remove', self.calls_text())

    def test_refuses_symlink_and_root(self):
        real = self.hosts.with_name('hosts.real')
        real.write_text(self.hosts.read_text())
        self.hosts.unlink()
        self.hosts.symlink_to(real)
        r = self.run_uninstall()
        self.assertEqual(r.returncode, 1)
        self.assertIn('вручную', r.stderr + r.stdout)
        self.assertEqual(self.calls_text(), '')
        self.hosts.unlink()
        self.hosts.write_text(f'127.0.0.1 localhost\n{PIN}\n')
        r = self.run_uninstall(ID_UID='0')
        self.assertEqual(r.returncode, 1)
        self.assertIn('без sudo', r.stderr)

    def test_language_follows_kit_lang(self):
        self.hosts.write_text('127.0.0.1 localhost\n')
        r = self.run_uninstall(KIT_LANG='en', LANG='en_US.UTF-8')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('Nothing to remove', r.stdout)
        self.assertNotRegex(r.stdout, '[\u0400-\u04ff]')
        r = self.run_uninstall('--help', KIT_LANG='en')
        self.assertEqual(r.returncode, 0)
        self.assertIn('Usage: sh uninstall.sh [--dry-run]', r.stdout)
        self.assertNotRegex(r.stdout, '[\u0400-\u04ff]')

    def test_bad_option_prints_usage_and_exits_2(self):
        r = self.run_uninstall('--bogus')
        self.assertEqual(r.returncode, 2)
        self.assertIn('Использование', r.stderr)

    def kit_sudo_calls(self):
        """Every elevation that starts a kit script, as typed: the unpin step prints no messages."""
        return ['sudo ' + line for line in self.calls_text().splitlines() if line.startswith('KIT_LANG=')]

    # (environment, resolved language); the third case is outside the catalog and falls back to the ru_* locale.
    LANG_CASES = (({'KIT_LANG': 'ru'}, 'ru'), ({'KIT_LANG': 'en'}, 'en'),
                  ({'KIT_LANG': 'de', 'LANG': 'ru_RU.UTF-8', 'LC_ALL': '', 'LC_MESSAGES': ''}, 'ru'))
    TEXTS = {'ru': ('БУДЕТ', 'Дальше', 'не подтверждено', 'Повтори'),
             'en': ('Would run', 'Next', 'not confirmed', 'Retry')}

    def test_sudo_calls_and_previews_carry_the_selected_language(self):
        # sudo resets the environment: the language chosen here reaches a child only in the command line.
        # The preview names exactly the commands that are then run; the test seams stand in for the kit scripts.
        for env, lang in self.LANG_CASES:
            would, next_step, _, _ = self.TEXTS[lang]
            with self.subTest(**env):
                self.calls.unlink(missing_ok=True)
                preview = self.run_uninstall('--dry-run', **env)
                self.assertEqual(preview.returncode, 0, preview.stderr)
                self.assertEqual(self.calls_text(), '')
                shown = [line.split(': ', 1)[1] for line in preview.stdout.splitlines() if ': sudo ' in line]
                self.assertIn(would, preview.stdout)
                r = self.run_uninstall(**env)
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                self.assertIn(next_step, r.stdout)
                calls = [call.replace(f' {self.autostart} ', ' awg-autostart.sh ').replace(f' {self.manage} ', ' relay/manage.sh ')
                         for call in self.kit_sudo_calls()]
                self.assertEqual(calls, shown)
                self.assertEqual(shown, [f'sudo KIT_LANG={lang} sh awg-autostart.sh remove',
                                         f'sudo KIT_LANG={lang} sh relay/manage.sh remove'])

    def test_unconfirmed_autostart_state_names_the_command_with_the_language(self):
        for env, lang in self.LANG_CASES:
            with self.subTest(**env):
                r = self.run_uninstall('--dry-run', AUTOSTART_ABSENT_RC='5', **env)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(self.TEXTS[lang][2], r.stdout)
                self.assertIn(f': sudo KIT_LANG={lang} sh awg-autostart.sh remove', r.stdout)
                self.assertEqual(self.calls_text(), '')

    def test_retry_hint_after_failed_autostart_removal_names_the_language(self):
        before = self.hosts.read_bytes()
        for env, lang in self.LANG_CASES:
            with self.subTest(**env):
                self.calls.unlink(missing_ok=True)
                r = self.run_uninstall(SUDO_RC='5', **env)
                self.assertEqual(r.returncode, 4)
                self.assertIn(f'{self.TEXTS[lang][3]}: sudo KIT_LANG={lang} sh awg-autostart.sh remove', r.stderr)
                self.assertEqual(self.kit_sudo_calls(), [f'sudo KIT_LANG={lang} sh {self.autostart} remove'])
                self.assertEqual(self.hosts.read_bytes(), before)
        # The same retry hint when the autostart script itself is missing from the checkout.
        for env, lang in self.LANG_CASES:
            with self.subTest(script='missing', **env):
                self.calls.unlink(missing_ok=True)
                self.autostart.unlink(missing_ok=True)
                r = self.run_uninstall(**env)
                self.assertEqual(r.returncode, 4)
                self.assertIn(f'{self.TEXTS[lang][3]}: sudo KIT_LANG={lang} sh awg-autostart.sh remove', r.stderr)
                self.assertEqual(self.calls_text(), '')


if __name__ == '__main__':
    unittest.main()
