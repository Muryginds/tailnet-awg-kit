"""uninstall.sh: removes exactly the kit's marked hosts lines, then the service — offline sandbox only."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

UNINSTALL = Path(__file__).with_name('uninstall.sh')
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
        self.script = UNINSTALL
        self.manage = d / 'manage.sh'
        self.manage.write_text('#!/bin/sh\nprintf "manage %s\\n" "$*" >> "$KIT_CONF_DIR/calls"\n')
        self.manage.chmod(0o755)
        # The script lives next to relay/manage.sh in the repository; the sandbox needs the same layout.
        (d / 'relay').mkdir()
        (d / 'relay' / 'manage.sh').write_text('#!/bin/sh\nprintf "realmanage %s\\n" "$*" >> "$KIT_CONF_DIR/calls"\n')
        (d / 'relay' / 'manage.sh').chmod(0o755)
        (d / 'tools').mkdir()
        (d / 'tools' / 'msg.sh').write_text(Path(__file__).with_name('tools').joinpath('msg.sh').read_text())
        self.script = d / 'uninstall.sh'
        self.script.write_text(UNINSTALL.read_text())
        (b / 'uname').write_text('#!/bin/sh\nprintf Darwin\n')
        (b / 'id').write_text('#!/bin/sh\n[ "$1" = -u ] && { printf "%s\\n" "${ID_UID:-501}"; exit 0; }; exit 1\n')
        (b / 'sudo').write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$KIT_CONF_DIR/calls"\n'
                                'if [ "$1" = /usr/bin/install ]; then shift $(($# - 2)); cp "$1" "$2"; exit 0; fi\n'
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

    def test_dry_run_shows_lines_and_changes_nothing(self):
        before = self.hosts.read_text()
        r = self.run_uninstall('--dry-run')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(PIN.splitlines()[0], r.stdout)
        self.assertIn(f'{IP} {HOST}', r.stdout)
        self.assertIn('manage.sh remove', r.stdout)
        self.assertEqual(self.hosts.read_text(), before)
        self.assertEqual(self.calls_text(), '')

    def test_removes_only_marked_lines_and_runs_manage(self):
        self.hosts.write_text(f'127.0.0.1 localhost\n8.8.8.8 other\n\n{PIN}\n1.2.3.4 later\n')
        r = self.run_uninstall()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.hosts.read_text(), '127.0.0.1 localhost\n8.8.8.8 other\n1.2.3.4 later\n')
        calls = self.calls_text()
        self.assertLess(calls.index('/usr/bin/install'), calls.index('remove'))
        self.assertIn(f'sh {self.manage} remove', calls)

    def test_trailing_marker_variant_is_removed(self):
        self.hosts.write_text(f'127.0.0.1 localhost\n{IP} {HOST} # tailnet-awg-kit\n')
        self.run_uninstall()
        self.assertEqual(self.hosts.read_text(), '127.0.0.1 localhost\n')

    def test_marker_without_pin_line_keeps_the_next_line(self):
        self.hosts.write_text('127.0.0.1 localhost\n# tailnet-awg-kit: pin\n# a user comment\n')
        self.run_uninstall()
        self.assertEqual(self.hosts.read_text(), '127.0.0.1 localhost\n# a user comment\n')

    def test_nothing_marked_is_a_noop(self):
        self.hosts.write_text('127.0.0.1 localhost\n')
        r = self.run_uninstall()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('нечего удалять', r.stdout)
        self.assertNotIn('/usr/bin/install', self.calls_text())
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


if __name__ == '__main__':
    unittest.main()
