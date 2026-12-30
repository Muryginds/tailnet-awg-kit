"""install.sh: dry-run changes nothing; a real run writes local.conf, pins hosts, never needs sudo when the daemon exists."""
import json
import os
import pty
import stat
import sys
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

INSTALL = Path(__file__).resolve().parent.parent / 'install.sh'
HOST, PORT, IP = 'server.tail1234.ts.net', '9443', '100.100.1.2'
STATUS = {"BackendState": "Running", "Self": {"Online": True, "TailscaleIPs": ["100.64.0.1/32"]}, "Health": []}
PLAN = 'healthy=1 stale-owned=0 stale-unmanaged=0 stale-unverified=0 conflicts=0 unknown=0 absent=0 other-path=0'


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / 'bin').mkdir()
        self.hosts = d / 'hosts'
        self.hosts.write_text('127.0.0.1 localhost\n')
        self.conf_dir = d / 'conf'
        self.conf_dir.mkdir()
        (d / 'fake-sync').write_text('#!/bin/sh\nprintf "en0: 1 IPv4 relay addresses via 192.168.1.1; no changes\\n%s\\n" "$PLAN"\n')
        (d / 'fake-sync').chmod(0o755)
        b = d / 'bin'
        self.script = d / 'install.sh'
        self.script.write_text(INSTALL.read_text().replace('/usr/bin/python3', sys.executable))
        for name in ('kit.sh', 'config.py', 'profile.py'):
            if (INSTALL.parent / name).exists():
                shutil.copy(INSTALL.parent / name, d / name)
        if (INSTALL.parent / 'tools/msg.sh').exists():
            (d / 'tools').mkdir(exist_ok=True)
            shutil.copy(INSTALL.parent / 'tools/msg.sh', d / 'tools/msg.sh')
        (b / 'uname').write_text('#!/bin/sh\nprintf Darwin\n')
        (d / 'awg-autostart.sh').write_text('case "$*" in check-compatible) exit "${COMPAT_RC:-0}";;\n'
                                          '"install --dry-run") exit "${AUTO_RC:-0}";; *) exit 91;; esac\n')
        (b / 'sudo').write_text('#!/bin/sh\n[ -n "$SUDO_RC" ] || exit 88\nprintf "%s\\n" "$*" >> "$KIT_CONF_DIR/calls"\nexit "$SUDO_RC"\n')
        (b / 'tailscale').write_text('#!/bin/sh\ncase "$1" in status) printf "%s" "$STATUS_JSON";; debug) printf "{}";; *) :;; esac\n')
        (b / 'launchctl').write_text('#!/bin/sh\nprintf "last exit code = %s\\n" "${LAST_EXIT:-0}"\nexit "${LAUNCHCTL_RC:-113}"\n')
        (b / 'route').write_text('#!/bin/sh\nip=$3; v="ROUTE_$(printf %s "$ip" | tr . _)"; printf "   route to: %s\\n  interface: %s\\n" "$ip" "$(printenv "$v" || echo en0)"\n')
        (b / 'ifconfig').write_text('#!/bin/sh\n[ "$1" = utun6 ] && printf "inet 100.64.0.1 netmask 0xffffffff\\n"\n')
        (b / 'netstat').write_text('#!/bin/sh\nprintf "Routing tables\\n\\nInternet:\\n"\n')
        (b / 'dig').write_text('#!/bin/sh\nprintf "203.0.113.53\\n"\n')
        (b / 'curl').write_text('#!/bin/sh\nprintf "302"\n')
        for f in b.iterdir():
            f.chmod(0o755)
        self.env = {**os.environ, 'PATH': f"{b}:{os.environ['PATH']}", 'KIT_CONF_DIR': str(self.conf_dir),
                    'KIT_TEST_TS': str(b / 'tailscale'),
                    'KIT_HOSTS_FILE': str(self.hosts), 'KIT_TEST': '1', 'KIT_LANG': 'ru', 'KIT_SYNC': str(d / 'fake-sync'), 'KIT_AWG': 'off',
                    'ROUTE_100_100_1_2': 'utun6', 'STATUS_JSON': json.dumps(STATUS), 'PLAN': PLAN}
        self.server = f'{HOST}:{PORT}:{IP}'

    def install(self, *args, **env):
        return subprocess.run(['sh', str(self.script), '--yes', *args], capture_output=True, text=True, env={**self.env, **env})

    def test_pf_requires_one_tunnel_and_reaches_the_manager(self):
        for args in (('--pf',), ('--pf', '--dry-run'), ('--pf', 'en1'), ('--pf', 'utun'),
                     ('--pf', 'utun1x'), ('--pf', 'utun1', '--pf', 'utun2')):
            with self.subTest(args=args):
                self.assertEqual(self.install(*args, SUDO_RC='0').returncode, 2)
                self.assertEqual(list(self.conf_dir.iterdir()), [])
        args = ('--pf', 'utun14', '--adopt-stale', '--interface', 'en3')
        for flags in (('--dry-run',), ()):
            r = self.install(*args, *flags, SUDO_RC='0', KIT_LANG='en')
            self.assertEqual(r.returncode, 0 if flags else 4, r.stderr)
            calls = self.conf_dir / 'calls'
            self.assertEqual(calls.exists(), not flags)
            self.assertIn('install en3 --pf utun14 --adopt-stale', r.stdout if flags else calls.read_text())

    def test_slow_status_never_reaches_writes(self):
        stub = Path(self.env['KIT_TEST_TS'])
        stub.write_text('#!/bin/sh\nexec /bin/sleep 5\n')
        before = self.hosts.read_bytes()
        p = subprocess.run(['sh', self.script, '--server', self.server, '--yes'],
                           capture_output=True, text=True, timeout=12,
                           env={**self.env, 'SUDO_RC': '0', 'KIT_LANG': 'en'})
        self.assertEqual(list(self.conf_dir.iterdir()), [])
        self.assertEqual(self.hosts.read_bytes(), before)
        self.assertEqual(p.returncode, 1)
        self.assertIn('timed out', p.stderr)
        self.assertNotIn('Traceback', p.stderr)

    def test_pinned_server_change_preserves_removable_state(self):
        from test_uninstall import Uninstall
        old = self.hosts.read_bytes()
        for _ in range(2):
            p = self.install('--server', self.server, LAUNCHCTL_RC='0')
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(self.hosts.read_bytes().count(b'# tailnet-awg-kit'), 1)
        pin = self.hosts.read_bytes()
        conf = self.conf_dir / 'local.conf'
        snapshot = conf.read_bytes(), conf.stat().st_mtime_ns
        for new in ('second.example.invalid:443:100.100.1.3', self.server.upper()):
            for opts in (('--dry-run',), ()):
                p = self.install('--server', new, *opts, SUDO_RC='0', KIT_LANG='en')
                self.assertEqual((conf.read_bytes(), conf.stat().st_mtime_ns), snapshot)
                self.assertEqual(self.hosts.read_bytes(), pin)
                self.assertFalse((self.conf_dir / 'calls').exists())
                self.assertEqual(p.returncode, 2, p.stdout)
                self.assertIn('/etc/hosts', p.stderr)
        removal = Uninstall()
        self.addCleanup(removal.doCleanups)
        removal.setUp()
        for opts in (('--dry-run',), ()):
            p = removal.run_uninstall(*opts, KIT_CONF_DIR=str(self.conf_dir), KIT_HOSTS_FILE=str(self.hosts))
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(self.hosts.read_bytes(), pin if opts else old)

    def test_profile_preflight_precedes_every_write(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        folder = Path(outside.name)
        src, out = folder / 'test.CONF', folder / 'test-split.conf'
        before = self.hosts.read_bytes()
        def attempt(*args):
            return self.install('--server', self.server, '--awg-conf', str(src), *args,
                                LAUNCHCTL_RC='0', SUDO_RC='0')
        for state in ('missing', 'invalid', 'occupied', 'dangling', 'readonly'):
            if state == 'invalid':
                src.write_text('[Peer]\n')
            if state == 'occupied':
                src.write_text('[Peer]\nAllowedIPs = 0.0.0.0/0\n')
                out.write_text('keep')
            if state == 'dangling':
                out.unlink()
                out.symlink_to(folder / 'missing')
            if state == 'readonly':
                out.unlink()
                folder.chmod(0o555)
                self.addCleanup(folder.chmod, 0o700)
            for opts in (('--dry-run',), ()):
                with self.subTest(state=state, opts=opts):
                    p = attempt(*opts)
                    self.assertEqual(list(self.conf_dir.iterdir()), [])
                    self.assertEqual(self.hosts.read_bytes(), before)
                    self.assertEqual(p.returncode, 2, p.stdout)
                    self.assertTrue(p.stderr)
                    if state == 'occupied':
                        self.assertEqual(out.read_text(), 'keep')
                    if state == 'dangling':
                        self.assertTrue(out.is_symlink())
        folder.chmod(0o700)
        self.assertEqual(attempt('--dry-run').returncode, 0)
        self.assertFalse(out.exists())
        self.assertEqual(attempt().returncode, 0)
        self.assertIn('AllowedIPs', out.read_text())
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)

    def test_missing_values_never_consume_flags_or_write(self):
        before = self.hosts.read_bytes()
        for opt in ('--awg-conf', '--server', '--interface'):
            for args in ((opt, '--dry-run'), ('--dry-run', opt), (opt, ''), (opt, '--yes')):
                for flags in ([], ['--yes']):
                    with self.subTest(args=args, flags=flags):
                        p = subprocess.run(['sh', self.script, *flags, '--server', self.server, *args],
                                           stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                           env={**self.env, 'SUDO_RC': '0', 'KIT_LANG': 'en'})
                        self.assertEqual(list(self.conf_dir.iterdir()), [])
                        self.assertEqual(self.hosts.read_bytes(), before)
                        self.assertEqual(p.returncode, 2)
                        self.assertIn('Usage:', p.stderr)

    def test_preflight_refuses_missing_test_cli_even_with_a_working_path(self):
        r = self.install('--dry-run', KIT_TEST_TS=str(self.hosts.parent / 'missing'))
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.conf_dir / 'calls').exists())

    def test_install_command_and_plan_use_resolved_language(self):
        cases = (({'KIT_LANG': 'ru'}, 'ru'), ({'KIT_LANG': 'en'}, 'en'),
                 ({'KIT_LANG': 'de', 'LANG': 'ru_RU.UTF-8', 'LC_ALL': '', 'LC_MESSAGES': ''}, 'ru'))
        for env, lang in cases:
            with self.subTest(lang=lang, **env):
                plan = self.install('--dry-run', '--server', self.server, **env)
                self.assertEqual(plan.returncode, 0, plan.stderr)
                self.assertIn(f'sudo KIT_LANG={lang} sh relay/manage.sh install auto', plan.stdout)
                self.install('--server', self.server, SUDO_RC='0', **env)
                calls = (self.conf_dir / 'calls').read_text().splitlines()
                self.assertEqual(calls[-1], f'KIT_LANG={lang} sh {self.script.parent}/relay/manage.sh install auto')

    def test_autostart_command_and_call_carry_the_selected_language(self):
        # The optional job is registered through sudo too; its language travels in the command line.
        # With the daemon reported as loaded the final verification passes and the daemon is not reinstalled.
        # The third case is outside the catalog and falls back to the ru_* locale.
        for env, lang in (({'KIT_LANG': 'ru'}, 'ru'), ({'KIT_LANG': 'en'}, 'en'),
                          ({'KIT_LANG': 'de', 'LANG': 'ru_RU.UTF-8', 'LC_ALL': '', 'LC_MESSAGES': ''}, 'ru')):
            with self.subTest(**env):
                (self.conf_dir / 'calls').unlink(missing_ok=True)
                plan = self.install('--dry-run', '--awg-autostart', '--server', self.server, **env)
                self.assertEqual(plan.returncode, 0, plan.stderr)
                self.assertIn(f'sudo KIT_LANG={lang} sh awg-autostart.sh install', plan.stdout)
                r = self.install('--awg-autostart', '--server', self.server, SUDO_RC='0', LAUNCHCTL_RC='0', **env)
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                self.assertEqual((self.conf_dir / 'calls').read_text().splitlines(), [
                    f'KIT_LANG={lang} sh {self.script.parent}/awg-autostart.sh install'])

    def test_interactive_daemon_confirmation(self):
        # Real terminal input: decline boot job, HTTPS and help before the daemon question.
        for reply, accept in [('ДА', True), (' дА ', True), ('Yes', True), ('\tyEs ', True),
                              ('Y', True), ('да', True), ('д', False), ('Д', False),
                              ('дa', False), ('y es', False), ('yes!', False), ('', False),
                              ('нет', False), ('   ', False), ('\x04', False)]:
            with self.subTest(reply=reply):
                master, slave = pty.openpty()
                try:
                    last = reply if reply == '\x04' else reply + '\n'
                    os.write(master, ('n\nn\nn\n' + last).encode())
                    result = subprocess.run(['sh', self.script, '--dry-run'], stdin=slave,
                                            capture_output=True, text=True, env=self.env, timeout=15)
                finally:
                    os.close(master)
                    os.close(slave)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Установить демон', result.stdout)
                self.assertEqual('sudo KIT_LANG=ru sh relay/manage.sh install auto' in result.stdout, accept)
                self.assertEqual('пропущено: без демона' in result.stdout, not accept)
                self.assertEqual(list(self.conf_dir.iterdir()), [])

    def test_non_interactive_migration_fails_before_writes(self):
        result = subprocess.run(['sh', self.script, '--server', self.server, '--yes', '--migrate'],
                                stdin=subprocess.DEVNULL, env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.conf_dir / 'local.conf').exists())
        self.assertNotIn(HOST, self.hosts.read_text())

    def assert_unknown_service_stops_before_writes(self, *options):
        before = self.hosts.read_bytes()
        result = self.install('--server', self.server, *options, LAUNCHCTL_RC='5', SUDO_RC='0')
        self.assertEqual(self.hosts.read_bytes(), before)
        self.assertFalse((self.conf_dir / 'local.conf').exists())
        self.assertFalse((self.conf_dir / 'calls').exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('launchctl', result.stderr)
        self.assertIn('5', result.stderr)

    def test_unknown_service_status_stops_before_writes(self):
        self.assert_unknown_service_stops_before_writes()

    def test_unknown_service_status_blocks_adopt_stale_before_writes(self):
        self.assert_unknown_service_stops_before_writes('--adopt-stale')

    def test_unknown_service_status_on_recheck_blocks_install(self):
        (self.hosts.parent / 'bin/launchctl').write_text(
            '#!/bin/sh\n[ -e "$KIT_CONF_DIR/checked" ] && exit 5\n'
            'touch "$KIT_CONF_DIR/checked"\nexit 113\n')
        result = self.install('--adopt-stale', SUDO_RC='0')
        self.assertFalse((self.conf_dir / 'calls').exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('launchctl', result.stderr)
        self.assertIn('5', result.stderr)

    def test_existing_service_cannot_silently_change_policy(self):
        result = self.install('--adopt-stale', LAUNCHCTL_RC='0')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('verify: OK', result.stdout)

    def test_next_step_requires_both_route_checks_in_the_selected_language(self):
        for lang, label, count in [('ru', 'AWG', 'обе строки'), ('en', 'AmneziaVPN', 'both lines')]:
            with self.subTest(lang=lang):
                result = self.install(KIT_LANG=lang, KIT_AWG='on', LAUNCHCTL_RC='0')
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = result.stdout.splitlines()
                checks = [line for line in lines if line.startswith(f'[PASS] {label}:')]
                self.assertEqual(len(checks), 2)
                step, = [line for line in lines if line.strip().startswith('1.') and 'Sites' in line]
                self.assertIn(f'{count} [PASS] {label}:', step)
                for ip in ('192.200.0.105', '199.165.136.1'):
                    self.assertIn(ip, step)
                    self.assertTrue(any(ip in line for line in checks))

    def test_no_server_verifies_routes_without_config_or_hosts(self):
        before = self.hosts.read_bytes()
        for last, rc in [('0', 0), ('1', 4)]:
            result = self.install(LAUNCHCTL_RC='0', LAST_EXIT=last)
            self.assertEqual(result.returncode, rc, result.stdout + result.stderr)
            self.assertIn('[SKIP] HTTPS', result.stdout)
            self.assertFalse((self.conf_dir / 'local.conf').exists())
            self.assertEqual(before, self.hosts.read_bytes())

    def test_reuse_config_without_rewriting_or_pinning(self):
        conf = self.conf_dir / 'local.conf'
        conf.write_text(f'# keep\nHOST={HOST}\nPORT={PORT}\nPEER_IP={IP}\n')
        r = self.install(LAUNCHCTL_RC='0')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('[PASS] HTTPS', r.stdout)
        self.assertIn('# keep', conf.read_text())
        self.assertNotIn(HOST, self.hosts.read_text())

    def test_wrong_hosts_entry_blocks_second_pin(self):
        before = f'100.64.0.5 {HOST}\n'
        self.hosts.write_text(before)
        r = self.install('--server', self.server, LAUNCHCTL_RC='0')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.hosts.read_text(), before)
        self.assertFalse((self.conf_dir / 'local.conf').exists())

    def test_modes_and_explicit_expert_opt_in(self):
        safe = self.install('--dry-run', '--server', self.server)
        self.assertIn('рекомендовано', safe.stdout)
        self.assertNotIn('install auto --adopt-stale', safe.stdout)
        self.assertNotIn('verify: OK', safe.stdout)
        expert = self.install('--dry-run', '--server', self.server, '--adopt-stale')
        self.assertEqual(expert.returncode, 0, expert.stderr)
        self.assertIn('для опытных', expert.stdout)
        self.assertIn('install auto --adopt-stale', expert.stdout)

    def test_migration_is_explicit_and_never_automatic(self):
        r = self.install('--dry-run', '--server', self.server, '--migrate')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('install auto --migrate', r.stdout)
        self.assertNotIn('--adopt-stale', r.stdout)

    def test_dry_run_changes_nothing(self):
        r = self.install('--dry-run', '--server', self.server)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for needle in ('local.conf', f'HOST={HOST}', '/etc/hosts', IP, '192.200.0.0/24', 'manage.sh', 'kit.sh verify'):
            self.assertIn(needle, r.stdout)
        self.assertFalse((self.conf_dir / 'local.conf').exists())
        self.assertEqual(self.hosts.read_text(), '127.0.0.1 localhost\n')

    def test_run_writes_conf_and_pins_hosts_without_sudo(self):
        r = self.install('--server', self.server, LAUNCHCTL_RC='0')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        conf = self.conf_dir / 'local.conf'
        self.assertEqual(conf.read_text(), f'HOST={HOST}\nPORT={PORT}\nPEER_IP={IP}\n')
        self.assertEqual(stat.S_IMODE(conf.stat().st_mode), 0o600)
        self.assertIn(f'{IP} {HOST}', self.hosts.read_text())
        self.assertIn('tailnet-awg-kit', self.hosts.read_text())
        self.assertNotIn('git pull', r.stdout)
        self.assertIn('sh upgrade.sh --dry-run', r.stdout)

    def test_old_upgrade_handoff_stops_before_writes(self):
        before = self.hosts.read_bytes()
        r = self.install('--server', self.server, COMPAT_RC='1', LAUNCHCTL_RC='0')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('remove-legacy', r.stderr)
        self.assertFalse((self.conf_dir / 'calls').exists())
        self.assertFalse((self.conf_dir / 'local.conf').exists())
        self.assertEqual(self.hosts.read_bytes(), before)

    def test_hosts_pin_is_idempotent(self):
        self.hosts.write_text(f'127.0.0.1 localhost\n# tailnet-awg-kit: имя сервера для работы под AmneziaVPN\n{IP} {HOST}\n')
        before = self.hosts.read_text()
        r = self.install('--server', self.server, LAUNCHCTL_RC='0')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('уже закреплено', r.stdout)
        self.assertEqual(self.hosts.read_text(), before)

    def test_rejects_bad_server_values(self):
        for bad in ('not-a-server', f'{HOST}:{PORT}:10.0.0.1', f'{HOST}:abc:{IP}', f'{HOST}:443:100.64.256.1', f'{HOST}\nabc:443:{IP}', f'{HOST}:{PORT}:100.200.1.2',
                    f'{HOST}:08443:{IP}', f'1.2.3.4:{PORT}:{IP}'):
            with self.subTest(bad=bad):
                r = self.install('--dry-run', '--server', bad)
                self.assertEqual(r.returncode, 2)
                self.assertIn('--server', r.stderr)
                self.assertFalse((self.conf_dir / 'local.conf').exists())

    def test_post_install_cannot_hide_failed_checks(self):
        for env in ({'LAST_EXIT': '1'}, {'PLAN': PLAN.replace('healthy=1', 'healthy=0')},
                    {'ROUTE_100_100_1_2': 'en0'}):
            with self.subTest(env=env):
                result = self.install('--server', self.server, LAUNCHCTL_RC='0', **env)
                self.assertIn('verify: FAILED', result.stdout)
                self.assertNotIn('Готово.', result.stdout)
                self.assertEqual(result.returncode, 4)

    def test_nested_manager_failure_is_not_swallowed(self):
        r = self.install('--server', self.server, SUDO_RC='4')
        self.assertEqual(r.returncode, 4)
        self.assertNotIn('verify: OK', r.stdout)
        self.assertNotIn('--adopt-stale', (self.conf_dir / 'calls').read_text())

    def test_rejects_bad_interface_before_writes(self):
        for iface in ('--adopt-stale', 'enZ', 'auto\nauto'):
            r = self.install('--interface', iface, '--server', self.server)
            self.assertEqual(r.returncode, 2)
            self.assertFalse((self.conf_dir / 'local.conf').exists())

    def test_selected_interface_and_https_failure(self):
        helper = Path(self.env['KIT_SYNC'])
        helper.write_text(helper.read_text().replace('printf', '[ "$1" = en5 ] || exit 2\nprintf'))
        r = self.install('--server', self.server, '--interface', 'en5', LAUNCHCTL_RC='0')
        self.assertEqual(r.returncode, 0, r.stdout)
        (helper.parent / 'bin' / 'curl').write_text('#!/bin/sh\nexit 60\n')
        r = self.install('--server', self.server, '--interface', 'en5', LAUNCHCTL_RC='0')
        self.assertEqual(r.returncode, 4)
        self.assertIn('[FAIL] HTTPS', r.stdout)

    def test_config_symlink_does_not_overwrite_target(self):
        target = self.conf_dir / 'other'
        target.write_text('preserve')
        (self.conf_dir / 'local.conf').symlink_to(target)
        r = self.install('--server', self.server, LAUNCHCTL_RC='0')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(target.read_text(), 'preserve')

    def test_missing_option_value_prints_usage_and_exits_2(self):
        for opt in ('--server', '--interface', '--awg-conf'):
            with self.subTest(opt=opt):
                r = subprocess.run(['sh', str(self.script), '--dry-run', opt], capture_output=True, text=True, env=self.env)
                self.assertEqual(r.returncode, 2)
                self.assertIn('Использование', r.stderr)
                self.assertNotIn('parameter null', r.stderr)

    def test_python_preflight_ignores_environment(self):
        marker = self.conf_dir / 'preflight-imported'
        (self.conf_dir / 'sitecustomize.py').write_text(
            f'from pathlib import Path\nPath({str(marker)!r}).touch()\n')
        python = '/usr/bin/python3' if sys.platform == 'darwin' else sys.executable
        subprocess.run([python, '-c', 'pass'], check=True,
                       env={**self.env, 'PYTHONPATH': str(self.conf_dir)})
        self.assertTrue(marker.exists(), 'non-isolated control must import sitecustomize')
        marker.unlink()
        result = self.install('--dry-run', PYTHONPATH=str(self.conf_dir))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker.exists())

    def test_messages_follow_kit_lang_and_locale(self):
        for lang, needle in (('en', 'Usage: sh install.sh'), ('ru', 'Использование: sh install.sh')):
            with self.subTest(KIT_LANG=lang):
                r = subprocess.run(['sh', str(self.script), '--bogus'], capture_output=True, text=True,
                                   env={**self.env, 'KIT_LANG': lang, 'LANG': 'en_US.UTF-8'})
                self.assertEqual(r.returncode, 2)
                self.assertIn(needle, r.stderr + r.stdout)
        r = subprocess.run(['sh', str(self.script), '--bogus'], capture_output=True, text=True,
                           env={**self.env, 'KIT_LANG': '', 'LANG': 'ru_RU.UTF-8'})
        self.assertIn('Использование', r.stderr + r.stdout)  # the locale decides when KIT_LANG is empty
        r = subprocess.run(['sh', str(self.script), '--bogus'], capture_output=True, text=True,
                           env={**self.env, 'KIT_LANG': '', 'LANG': 'C'})
        self.assertNotRegex(r.stderr + r.stdout, '[\u0400-\u04ff]')  # nothing Russian in the English run

    def test_dry_run_is_readable_in_english(self):
        r = subprocess.run(['sh', str(self.script), '--dry-run', '--yes', '--server', self.server],
                           capture_output=True, text=True, env={**self.env, 'KIT_LANG': 'en', 'LANG': 'en_US.UTF-8'})
        self.assertEqual(r.returncode, 0, r.stderr)
        for needle in ('1/5 HTTPS', '2/5 /etc/hosts', '3/5 AmneziaVPN', '4/5 Relay route daemon', '5/5 Verification',
                       'This is a plan', 'Next steps:', 'sh kit.sh verify auto'):
            self.assertIn(needle, r.stdout)
        # The installer's own lines and the embedded `kit.sh verify` output are both localized, so the
        # whole English run must be free of Cyrillic (the hosts marker is only written, never printed).
        self.assertNotRegex(r.stdout, '[\u0400-\u04ff]')

    def test_ru_dry_run_keeps_russian(self):
        r = subprocess.run(['sh', str(self.script), '--dry-run', '--yes', '--server', self.server],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('Это план', r.stdout)
        self.assertIn('Дальше:', r.stdout)
        self.assertIn('  БУДЕТ:', r.stdout)

    def test_autostart_preflight_before_writes(self):
        before = self.hosts.read_bytes()
        for extra in (['--dry-run'], []):
            r = self.install('--server', self.server, '--awg-autostart', *extra, AUTO_RC='5')
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(self.hosts.read_bytes(), before)
            self.assertFalse((self.conf_dir / 'calls').exists())
            self.assertFalse((self.conf_dir / 'local.conf').exists())

    def test_awg_autostart_is_opt_in(self):
        r = subprocess.run(['sh', str(self.script), '--dry-run', '--yes', '--server', self.server, '--awg-autostart'],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('  БУДЕТ: sudo KIT_LANG=ru sh awg-autostart.sh install', r.stdout)
        r = subprocess.run(['sh', str(self.script), '--dry-run', '--yes', '--server', self.server],
                           capture_output=True, text=True, env=self.env)
        self.assertNotIn('awg-autostart.sh install', r.stdout)
        r = subprocess.run(['sh', str(self.script), '--dry-run', '--yes', '--awg-autostart', '--bogus'],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 2)

    def test_awg_conf_output_name_survives_a_dot_in_the_directory(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        profiles = Path(outside.name) / 'my.profiles'
        profiles.mkdir()
        for name in ('original', 'original.conf', 'original.CONF'):
            with self.subTest(name=name):
                src = profiles / name
                src.write_text('[Interface]\n[Peer]\nAllowedIPs = 192.0.2.0/24\n')
                r = self.install('--dry-run', '--awg-conf', str(src))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(str(profiles / 'original-split.conf'), r.stdout)

    def test_refuses_to_run_as_root(self):
        r = subprocess.run(['sh', str(self.script), '--dry-run', '--yes', '--server', self.server],
                           capture_output=True, text=True, env={**self.env, 'INSTALL_FORCE_ROOT': '0', 'KIT_FORCE_ROOT_CHECK': '1'})
        self.assertEqual(r.returncode, 1)
        self.assertIn('без sudo', r.stderr)


if __name__ == '__main__':
    unittest.main()
