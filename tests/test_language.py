"""The language a user-facing script chose survives sudo.

sudo may filter KIT_LANG even when it preserves locale variables. To avoid depending on the
local policy, every such call, and every hint that shows such a command to the user,
names the language in the command line itself (`sudo KIT_LANG=ru sh ...`).
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ('kit.sh', 'install.sh', 'uninstall.sh', 'upgrade.sh', 'awg-autostart.sh',
           'relay/manage.sh', 'relay/awg-autostart-job.sh')
PYTHON = ('relay/events.py', 'relay/autostart.py', 'relay/sync.py', 'config.py', 'profile.py')
NAMED = r'(?:"KIT_LANG=\$KIT_LANG_CODE"|KIT_LANG=\$KIT_LANG_CODE|KIT_LANG=%s|KIT_LANG=(?:en|ru))'
# `sudo` followed by a shell or an interpreter that starts a kit script with a message catalog.
SUDO_CALL = re.compile(r'(?<![\w-])sudo\s+(?P<lang>' + NAMED + r')?\s*(?P<cmd>sh|/usr/bin/python3|python3)\b')
# Elevations that start config.py or relay/sync.py. They print English only: unpin-apply reports
# the number of removed lines, and sync.py asks its one translated question under --migrate alone.
ALLOWED = {'uninstall.sh': ('sudo /usr/bin/python3 -I "$ROOT/config.py" unpin-apply',),
           'kit.sh': ('sudo /usr/bin/python3 -I relay/sync.py --apply %s',)}
MESSAGE = re.compile(r"(?m)^\s*msg_(?P<lang>en|ru)_(?P<id>\w+)='(?P<text>.*?)'(?=\n)", re.S)


def violations(lines, allowed=()):
    """Numbers of the lines where sudo starts a kit script without naming the language."""
    found = []
    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith('#'):
            continue
        calls = list(SUDO_CALL.finditer(line))
        if any(call.group('lang') is None for call in calls) and not any(skip in line for skip in allowed):
            found.append(number)
    return found


def without_language(line):
    """The same line with the language dropped from every sudo command line it shows."""
    return SUDO_CALL.sub(lambda m: 'sudo ' + m.group('cmd') if m.group('lang') else m.group(0), line)


def clean_env(**case):
    """Simulate a minimal environment: PATH only, plus what is named."""
    env = {'PATH': '/usr/bin:/bin'}
    env.update({key: value for key, value in case.items() if value is not None})
    return env


def expected(kit_lang, lc_all, lang, lc_messages):
    """Documented rule: KIT_LANG=en|ru wins (a locale suffix such as ru_RU.UTF-8 is allowed);
    otherwise a ru_* locale in LC_ALL, LC_MESSAGES or LANG selects Russian, everything else English."""
    if kit_lang is not None and kit_lang.split('_')[0] in ('en', 'ru'):
        return kit_lang.split('_')[0]
    return 'ru' if 'ru_' in ((lc_all or '') + (lc_messages or '') + (lang or '')).lower() else 'en'


def resolve_sh(env):
    code = '. "$1"; printf %s "$KIT_LANG_CODE"'
    return subprocess.run(['sh', '-c', code, 'sh', str(ROOT / 'tools/msg.sh')], env=env,
                          capture_output=True, text=True, timeout=20).stdout.strip()


def resolve_manage(env):
    # manage.sh resolves the language inline (the installed copy cannot source tools/msg.sh).
    text = (ROOT / 'relay/manage.sh').read_text()
    block = text[text.index('_kit_lang='):]
    block = block[:block.index('\nesac') + len('\nesac')]
    return subprocess.run(['sh', '-c', block + '; printf %s "$L"'], env=env,
                          capture_output=True, text=True, timeout=20).stdout.strip()


def resolve_python(module):
    def resolve(env):
        code = 'import sys; sys.path.insert(0, sys.argv[1]); import ' + module + '; print(' + module + '._lang())'
        return subprocess.run([sys.executable, '-I', '-c', code, str(ROOT)], env=env,
                              capture_output=True, text=True, timeout=20).stdout.strip()
    return resolve


class LanguageAcrossSudo(unittest.TestCase):
    def test_every_sudo_call_names_the_language_in_the_command_line(self):
        for name in SCRIPTS + PYTHON:
            with self.subTest(file=name):
                lines = (ROOT / name).read_text().splitlines()
                self.assertEqual(violations(lines, ALLOWED.get(name, ())), [])

    def test_the_rule_names_the_exact_line_that_lost_the_language(self):
        # A probe for the rule itself: with the language removed, the same line must be reported.
        seen = 0
        for name in SCRIPTS + PYTHON:
            for number, line in enumerate((ROOT / name).read_text().splitlines(), 1):
                if not line.lstrip().startswith('#') and any(c.group('lang') for c in SUDO_CALL.finditer(line)):
                    seen += 1
                    with self.subTest(file=name, line=number):
                        self.assertEqual(violations([without_language(line)]), [1])
        # Enough lines carry a language for the probe above to be more than a single example.
        self.assertGreaterEqual(seen, 10)

    def test_hint_pairs_substitute_the_language_the_same_way(self):
        for name in ('kit.sh', 'install.sh', 'uninstall.sh', 'upgrade.sh'):
            catalog = {}
            for match in MESSAGE.finditer((ROOT / name).read_text()):
                catalog.setdefault(match.group('id'), {})[match.group('lang')] = match.group('text')
            for key, pair in sorted(catalog.items()):
                if 'KIT_LANG=' in ''.join(pair.values()):
                    with self.subTest(script=name, message=key):
                        self.assertEqual(set(pair), {'en', 'ru'})
                        self.assertEqual(pair['en'].count('KIT_LANG=%s'), 1)
                        self.assertEqual(pair['ru'].count('KIT_LANG=%s'), 1)

    def test_resolvers_agree_and_pick_english_when_the_environment_is_empty(self):
        # msg.sh is the reference; config.py, profile.py and manage.sh repeat its rule. The first
        # case models a child with neither an explicit language nor a locale.
        cases = [
            {},
            {'KIT_LANG': ''},
            {'LC_ALL': 'C'},
            {'KIT_LANG': 'ru'},
            {'KIT_LANG': 'en'},
            {'KIT_LANG': 'ru', 'LANG': 'en_US.UTF-8'},
            {'LANG': 'ru_RU.UTF-8'},
            {'LC_ALL': 'ru_RU.UTF-8', 'LANG': 'C'},
            {'KIT_LANG': 'ru_RU.UTF-8'},
            {'KIT_LANG': 'en_US.UTF-8', 'LANG': 'ru_RU.UTF-8'},
            {'KIT_LANG': 'de', 'LANG': 'ru_RU.UTF-8'},
            {'KIT_LANG': 'de', 'LC_ALL': 'C'},
            {'KIT_LANG': 'rux', 'LANG': 'C'},
            {'KIT_LANG': 'enu', 'LANG': 'ru_RU.UTF-8'},
            {'KIT_LANG': 'ru-RU', 'LANG': 'C'},
            {'KIT_LANG': 'RU', 'LANG': 'C'},
            {'KIT_LANG': 'russian', 'LANG': 'C'},
            {'KIT_LANG': 'enough', 'LC_MESSAGES': 'ru_RU.UTF-8'},
            {'KIT_LANG': 'ru_RU.UTF-8', 'LC_MESSAGES': 'en_US.UTF-8'},
            {'LANG': 'en_US.UTF-8'},
        ]
        resolvers = (('msg.sh', resolve_sh), ('relay/manage.sh', resolve_manage),
                     ('config.py', resolve_python('config')), ('profile.py', resolve_python('profile')))
        for case in cases:
            want = expected(case.get('KIT_LANG'), case.get('LC_ALL'), case.get('LANG'), case.get('LC_MESSAGES'))
            for name, resolve in resolvers:
                with self.subTest(case=case, resolver=name):
                    self.assertEqual(resolve(clean_env(**case)), want)


if __name__ == '__main__':
    unittest.main()
