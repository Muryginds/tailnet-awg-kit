"""Prepare a local AmneziaWG config. No network, no key material in diagnostics."""
import argparse
import ipaddress
import os
from pathlib import Path


def _lang():
    code = os.environ.get('KIT_LANG', '').split('_', 1)[0]
    if code not in ('en', 'ru'):
        loc = (os.environ.get('LC_ALL', '') + os.environ.get('LC_MESSAGES', '') + os.environ.get('LANG', '')).lower()
        code = 'ru' if 'ru_' in loc else 'en'
    return code


MESSAGES = {'en': {'description': 'Prepare a local AmneziaVPN config. No network, no key material in diagnostics.',
                   'ready': 'Profile ready. Import it into AmneziaVPN instead of the original.',
                   'inside_repo': 'Store the profile with its keys outside the repository.',
                   'output_exists': 'The output file already exists; choose a new name.',
                   'reason': '{detail} The source file is unchanged.',
                   'no_peer': 'Expected an AWG profile with a [Peer] section.',
                   'missing': 'Missing AllowedIPs in a [Peer] section.',
                   'duplicate': 'Duplicate AllowedIPs in a [Peer] section.',
                   'bad_network': 'Invalid address or network in AllowedIPs.',
                   'empty_peer': 'Excluding the reserved ranges would leave a [Peer] section without routes.',
                   'invalid_conf': 'Check the .conf format, AllowedIPs and file permissions ({exc}). The source file is unchanged.'},
            'ru': {'description': 'Готовит локальный конфиг AmneziaWG. Без сети, без ключей в диагностике.',
                   'ready': 'Профиль готов. Импортируй его в AmneziaWG вместо исходного.',
                   'inside_repo': 'Храни профиль с ключами вне репозитория.',
                   'output_exists': 'Выходной файл существует; выбери новое имя.',
                   'reason': '{detail} Исходник не изменён.',
                   'no_peer': 'В профиле AmneziaWG нет секции [Peer].',
                   'missing': 'В секции [Peer] нет AllowedIPs.',
                   'duplicate': 'В секции [Peer] параметр AllowedIPs указан несколько раз.',
                   'bad_network': 'В AllowedIPs указан некорректный адрес или диапазон.',
                   'empty_peer': 'После исключения служебных диапазонов секция [Peer] останется без маршрутов.',
                   'invalid_conf': 'Проверь формат .conf, AllowedIPs и права доступа ({exc}). Исходник не изменён.'}}

EXCLUDES = tuple(map(ipaddress.ip_network, (
    '100.64.0.0/10',      # Tailscale address space
    '192.200.0.0/24',     # controlplane.tailscale.com, login.tailscale.com
    '199.165.136.0/24',   # log.tailscale.com
    '2606:b740:49::/48',  # control and login (IPv6)
    '2606:b740:1::/48',   # logging (IPv6)
    'fd7a:115c:a1e0::/48')))


def around(piece, ex):
    """piece minus ex, as networks."""
    if piece.subnet_of(ex):
        return ()
    if piece.overlaps(ex):
        return piece.address_exclude(ex)
    return (piece,)


def exclude(net):
    """Parts of net that stay inside the tunnel once every excluded range is removed."""
    parts = [net]
    for ex in EXCLUDES:
        if ex.version == net.version:
            parts = [part for piece in parts for part in around(piece, ex)]
    return parts


class ProfileError(ValueError):
    """A fixed message ID, never data from the input or an exception string."""


def convert(text):
    section = None
    changed_peer = False
    peers = 0
    result = []
    for raw in text.splitlines(keepends=True):
        body, comment, suffix = raw.rstrip('\r\n').partition('#')
        ending = raw[len(raw.rstrip('\r\n')):]
        if body.strip().startswith('['):
            if section == '[peer]' and not changed_peer:
                raise ProfileError('missing')
            section = body.strip().lower()
            if section == '[peer]':
                peers += 1
                changed_peer = False
        key, sep, values = body.partition('=')
        if section == '[peer]' and sep and key.strip().lower() == 'allowedips':
            if changed_peer:
                raise ProfileError('duplicate')
            changed_peer = True
            try:
                nets = [ipaddress.ip_network(n.strip(), strict=True) for n in values.split(',')]
            except ValueError:
                # ipaddress exceptions can contain the supplied text.
                raise ProfileError('bad_network') from None
            parts = []
            for net in nets:
                parts.extend(exclude(net))
            if not parts:
                raise ProfileError('empty_peer')
            if parts != nets:
                raw = key+'= '+', '.join(map(str, parts))+(' '+comment+suffix if comment else '')+ending
        result.append(raw)
    if not peers:
        raise ProfileError('no_peer')
    if section == '[peer]' and not changed_peer:
        raise ProfileError('missing')
    return ''.join(result)

def main():
    lang = _lang()
    parser=argparse.ArgumentParser(description=MESSAGES[lang]['description'])
    parser.add_argument('--check', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('source', type=Path); parser.add_argument('destination', type=Path)
    args=parser.parse_args()
    if Path(__file__).resolve().parent in args.destination.resolve().parents:
        parser.exit(2, MESSAGES[lang]['inside_repo']+'\n')
    try:
        if not args.source.is_file():
            raise ValueError('not a regular profile')
        text=convert(args.source.read_bytes().decode('utf-8-sig'))
        if args.check:
            if args.destination.exists() or args.destination.is_symlink():
                raise FileExistsError
            if not os.access(args.destination.parent, os.W_OK | os.X_OK):
                raise PermissionError
            return
        with os.fdopen(os.open(args.destination, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600),'wb') as f:
            f.write(text.encode('utf-8'))
    except ProfileError as exc:
        messages = MESSAGES[lang]
        parser.exit(1, messages['reason'].format(detail=messages[exc.args[0]]) + '\n')
    except FileExistsError: parser.exit(1,MESSAGES[lang]['output_exists']+'\n')
    except (ValueError,OSError) as exc: parser.exit(1,MESSAGES[lang]['invalid_conf'].format(exc=type(exc).__name__)+'\n')
    print(MESSAGES[lang]['ready'])

if __name__ == '__main__': main()
