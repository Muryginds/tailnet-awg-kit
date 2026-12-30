import ipaddress as ip
import os, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # repo root for the profile import
KIT = Path(__file__).resolve().parent.parent / 'kit.sh'
PROFILE = Path(__file__).resolve().parent.parent / 'profile.py'
CONFIG = Path(__file__).resolve().parent.parent / 'config.py'
CYRILLIC = '[\u0400-\u04ff]'

def run(cmd, **env):
    return subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, **env})

class ProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name)/'original.conf'; self.out = self.src.with_name('split.conf')
    def setup_run(self, routes, **env):
        text = '[Interface]\nJc = 4\n[Peer]\nAllowedIPs = ' + routes + '\n'
        self.src.write_text(text)
        r = run(['sh', KIT, 'setup', self.src, self.out], **{'KIT_LANG': 'ru', **env})  # the Russian runs stay Russian
        self.assertEqual(self.src.read_text(), text)
        return r
    def setup_profile(self, routes):
        return self.setup_run(routes).returncode
    def test_ipv6_control_and_log_are_excluded(self):
        self.assertEqual(self.setup_profile('::/0'), 0)
        nets = [ip.ip_network(n.strip()) for n in self.out.read_text().split('AllowedIPs = ')[1].split(',')]
        for addr in ('2606:b740:49::1', '2606:b740:1::1'):
            self.assertFalse(any(ip.ip_address(addr) in net for net in nets))
        self.assertTrue(any(ip.ip_address('2606:b740:2::1') in net for net in nets))

    def test_full_tunnel(self):
        self.assertEqual(self.setup_profile('0.0.0.0/0, ::/0'), 0)
        text=self.out.read_text(); self.assertIn('Jc = 4',text)
        nets=[ip.ip_network(n.strip()) for n in text.split('AllowedIPs = ')[1].strip().split(',')]
        from profile import EXCLUDES
        for version in (4, 6):
            same=[n for n in nets if n.version==version]
            excluded=[e for e in EXCLUDES if e.version==version]
            for ex in excluded:
                self.assertTrue(all(not n.overlaps(ex) for n in same), ex)
            self.assertEqual(sum(n.num_addresses for n in same)+sum(e.num_addresses for e in excluded), 2**same[0].max_prefixlen)
            self.assertFalse(any(a.overlaps(b) for i, a in enumerate(same) for b in same[i+1:]))
        self.assertEqual(os.stat(self.out).st_mode & 0o777, 0o600)
        self.assertNotEqual(self.setup_profile('192.0.2.0/24'), 0)
        self.assertEqual(self.out.read_text(),text)
    def test_control_plane_ranges_only_are_refused(self):
        for routes in ('192.200.0.0/24', '199.165.136.0/24', '192.200.0.0/24, 199.165.136.0/24'):
            with self.subTest(routes=routes):
                self.out.unlink(missing_ok=True)
                self.assertNotEqual(self.setup_profile(routes), 0); self.assertFalse(self.out.exists())
    def test_control_plane_range_next_to_tunnel(self):
        self.assertEqual(self.setup_profile('192.200.0.0/23'), 0)
        nets=[ip.ip_network(n.strip()) for n in self.out.read_text().split('AllowedIPs = ')[1].strip().split(',')]
        self.assertEqual(nets, [ip.ip_network('192.200.1.0/24')])
    def test_already_split(self):
        self.assertEqual(self.setup_profile('192.0.2.0/24'),0); self.assertEqual(self.out.read_text(),self.src.read_text())
    def test_empty_peer(self):
        self.assertNotEqual(self.setup_profile('100.64.0.0/10'),0); self.assertFalse(self.out.exists())

    def test_setup_messages_follow_kit_lang(self):
        en = self.setup_run('192.0.2.0/24', KIT_LANG='en', LANG='ru_RU.UTF-8')  # KIT_LANG wins over the locale
        self.assertEqual(en.returncode, 0, en.stderr)
        self.assertIn('Profile ready. Import it into AmneziaVPN instead of the original.', en.stdout)
        self.assertNotRegex(en.stdout + en.stderr, CYRILLIC)
        self.out.unlink()
        ru = self.setup_run('192.0.2.0/24', KIT_LANG='ru', LANG='C')
        self.assertEqual(ru.returncode, 0, ru.stderr)
        self.assertIn('Профиль готов. Импортируй его в AmneziaWG вместо исходного.', ru.stdout)
        self.out.unlink()
        loc = self.setup_run('192.0.2.0/24', KIT_LANG='', LANG='ru_RU.UTF-8', LC_ALL='', LC_MESSAGES='')  # the locale decides
        self.assertEqual(loc.returncode, 0, loc.stderr)
        self.assertIn('Профиль готов', loc.stdout)
    def test_setup_errors_follow_kit_lang(self):
        for lang, needle in (('en', 'Excluding the reserved ranges would leave a [Peer] section without routes. The source file is unchanged.'),
                             ('ru', 'После исключения служебных диапазонов секция [Peer] останется без маршрутов. Исходник не изменён.')):
            with self.subTest(KIT_LANG=lang):
                r = self.setup_run('100.64.0.0/10', KIT_LANG=lang, LANG='C')
                self.assertEqual(r.returncode, 1)
                self.assertIn(needle, r.stderr)
                self.assertEqual(r.stderr.count('\n'), 1)
                if lang == 'en': self.assertNotRegex(r.stdout + r.stderr, CYRILLIC)
        self.assertEqual(self.setup_profile('192.0.2.0/24'), 0)
        for lang, needle in (('en', 'The output file already exists; choose a new name.'), ('ru', 'Выходной файл существует; выбери новое имя.')):
            with self.subTest(KIT_LANG=lang):
                r = self.setup_run('192.0.2.0/24', KIT_LANG=lang, LANG='C')
                self.assertEqual(r.returncode, 1)
                self.assertIn(needle, r.stderr)
                if lang == 'en': self.assertNotRegex(r.stdout + r.stderr, CYRILLIC)
    def test_profile_reasons_are_specific_and_do_not_echo_input(self):
        missing = ('Missing AllowedIPs in a [Peer] section.', 'В секции [Peer] нет AllowedIPs.')
        cases = [
            ('[Interface]', 'Expected an AWG profile with a [Peer] section.', 'В профиле AmneziaWG нет секции [Peer].'),
            ('[Peer]', *missing),
            ('[Peer]\n[Peer]\nAllowedIPs=::/0', *missing),
            ('[Peer]\nAllowedIPs=::/0\nAllowedIPs=::/0', 'Duplicate AllowedIPs in a [Peer] section.',
             'В секции [Peer] параметр AllowedIPs указан несколько раз.'),
            ('[Peer]\nAllowedIPs=192.0.2.0/24,INPUT_MARKER', 'Invalid address or network in AllowedIPs.',
             'В AllowedIPs указан некорректный адрес или диапазон.'),
        ]
        for body, en, ru in cases:
            data = ('# SOURCE_MARKER\n' + body + '\n').encode()
            self.src.write_bytes(data)
            for lang, reason, suffix in [('en', en, ' The source file is unchanged.'), ('ru', ru, ' Исходник не изменён.')]:
                for flags in ([], ['--check']):
                    with self.subTest(reason=reason, flags=flags):
                        r = run([sys.executable, '-I', PROFILE, *flags, self.src, self.out], KIT_LANG=lang)
                        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, '', reason + suffix + '\n'))
                        self.assertEqual(self.src.read_bytes(), data)
                        self.assertFalse(self.out.exists())

    def test_profile_decode_error_keeps_generic_message(self):
        self.src.write_bytes(b'SOURCE_MARKER\xff')
        r = run([sys.executable, '-I', PROFILE, self.src, self.out], KIT_LANG='en')
        self.assertEqual(r.returncode, 1)
        self.assertIn('UnicodeDecodeError', r.stderr)
        self.assertNotIn('SOURCE_MARKER', r.stdout + r.stderr)
        self.assertFalse(self.out.exists())

    def test_profile_refuses_to_write_inside_the_repository(self):
        # Exercise the script's repository guard in a disposable copy, never next to user files.
        sandbox = self.src.parent / 'repo'
        sandbox.mkdir()
        script = sandbox / 'profile.py'
        script.write_bytes(PROFILE.read_bytes())
        leak = sandbox / 'leak-test.conf'
        self.src.write_text('[Interface]\n[Peer]\nAllowedIPs = 192.0.2.0/24\n')
        for lang, needle in (('en', 'Store the profile with its keys outside the repository.'), ('ru', 'Храни профиль с ключами вне репозитория.')):
            with self.subTest(KIT_LANG=lang):
                r = run([sys.executable, '-I', str(script), str(self.src), str(leak)], KIT_LANG=lang, LANG='C')
                self.assertEqual(r.returncode, 2)
                self.assertIn(needle, r.stderr)
                self.assertFalse(leak.exists())
    def test_profile_without_args_prints_usage_and_exits_2(self):
        for lang in ('en', 'ru'):
            with self.subTest(KIT_LANG=lang):
                r = run([sys.executable, '-I', str(PROFILE)], KIT_LANG=lang, LANG='C')
                self.assertEqual(r.returncode, 2)
                self.assertIn('usage: profile.py', r.stderr)
        r = run([sys.executable, '-I', str(PROFILE), '--help'], KIT_LANG='en', LANG='C')
        self.assertEqual(r.returncode, 0)
        self.assertIn('Prepare a local AmneziaVPN config.', r.stdout)
        self.assertNotRegex(r.stdout, CYRILLIC)
        r = run([sys.executable, '-I', str(PROFILE), '--help'], KIT_LANG='ru', LANG='C')
        self.assertIn('конфиг', r.stdout)

