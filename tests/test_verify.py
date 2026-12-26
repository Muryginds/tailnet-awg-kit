"""kit.sh verify against fake tailscale/launchctl/route/netstat/dig/curl/sync in PATH.

Both shell and Python must use only the explicit temporary Tailscale executable.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # repo root for the profile import
KIT = Path(__file__).resolve().parent.parent / 'kit.sh'

DERP_MAP = {"Regions": {"1": {"RegionCode": "tst", "Nodes": [{"Name": "t", "IPv4": "203.0.113.10"}]}}}
STATUS = {"BackendState": "Running", "Self": {"Online": True, "TailscaleIPs": ["100.64.0.1/32"]}, "Health": []}
PLAN_OK = 'healthy=1 stale-owned=0 stale-unmanaged=0 stale-unverified=0 conflicts=0 unknown=0 absent=0 other-path=0'
HOST, PORT, IP = 'server.tail1234.ts.net', '9443', '100.100.1.2'


class Verify(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / 'bin').mkdir()
        self.hosts = d / 'hosts'
        self.hosts.write_text(f'127.0.0.1 localhost\n{IP} {HOST} # tailnet-awg-kit\n')
        self.awg_plist = d / 'AmneziaVPN.plist'
        self.awg_plist.write_text('<?xml version="1.0"?><plist version="1.0"><dict/></plist>')
        self.env = {**os.environ, 'PATH': f"{d / 'bin'}:{os.environ['PATH']}", 'KIT_CONFIG': str(d / 'local.conf'),
                    'KIT_TEST_TS': str(d / 'bin' / 'tailscale'),
                    'KIT_AWG': 'off', 'KIT_TEST': '1', 'KIT_LANG': 'ru', 'KIT_SYNC': str(d / 'fake-sync'), 'KIT_HOSTS_FILE': str(self.hosts), 'KIT_AWG_PLIST': str(self.awg_plist),
                    'STATUS_JSON': json.dumps(STATUS), 'DERP_JSON': json.dumps(DERP_MAP), 'PLAN': PLAN_OK,
                    'HTTP_TEST': '302', 'LAUNCHCTL_EXIT': '0', 'NETCHECK_UDP': 'true'}
        for key in ('SSH_CONNECTION', 'SSH_CLIENT', 'SSH_TTY'):
            self.env.pop(key, None)
        (d / 'local.conf').write_text(f'HOST={HOST}\nPORT={PORT}\nPEER_IP={IP}\n')
        (d / 'fake-sync').write_text('#!/bin/sh\ncase " $* " in *" --apply "*) exit 2;; esac\n'
                                     'printf "en0: 1 IPv4 relay addresses via 192.168.1.1; no changes\\n%s\\n" "$PLAN"\n')
        bin_ = d / 'bin'
        (bin_ / 'tailscale').write_text(
            '#!/bin/sh\ncase "$1" in status) printf "%s" "$STATUS_JSON";; debug) printf "%s" "$DERP_JSON";;'
            ' netcheck) printf "Report:\\n\\t* UDP: %s\\n" "$NETCHECK_UDP";; *) echo pong;; esac\n')
        (bin_ / 'launchctl').write_text('#!/bin/sh\ncase "$2" in system/AmneziaVPN-service) printf "\\tstate = %s\\n" "${AMNEZIA_STATE:-running}"; exit "${AMNEZIA_RC:-0}";; system/local.tailnet-kit.awg-autostart) exit "${AUTOSTART_RC:-113}";; esac\n'
                                         'printf "runs = 3\\n\\tlast exit code = %s\\n" "${LAUNCHCTL_EXIT:-0}"\nexit "${LAUNCHCTL_RC:-0}"\n')
        (bin_ / 'route').write_text(
            '#!/bin/sh\nip=$3; v="ROUTE_$(printf %s "$ip" | tr . _)"; printf "   route to: %s\\n  interface: %s\\n" "$ip" "$(printenv "$v" || echo en0)"\n')
        (bin_ / 'ifconfig').write_text('#!/bin/sh\n[ "$1" = utun6 ] && printf "inet 100.64.0.1 netmask 0xffffffff\\n"\n')
        (bin_ / 'netstat').write_text('#!/bin/sh\nprintf "Routing tables\\n\\nInternet:\\n"\n')
        (bin_ / 'dig').write_text('#!/bin/sh\nprintf "203.0.113.53\\n"\n')
        (bin_ / 'curl').write_text('#!/bin/sh\nprintf "%s" "$HTTP_TEST"\n')
        for f in bin_.iterdir():
            f.chmod(0o755)
        (d / 'fake-sync').chmod(0o755)

    def verify(self, **env):
        return subprocess.run(['sh', str(KIT), 'verify'], capture_output=True, text=True, env={**self.env, **env})

    def test_health_text_is_private_in_both_languages(self):
        status = dict(STATUS, Health=[f'private-detail {HOST} {IP}\nextra-line'])
        for lang in ('en', 'ru'):
            with self.subTest(lang=lang):
                r = self.verify(KIT_LANG=lang, STATUS_JSON=json.dumps(status), ROUTE_100_100_1_2='utun6')
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('[FAIL] Tailscale', r.stdout)
                for value in (HOST, IP, 'private-detail', 'extra-line'):
                    self.assertNotIn(value, r.stdout + r.stderr)

    def test_broken_stub_never_falls_through_to_another_cli(self):
        d = self.hosts.parent
        backup = d / 'secondary'
        backup.mkdir()
        sentinel = backup / 'calls'
        second = backup / 'tailscale'
        second.write_text('#!/bin/sh\necho "$*" >> "$SENTINEL"\nprintf "%s" "$STATUS_JSON"\n')
        second.chmod(0o755)
        self.env.update(PATH=f"{d / 'bin'}:{backup}:{os.environ['PATH']}", SENTINEL=str(sentinel))
        stub = d / 'bin' / 'tailscale'
        stub.chmod(0o644)
        r, _ = self.reconnect_case('starting')
        self.assertFalse(sentinel.exists())
        self.assertNotEqual(r.returncode, 0)
        stub.unlink()
        r = self.verify(ROUTE_100_100_1_2='utun6')
        self.assertFalse(sentinel.exists())
        self.assertNotEqual(r.returncode, 0)
        for invalid in ('', 'tailscale'):
            r = self.verify(KIT_TEST_TS=invalid, ROUTE_100_100_1_2='utun6')
            self.assertFalse(sentinel.exists())
            self.assertNotEqual(r.returncode, 0)
        stub.symlink_to(second)
        self.assertNotEqual(self.verify().returncode, 0)
        self.assertFalse(sentinel.exists())

    def test_explicit_reconnect_requires_two_failures_and_rechecks(self):
        b = self.hosts.parent / 'bin'
        log = b / 'log'
        (b / 'tailscale').write_text(
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$LOG"\n'
            'case "$1" in status) printf "%s" "$STATUS_JSON";; down) :;; up) [ "$#" = 1 ] || exit 1;; esac\n')
        (b / 'curl').write_text('#!/bin/sh\nif grep -qx up "$LOG"; then printf 302; exit 0; fi\n'
                                'printf 000; case "$*" in *--resolve*) exit "$DIRECT";; *) exit "$ERR";; esac\n')
        for err, direct, ssh, ok in [(7, 7, '', True), (7, 7, 'SSH_CONNECTION', False),
                                     (7, 7, 'SSH_CLIENT', False), (7, 7, 'SSH_TTY', False), (60, 7, '', False),
                                     (7, 28, '', False), (28, 7, '', False), (28, 28, '', False),
                                     (6, 28, '', False), (28, 60, '', False), (7, 0, '', False)]:
            with self.subTest(err=err, direct=direct, ssh=ssh):
                log.write_text('')
                env = dict(self.env, LOG=str(log), ERR=str(err), DIRECT=str(direct))
                if ssh:
                    env[ssh] = 'test'
                result = subprocess.run(['sh', KIT, 'recover', '--reconnect'], env=env,
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(log.read_text().splitlines(),
                                 ['status --json', 'down', 'up', 'status --json'] if ok else [])
                self.assertEqual(result.returncode == 0, ok, result.stderr)
                if ok:
                    self.assertIn('HTTP 302 (curl 0)', result.stdout)

    def isolated_kit(self):
        """A copy of kit.sh with the real Tailscale deadline shortened to half a second."""
        kit = self.hosts.parent / 'kit.sh'
        kit.write_text(KIT.read_text().replace('else 30,', 'else 0.5,'))
        (kit.parent / 'config.py').write_bytes(KIT.with_name('config.py').read_bytes())
        (kit.parent / 'tools').mkdir(exist_ok=True)  # the catalog is sourced next to the script
        (kit.parent / 'tools' / 'msg.sh').write_bytes(KIT.with_name('tools').joinpath('msg.sh').read_bytes())
        return kit

    def reconnect_case(self, mode, kit=KIT, **env):
        b = self.hosts.parent / 'bin'
        log = b / 'calls'
        log.write_text('')
        (b / 'sleep').write_text('#!/bin/sh\nexit 0\n')
        (b / 'sleep').chmod(0o755)
        (b / 'curl').write_text(
            '#!/bin/sh\nif grep -qx up "$LOG"; then echo retry >> "$LOG"; printf 200; exit 0; fi\n'
            'printf 000; exit 7\n')
        (b / 'tailscale').write_text(
            '#!/bin/sh\necho "$*" >> "$LOG"\n'
            'case "$1:$MODE" in up:timeout) exec /bin/sleep 8;; up:refused) exit 1;; '
            'status:invalid) echo null; exit 0;; status:*) '
            'if grep -qx up "$LOG"; then\n'
            '  if [ "$MODE" = offline ] || [ "$(grep -c ^status "$LOG")" = 2 ]; then\n'
            '    echo \'{"BackendState":"Starting"}\'; exit 0; fi; fi\n'
            'printf "%s" "$STATUS_JSON";; esac\n')
        env = dict(self.env, MODE=mode, LOG=str(log), **env)
        r = subprocess.run(['sh', kit, 'recover', '--reconnect'], env=env,
                           text=True, capture_output=True, timeout=6)
        return r, log.read_text().splitlines()

    def test_reconnect_waits_for_online_before_retrying_https(self):
        r, calls = self.reconnect_case('starting')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, ['status --json', 'down', 'up', 'status --json', 'status --json', 'retry'])

    def test_reconnect_refuses_uncertain_state_and_reports_failed_up(self):
        for mode in ('invalid', 'offline', 'refused', 'timeout'):
            with self.subTest(mode=mode):
                kit = self.isolated_kit() if mode == 'timeout' else KIT
                r, calls = self.reconnect_case(mode, kit)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('меню Mac', r.stderr)
                if mode == 'timeout':
                    self.assertIn('истекло время', r.stderr)
                self.assertEqual([x for x in calls if x != 'status --json'],
                                 [] if mode == 'invalid' else ['down', 'up'])

    def test_malformed_success_counters_are_not_healthy(self):
        for counts in ('healthy=1oops', 'healthy=1 conflicts=-1', 'healthy=1 unknown=?'):
            self.assertNotEqual(self.verify(ROUTE_100_100_1_2='utun6', PLAN=counts).returncode, 0)

    def test_split_profile_detected_without_half_defaults(self):
        from profile import convert
        networks = convert('[Peer]\nAllowedIPs = 0.0.0.0/0\n').split('= ')[1].strip().split(', ')
        self.assertFalse(any(net.endswith('/1') for net in networks))
        table = ''.join(f'{net} link#31 UScg utun7\n' for net in networks)
        (self.hosts.parent / 'bin/netstat').write_text('#!/bin/sh\nprintf "%s" "$TABLE"\n')
        for dest in ['ROUTE_192_200_0_105', 'ROUTE_199_165_136_1']:
            r = self.verify(KIT_AWG='', TABLE=table, ROUTE_100_100_1_2='utun6', **{dest: 'utun7'})
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertNotIn('[SKIP] AWG', r.stdout)

    def test_recover_preserves_tunnel_on_inconclusive_errors(self):
        b = self.hosts.parent / 'bin'
        log = b / 'calls'
        (b / 'tailscale').write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$LOG"\n')
        (b / 'sleep').write_text('#!/bin/sh\nexit 0\n')
        (b / 'sleep').chmod(0o755)
        (b / 'curl').write_text('#!/bin/sh\ncase "$*" in *--resolve*) printf 000; exit "$DIRECT";; esac\n'
                                'printf "%s" "$RESPONSE"; exit "$ERR"\n')
        for err, direct, code in [('7','7','000'), ('6','7','000'), ('60','28','000'), ('7','60','000'),
                                  ('28','28','200'), ('0','7','503'), ('28','28','000')]:
            log.write_text('')
            env = dict(self.env, LOG=str(log), ERR=err, DIRECT=direct, RESPONSE=code)
            r = subprocess.run(['sh', KIT, 'recover'], env=env, stdin=subprocess.DEVNULL,
                               text=True, capture_output=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn('down', log.read_text(), err)

    def test_optional_https_and_explicit_missing_config(self):
        env = self.env.copy()
        del env['KIT_CONFIG']
        env['KIT_CONF_DIR'] = str(self.hosts.parent / 'empty')
        for cmd, expected in [('verify', 0), ('check', 2), ('recover', 2), ('diagnose', 2)]:
            r = subprocess.run(['sh', str(KIT), cmd], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, expected, r.stderr)
            if cmd == 'verify':
                self.assertIn('[SKIP] HTTPS', r.stdout)

    def test_verify_warns_without_claiming_relay_or_app_reachability(self):
        del self.env['KIT_CONFIG']
        self.env['KIT_CONF_DIR'] = str(self.hosts.parent / 'empty')
        for vpn, udp in (('on', 'false'), ('off', 'false'), ('on', 'true')):
            with self.subTest(vpn=vpn, udp=udp):
                r = self.verify(KIT_AWG=vpn, NETCHECK_UDP=udp)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('доступ к приложению не проверен', r.stdout)
                self.assertEqual('KillSwitch' in r.stdout, vpn == 'on' and udp == 'false')
                self.assertEqual(r.stdout.strip().splitlines()[-1],
                                 'verify: OK WITH WARNINGS' if udp == 'false' else 'verify: OK')

    def test_warnings_do_not_mask_failures(self):
        r = self.verify(KIT_AWG='on', NETCHECK_UDP='false', HTTP_TEST='000', ROUTE_100_100_1_2='utun6')
        self.assertIn('KillSwitch', r.stdout)
        self.assertIn('verify: FAILED', r.stdout)
        self.assertNotIn('verify: OK', r.stdout)
        self.assertEqual(r.returncode, 1)

    def test_pending_warning_is_independent_of_route_health(self):
        for value in ('2', '0', 'unknown', '0\npending=2', 'invalid'):
            with self.subTest(value=value):
                r = self.verify(ROUTE_100_100_1_2='utun6', PLAN=PLAN_OK + '\npending=' + value)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn('[PASS] Маршруты к реле', r.stdout)
                self.assertEqual(r.stdout.strip().splitlines()[-1],
                                 'verify: OK WITH WARNINGS' if value == '2' else 'verify: OK')
                if value in ('0', '2'):
                    self.assertIn('pending=' + value, r.stdout)
                else:
                    self.assertIn('pending=unknown', r.stdout)
                    self.assertNotIn('pending=0', r.stdout)

    def test_amnezia_service_check(self):
        out = self.verify(ROUTE_100_100_1_2='utun6').stdout
        self.assertIn('[PASS] Служба AmneziaVPN: загружена', out)
        r = self.verify(AMNEZIA_RC='113', ROUTE_100_100_1_2='utun6')
        self.assertEqual(r.returncode, 0)
        self.assertIn('[WARN] Служба AmneziaVPN не загружена', r.stdout)
        self.assertIn('sh awg-autostart.sh status', r.stdout)
        self.assertIn('Privacy Technologies OU', r.stdout)
        self.assertNotIn('resetbtm', r.stdout)
        self.assertIn('verify: OK WITH WARNINGS', r.stdout)
        r = self.verify(AMNEZIA_RC='113', ROUTE_100_100_1_2='utun6', AUTOSTART_RC='0')
        self.assertNotIn('в течение минуты', r.stdout.lower())
        for rc, state in [('5', 'running'), ('0', 'not running'), ('0', 'unrecognized')]:
            out = self.verify(AMNEZIA_RC=rc, AMNEZIA_STATE=state, ROUTE_100_100_1_2='utun6').stdout
            self.assertIn('[WARN] Служба AmneziaVPN:', out)
            self.assertNotIn('Error 103', out)
            self.assertNotIn('resetbtm', out)
        out = self.verify(KIT_AWG_PLIST=str(self.awg_plist.with_name('missing.plist'))).stdout
        self.assertIn('[SKIP] Служба AmneziaVPN: файл plist не найден', out)

    def test_amnezia_service_check_in_english(self):
        r = self.verify(AMNEZIA_RC='113', KIT_LANG='en', LANG='en_US.UTF-8', ROUTE_100_100_1_2='utun6')
        self.assertIn('[WARN] AmneziaVPN service is not loaded', r.stdout)
        self.assertIn('sh awg-autostart.sh status', r.stdout)
        self.assertNotRegex(r.stdout, '[\u0400-\u04ff]')

    def test_all_pass_exits_zero(self):
        r = self.verify(ROUTE_100_100_1_2='utun6')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('verify: OK', r.stdout)
        self.assertEqual(r.stdout.count('[PASS]'), 9, r.stdout)  # Tailscale, daemon, AmneziaVPN service, routes, conf, peer, HTTPS, hosts, netcheck
        self.assertIn('[SKIP] AWG', r.stdout)

    def test_cannot_pass_on_wrong_tunnel_or_commented_pin(self):
        self.hosts.write_text(f'{IP} alias.invalid # {HOST}\n')
        r = self.verify(ROUTE_100_100_1_2='utun7')
        self.assertEqual(r.returncode, 1)
        self.assertIn('[WARN] /etc/hosts', r.stdout)

    def test_failed_or_empty_route_plan_is_not_success(self):
        helper = Path(self.env['KIT_SYNC'])
        good = helper.read_text()
        for script in (good + 'exit 1\n', good.replace('1 IPv4', '0 IPv4')):
            helper.write_text(script)
            r = self.verify(ROUTE_100_100_1_2='utun6', PLAN=PLAN_OK if script.startswith(good) else PLAN_OK.replace('healthy=1','healthy=0'))
            self.assertNotEqual(r.returncode, 0)

    def test_stale_route_fails_with_hint(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', PLAN=PLAN_OK.replace('healthy=1', 'healthy=0').replace('stale-owned=0', 'stale-owned=1'))
        self.assertEqual(r.returncode, 1)
        self.assertIn('[FAIL]', r.stdout)
        self.assertIn('sync.py --apply', r.stdout)

    def test_daemon_not_loaded_fails(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', LAUNCHCTL_RC='113')
        self.assertEqual(r.returncode, 1)
        self.assertIn('manage.sh install auto', r.stdout)

    def test_unavailable_launchctl_is_not_an_absent_service(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', LAUNCHCTL_RC='5')
        self.assertEqual(r.returncode, 1)
        self.assertIn('launchctl: 5', r.stdout)
        self.assertNotIn('manage.sh install', r.stdout)

    def test_network_change_guidance_keeps_failure_visible(self):
        for reason in ('other-path', 'absent'):
            with self.subTest(reason=reason):
                plan = PLAN_OK.replace('healthy=1', 'healthy=0').replace(reason + '=0', reason + '=1')
                r = self.verify(ROUTE_100_100_1_2='utun6', PLAN=plan, KIT_AWG='on', NETCHECK_UDP='false')
                self.assertEqual(r.returncode, 1)
                self.assertIn('5 минут', r.stdout)
                self.assertNotIn('KillSwitch', r.stdout)
                if reason == 'absent':
                    self.assertIn('netstat', r.stdout)

    def test_daemon_error_fails(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', LAUNCHCTL_EXIT='1')
        self.assertEqual(r.returncode, 1)
        self.assertIn('запуск с ошибкой', r.stdout)
        self.assertIn('5 минут', r.stdout)

    def test_https_by_name_fails_with_hosts_hint(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', HTTP_TEST='000')
        self.assertEqual(r.returncode, 1)
        self.assertIn('/etc/hosts', r.stdout)

    def test_missing_hosts_pin_is_warning_not_failure(self):
        self.hosts.write_text('127.0.0.1 localhost\n')
        r = self.verify(ROUTE_100_100_1_2='utun6')
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('[WARN]', r.stdout)
        self.assertIn('verify: OK WITH WARNINGS', r.stdout)

    def test_server_route_outside_tailscale_fails(self):
        r = self.verify(ROUTE_100_100_1_2='en0')
        self.assertEqual(r.returncode, 1)
        self.assertIn('Tailscale', r.stdout)

    def test_tailscale_offline_fails(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', STATUS_JSON='{"BackendState": "Stopped", "Self": {"Online": false}}')
        self.assertEqual(r.returncode, 1)
        self.assertIn('Tailscale', r.stdout)

    def test_awg_on_requires_control_plane_bypass(self):
        r = self.verify(ROUTE_100_100_1_2='utun6', KIT_AWG='on', ROUTE_192_200_0_105='utun7')
        self.assertEqual(r.returncode, 1)
        self.assertIn('192.200.0.0/24', r.stdout)
        self.assertNotIn('[SKIP] AWG', r.stdout)
        r = self.verify(ROUTE_100_100_1_2='utun6', KIT_AWG='on', ROUTE_192_200_0_105='en0')
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('[PASS] AWG', r.stdout)

    def test_dns_requires_success_and_an_ipv4_answer(self):
        (self.hosts.parent / 'bin/dig').write_text(
            '#!/bin/sh\ncase "$*" in *@1.1.1.1*) printf "%s\\n" "$ANSWER"; exit "$RC";;\n'
            '*) printf "%s\\n" "$FALLBACK";; esac\n')
        for answer, rc, fallback, ok in [('203.0.113.1', 9, '', False), (';; timed out', 0, '', False),
                                         ('203.0.113.256', 0, '', False), ('', 0, 'not an IP', False),
                                         ('alias.invalid.\n203.0.113.1', 0, '', True), ('', 9, '192.0.2.1', True)]:
            with self.subTest(answer=answer, rc=rc, fallback=fallback):
                r = self.verify(KIT_AWG='on', ROUTE_100_100_1_2='utun6', ANSWER=answer,
                                RC=str(rc), FALLBACK=fallback)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('[PASS] DNS' if ok else '[WARN] DNS', r.stdout)

    def test_awg_autodetect_from_netstat(self):
        (Path(self.env['KIT_SYNC']).parent / 'bin' / 'netstat').write_text('#!/bin/sh\nprintf "0/1 link utun7\n" >/dev/null; printf "0/1  link#30  UScg  utun7\n"\n')
        r = self.verify(ROUTE_100_100_1_2='utun6', KIT_AWG='', ROUTE_192_200_0_105='utun7')
        self.assertEqual(r.returncode, 1)
        self.assertIn('[FAIL]', r.stdout)

    def test_not_shell_configuration(self):
        config = Path(self.env['KIT_CONFIG'])
        config.write_text(config.read_text() + 'exit 0\n')
        r = self.verify(ROUTE_100_100_1_2='utun6')
        self.assertEqual(r.returncode, 2)

    def test_setup_refuses_root_and_ignores_pythonpath(self):
        tmp = Path(self.env['KIT_SYNC']).parent
        src, dst = tmp / 'in.conf', tmp / 'out.conf'
        src.write_text('[Interface]\nPrivate' + 'Key = abc=\nAddress = 10.9.9.7/32\n\n[Peer]\nPublicKey = xyz=\nAllowedIPs = 0.0.0.0/0\n')
        r = subprocess.run(['sh', str(KIT), 'setup', str(src), str(dst)], capture_output=True, text=True,
                           env={**self.env, 'KIT_FORCE_ROOT_CHECK': '1'})
        self.assertEqual(r.returncode, 2)
        self.assertIn('без sudo', r.stderr)
        self.assertFalse(dst.exists())
        shadow = tmp / 'shadow'
        shadow.mkdir()
        (shadow / 'ipaddress.py').write_text('raise SystemExit("shadowed stdlib module")\n')
        r = subprocess.run(['sh', str(KIT), 'setup', str(src), str(dst)], capture_output=True, text=True,
                           env={**self.env, 'PYTHONPATH': str(shadow)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('готов', r.stdout)
        self.assertTrue(dst.exists())

    def test_missing_local_conf_points_to_installer(self):
        r = subprocess.run(['sh', str(KIT), 'verify'], capture_output=True, text=True, env={**self.env, 'KIT_CONFIG': '/nonexistent'})
        self.assertEqual(r.returncode, 2)
        self.assertIn('install.sh', r.stderr)

    def test_verify_output_follows_kit_lang(self):
        out = self.verify(ROUTE_100_100_1_2='utun6', KIT_LANG='en', LANG='en_US.UTF-8').stdout
        self.assertIn('[PASS] Tailscale: running, online', out)
        self.assertIn('verify: OK', out)
        self.assertNotRegex(out, '[\u0400-\u04ff]')
        out = self.verify(ROUTE_100_100_1_2='utun6', KIT_LANG='ru').stdout
        self.assertIn('[PASS] Tailscale: запущен', out)
        self.assertIn('verify: OK', out)

    def test_verify_follows_the_locale_when_kit_lang_is_empty(self):
        out = self.verify(ROUTE_100_100_1_2='utun6', KIT_LANG='', LANG='ru_RU.UTF-8').stdout
        self.assertIn('[PASS] Tailscale: запущен', out)
        out = self.verify(ROUTE_100_100_1_2='utun6', KIT_LANG='', LANG='C').stdout
        self.assertIn('[PASS] Tailscale: running, online', out)
        self.assertNotRegex(out, '[\u0400-\u04ff]')

    def test_usage_follows_kit_lang(self):
        r = subprocess.run(['sh', str(KIT)], capture_output=True, text=True,
                           env={**self.env, 'KIT_LANG': 'en', 'LANG': 'en_US.UTF-8'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('Usage: sh kit.sh', r.stdout)
        self.assertIn('sh kit.sh diagnose', r.stdout)
        self.assertIn('prints your addresses', r.stdout)  # diagnose shows what verify masks
        self.assertNotRegex(r.stdout + r.stderr, '[\u0400-\u04ff]')
        r = subprocess.run(['sh', str(KIT), '--bogus'], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 2)
        self.assertIn('Использование:', r.stderr)
        self.assertIn('sh kit.sh diagnose', r.stderr)
        self.assertIn('адреса', r.stderr)

    def test_other_messages_follow_kit_lang(self):
        env = {**self.env, 'KIT_LANG': 'en', 'LANG': 'en_US.UTF-8'}
        r = subprocess.run(['sh', str(KIT), 'verify'], capture_output=True, text=True, env={**env, 'KIT_CONFIG': '/nonexistent'})
        self.assertEqual(r.returncode, 2)
        self.assertIn('No local.conf', r.stderr)
        r = subprocess.run(['sh', str(KIT), 'setup', 'a.conf', 'b.conf'], capture_output=True, text=True,
                           env={**env, 'KIT_FORCE_ROOT_CHECK': '1'})
        self.assertEqual(r.returncode, 2)
        self.assertIn('without sudo', r.stderr)
        r = subprocess.run(['sh', str(KIT), 'recover'], capture_output=True, text=True, env={**env, 'HTTP_TEST': '000'})
        self.assertEqual(r.returncode, 1)
        self.assertIn('the VPN is not changed', r.stderr)
        self.assertNotRegex(r.stderr, '[\u0400-\u04ff]')

    def test_tailscale_timeout_message_follows_kit_lang(self):
        # A slow executable exercises the timeout. A separate test checks that broken
        # stubs fail without falling back to another executable in PATH.
        r, calls = self.reconnect_case('timeout', self.isolated_kit(), KIT_LANG='en')
        self.assertEqual([x for x in calls if x != 'status --json'], ['down', 'up'])
        self.assertEqual(r.returncode, 1)
        self.assertIn('Tailscale: timed out', r.stderr)
        self.assertIn('Turn on Tailscale in the Mac menu bar', r.stderr)
        self.assertNotRegex(r.stderr, '[\u0400-\u04ff]')

    def test_verify_masks_private_values_but_diagnose_does_not(self):
        masked_host, masked_ip = HOST[:9] + '***', IP.split('.')[0] + '.***.***.' + IP.split('.')[3]
        for extra in ({}, {'ROUTE_100_100_1_2': 'utun6'}):  # the route FAIL and PASS lines both carry the address
            with self.subTest(**extra):
                out = self.verify(**extra).stdout
                self.assertNotIn(HOST, out)
                self.assertNotIn(IP, out)
                self.assertIn(masked_host, out)
                self.assertIn(masked_ip, out)
                self.assertNotRegex(out, r'\d+\.\d+\.\d+\.\d+(?![\d.])')  # no other Tailscale address either
        r = subprocess.run(['sh', str(KIT), 'diagnose'], capture_output=True, text=True, env=self.env)
        self.assertIn(HOST, r.stdout)  # diagnose is meant to show them: redact before posting
        self.assertIn(IP, r.stdout)

    def test_verify_bounds_a_hung_status_cli(self):
        ts = self.hosts.parent / 'bin' / 'tailscale'
        ts.write_text('#!/bin/sh\ncase "$1" in status) exec sleep 30;; debug) printf "%s" "$DERP_JSON";;'
                      ' netcheck) printf "Report:\\n\\t* UDP: true\\n";; *) echo pong;; esac\n')
        ts.chmod(0o755)
        r = subprocess.run(['sh', str(KIT), 'verify'], capture_output=True, text=True, env=self.env, timeout=15)
        self.assertNotEqual(r.returncode, 0)  # a hung CLI must FAIL, not hang verify forever
        self.assertIn('[FAIL] Tailscale', r.stdout)
    def test_diagnose_runs_ping_even_when_route_lookup_fails(self):
        route = self.hosts.parent / 'bin' / 'route'
        called = self.hosts.parent / 'bin' / 'route-called'
        route.write_text(f'#!/bin/sh\n: > "{called}"\nexit 1\n')  # no route to host: the state diagnose exists for
        route.chmod(0o755)
        r = subprocess.run(['sh', str(KIT), 'diagnose'], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(called.exists(), 'diagnose must resolve route via PATH, like iface_of')
        self.assertIn('pong', r.stdout)  # ts ping must still run after the failed route lookup

    def test_pending_hint_links_the_wiki_in_the_current_language(self):
        plan = PLAN_OK + '\npending=2'
        out = self.verify(ROUTE_100_100_1_2='utun6', PLAN=plan).stdout
        self.assertIn('(docs/wiki/routes.ru.md)', out)
        self.assertNotIn('(docs/wiki/routes.md)', out)
        out = self.verify(ROUTE_100_100_1_2='utun6', PLAN=plan, KIT_LANG='en', LANG='en_US.UTF-8').stdout
        self.assertIn('(docs/wiki/routes.md)', out)
        self.assertNotIn('routes.ru.md', out)
        self.assertNotRegex(out, '[\u0400-\u04ff]')

    def test_daemon_hint_carries_the_selected_language(self):
        # The hint shows a command typed with sudo: without the language in it manage.sh would answer in English.
        cases = (({'KIT_LANG': 'ru'}, 'ru'), ({'KIT_LANG': 'en'}, 'en'),
                 ({'KIT_LANG': 'de', 'LANG': 'ru_RU.UTF-8', 'LC_ALL': '', 'LC_MESSAGES': ''}, 'ru'))
        for env, lang in cases:
            with self.subTest(lang=lang, **env):
                r = self.verify(ROUTE_100_100_1_2='utun6', LAUNCHCTL_RC='113', **env)
                self.assertEqual(r.returncode, 1)
                self.assertIn(f'sudo KIT_LANG={lang} sh relay/manage.sh install auto', r.stdout)


if __name__ == '__main__':
    unittest.main()
