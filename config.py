"""Read and atomically replace a data-only local.conf. Never evaluate shell syntax."""
import ipaddress
import os
from pathlib import Path
import re
import sys
import tempfile

KEYS = ('HOST', 'PORT', 'PEER_IP')


def _lang():
    code = os.environ.get('KIT_LANG', '')[:2].lower()
    if code not in ('en', 'ru'):
        loc = (os.environ.get('LC_ALL', '') + os.environ.get('LC_MESSAGES', '') + os.environ.get('LANG', '')).lower()
        code = 'ru' if 'ru_' in loc else 'en'
    return code


MESSAGES = {'en': {'hosts_conflict': '/etc/hosts conflict: the name is already linked to another IP. Check the entry manually.',
                   'invalid': 'Check --server or local.conf: HOST, PORT, PEER_IP (Tailscale IPv4) and access permissions.'},
            'ru': {'hosts_conflict': 'Конфликт /etc/hosts: имя уже связано с другим IP. Проверь запись вручную.',
                   'invalid': 'Проверь --server или local.conf: HOST, PORT, PEER_IP (Tailscale IPv4) и права доступа.'}}


def validate(host, port, ip):
    label = r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?'
    if len(host) > 253 or not re.fullmatch(rf'{label}(?:\.{label})+', host) or all(part.isdigit() for part in host.split('.')):
        raise ValueError('HOST')  # an IPv4 literal is not a name to pin in /etc/hosts
    if not re.fullmatch(r'0|[1-9][0-9]{0,4}', port) or not 1 <= int(port) <= 65535:
        raise ValueError('PORT')
    addr = ipaddress.IPv4Address(ip)
    if str(addr) != ip or addr not in ipaddress.ip_network('100.64.0.0/10'):
        raise ValueError('PEER_IP')
    return host, port, ip


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('expected a regular file')
    values = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, sep, value = line.partition('=')
        if not sep or key not in KEYS or key in values:
            raise ValueError('invalid or duplicate key')
        values[key] = value
    return validate(*(values[key] for key in KEYS))


def save(path, values):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('expected a regular file')
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as f:
        try:
            for k, v in zip(KEYS, values):
                f.write(f'{k}={v}\n')
            f.close()
            os.replace(f.name, path)
        except BaseException:
            Path(f.name).unlink(missing_ok=True)
            raise


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'pin':
            path, host, ip = sys.argv[2:]
            matches = set()
            for raw in Path(path).read_text(encoding='utf-8', errors='replace').splitlines():
                fields = raw.partition('#')[0].lower().split()
                if host.lower() in fields[1:]:
                    matches.add(fields[0])
            if matches - {ip}:
                sys.exit(MESSAGES[_lang()]['hosts_conflict'])
            print('present' if matches else 'missing')
        elif sys.argv[1] == 'read':
            print(':'.join(read(Path(sys.argv[2]))))
        elif sys.argv[1] == 'validate':
            validate(*sys.argv[2:])
        elif sys.argv[1] == 'save':
            save(Path(sys.argv[2]), validate(*sys.argv[3:]))
        else:
            sys.exit(2)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        sys.exit(MESSAGES[_lang()]['invalid'])