class ConfigMessages(unittest.TestCase):
    HOST, PORT, IP = 'server.tail1234.ts.net', '9443', '100.100.1.2'

    def config(self, *args, **env):
        return run([sys.executable, '-I', str(CONFIG), *args], **{'LC_ALL': '', 'LC_MESSAGES': '', 'LANG': 'C', **env})
    def test_invalid_values_print_the_generic_message_in_the_right_language(self):
        for bad in (('not-a-server', self.PORT, self.IP), (self.HOST, 'abc', self.IP), (self.HOST, self.PORT, '10.0.0.1'), (self.HOST,)):
            for lang, needle in (('en', 'Check --server or local.conf: HOST, PORT, PEER_IP (Tailscale IPv4) and access permissions.'),
                                 ('ru', 'Проверь --server или local.conf: HOST, PORT, PEER_IP (Tailscale IPv4) и права доступа.')):
                with self.subTest(bad=bad, KIT_LANG=lang):
                    r = self.config('validate', *bad, KIT_LANG=lang)
                    self.assertEqual(r.returncode, 1)
                    self.assertEqual(r.stderr, needle + '\n')
        for bad in ('local.conf', 'local.conf', 'local.conf'):
            r = self.config('save', bad, 'not-a-server', self.PORT, self.IP, KIT_LANG='en')
            self.assertEqual((r.returncode, r.stderr), (1, 'Check --server or local.conf: HOST, PORT, PEER_IP (Tailscale IPv4) and access permissions.\n'))
    def test_locale_decides_when_kit_lang_is_empty(self):
        ru = self.config('validate', 'not-a-server', self.PORT, self.IP, KIT_LANG='', LANG='ru_RU.UTF-8')
        self.assertEqual(ru.returncode, 1)
        self.assertIn('Проверь --server или local.conf', ru.stderr)
        en = self.config('validate', 'not-a-server', self.PORT, self.IP, KIT_LANG='', LANG='C')
        self.assertEqual(en.returncode, 1)
        self.assertIn('Check --server or local.conf', en.stderr)
        self.assertNotRegex(en.stdout + en.stderr, CYRILLIC)
    def test_pin_conflict_message_follows_kit_lang(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        hosts = Path(tmp.name)/'hosts'; hosts.write_text(f'100.64.0.5 {self.HOST}\n')
        for lang, needle in (('en', '/etc/hosts conflict: the name is already linked to another IP. Check the entry manually.'),
                             ('ru', 'Конфликт /etc/hosts: имя уже связано с другим IP. Проверь запись вручную.')):
            with self.subTest(KIT_LANG=lang):
                r = self.config('pin', str(hosts), self.HOST, self.IP, KIT_LANG=lang)
                self.assertEqual((r.returncode, r.stderr), (1, needle + '\n'))
                self.assertEqual(hosts.read_text(), f'100.64.0.5 {self.HOST}\n')
    def test_valid_values_and_pin_status_words_ignore_the_language(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        hosts = Path(tmp.name)/'hosts'; hosts.write_text(f'# tailnet-awg-kit: pin\n{self.IP} {self.HOST} # note\n')
        for lang in ('en', 'ru'):
            with self.subTest(KIT_LANG=lang):
                r = self.config('validate', self.HOST, self.PORT, self.IP, KIT_LANG=lang)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))
                r = self.config('pin', str(hosts), self.HOST, self.IP, KIT_LANG=lang)  # install.sh and kit.sh compare these words
                self.assertEqual((r.returncode, r.stdout), (0, 'present\n'))
                r = self.config('pin', str(hosts), 'other.tail1234.ts.net', self.IP, KIT_LANG=lang)
                self.assertEqual((r.returncode, r.stdout), (0, 'missing\n'))

if __name__=='__main__': unittest.main()
