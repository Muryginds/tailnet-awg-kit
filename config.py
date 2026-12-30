"""Read and atomically replace a data-only local.conf. Never evaluate shell syntax."""
import hashlib
import ipaddress
import stat
import os
from pathlib import Path
import re
import sys
import tempfile

KEYS = ('HOST', 'PORT', 'PEER_IP')


def _lang():
    code = os.environ.get('KIT_LANG', '').split('_', 1)[0]
    if code not in ('en', 'ru'):
        loc = (os.environ.get('LC_ALL', '') + os.environ.get('LC_MESSAGES', '') + os.environ.get('LANG', '')).lower()
        code = 'ru' if 'ru_' in loc else 'en'
    return code


MESSAGES = {'en': {'hosts_conflict': '/etc/hosts conflict: the name is already linked to another IP. Check the entry manually.',
                   'pin_mismatch': 'Old or ambiguous tailnet-awg-kit entry in /etc/hosts. Check it against local.conf before changing the server. Nothing was changed.',
                   'invalid': 'Check --server or local.conf: HOST, PORT, PEER_IP (Tailscale IPv4) and access permissions.'},
            'ru': {'hosts_conflict': 'Конфликт /etc/hosts: имя уже связано с другим IP. Проверь запись вручную.',
                   'pin_mismatch': 'В /etc/hosts другая или неоднозначная запись tailnet-awg-kit. До смены сервера сверь её с local.conf. Изменений нет.',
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


MARKER = '# tailnet-awg-kit: имя сервера для работы под AmneziaVPN'.encode()
TRAILER = b' # tailnet-awg-kit'


def hosts_bytes(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError('not a regular hosts file')
    return path.read_bytes()


def unpin(data, ip, host):
    # Match the entire installed record. Never infer ownership from adjacency.
    pin = f'{ip} {host}'.encode('ascii')
    rows = data.splitlines(keepends=True)
    marked = [i for i, row in enumerate(rows) if b'# tailnet-awg-kit' in row]
    if len(marked) != 1:
        raise ValueError('ambiguous marker')
    start = marked[0]
    end = start + 1
    if rows[start] == MARKER + b'\n' and rows[end:end + 1] == [pin + b'\n']:
        end += 1
        if start and rows[start - 1] == b'\n':
            start -= 1
    elif rows[start] != pin + TRAILER + b'\n':
        raise ValueError('modified record')
    return b''.join(rows[:start] + rows[end:]), rows[start:end]


def plan_unpin(path, config, preview):
    data = hosts_bytes(path)
    if b'# tailnet-awg-kit' not in data:
        return
    host, _, ip = read(config)
    _, removed = unpin(data, ip, host)
    if preview:
        sys.stdout.buffer.write(b''.join(removed))
    else:
        print(f'{hashlib.sha256(data).hexdigest()}:{ip}:{host}')


def apply_unpin(path, plan):
    # Only the privileged writer creates a sibling, and only in the system directory.
    # Rebuild from the current file, not from a user-writable replacement passed to sudo.
    if os.geteuid() == 0 and str(path) != '/etc/hosts':
        raise ValueError('unexpected hosts path')
    digest, ip, host = plan.split(':')
    validate(host, '443', ip)
    data = hosts_bytes(path)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('changed since preview')
    updated, removed = unpin(data, ip, host)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(updated)
            tmp.flush()
            if os.geteuid() == 0:
                os.fchown(tmp.fileno(), 0, 0)
            os.fchmod(tmp.fileno(), 0o644)
            os.fsync(tmp.fileno())
            tmp.close()
            if hosts_bytes(path) != data:
                raise ValueError('hosts changed during removal')
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    if hosts_bytes(path) != updated:
        raise ValueError('verification failed')
    print(len(removed))


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'unpin-plan':
            plan_unpin(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4] == '1')
        elif sys.argv[1] == 'unpin-apply':
            apply_unpin(Path(sys.argv[2]), sys.argv[3])
        elif sys.argv[1] in ('pin', 'pin-plan'):
            path, host, ip = sys.argv[2:]
            planning = sys.argv[1] == 'pin-plan'
            data = hosts_bytes(Path(path)) if planning else Path(path).read_bytes()
            if planning and b'# tailnet-awg-kit' in data:
                # Saving this target must not invalidate the remover's proof of ownership.
                try:
                    unpin(data, ip, host)
                except ValueError:
                    sys.exit(MESSAGES[_lang()]['pin_mismatch'])
            matches = set()
            for raw in data.decode('utf-8', errors='replace').splitlines():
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
        if sys.argv[1:2] in (['unpin-plan'], ['unpin-apply']):
            sys.exit(4)  # caller supplies the localized manual-inspection message
        sys.exit(MESSAGES[_lang()]['invalid'])
