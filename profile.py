"""Prepare a local AmneziaWG config. No network, no key material in diagnostics."""
import argparse
import ipaddress
import os
from pathlib import Path

EXCLUDES = tuple(map(ipaddress.ip_network, ('100.64.0.0/10', 'fd7a:115c:a1e0::/48')))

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
                raise ValueError('У Peer отсутствует AllowedIPs')
            section = body.strip().lower()
            if section == '[peer]':
                peers += 1
                changed_peer = False
        key, sep, values = body.partition('=')
        if section == '[peer]' and sep and key.strip().lower() == 'allowedips':
            if changed_peer:
                raise ValueError('Повторяющийся AllowedIPs: настрой профиль вручную')
            changed_peer = True
            nets = [ipaddress.ip_network(n.strip(), strict=True) for n in values.split(',')]
            parts = []
            for net in nets:
                ex = EXCLUDES[0 if net.version == 4 else 1]
                if not net.overlaps(ex): parts.append(net)
                elif not net.subnet_of(ex): parts.extend(net.address_exclude(ex))
            if not parts: raise ValueError('Peer остался бы без маршрутов')
            if parts != nets:
                raw = key+'= '+', '.join(map(str, parts))+(' '+comment+suffix if comment else '')+ending
        result.append(raw)
    if not peers or (section == '[peer]' and not changed_peer):
        raise ValueError('Ожидался AWG .conf с [Peer] и AllowedIPs')
    return ''.join(result)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path); parser.add_argument('destination', type=Path)
    args=parser.parse_args()
    if Path(__file__).resolve().parent in args.destination.resolve().parents:
        parser.exit(2, 'Храни профиль с ключами вне репозитория.\n')
    try:
        text=convert(args.source.read_bytes().decode('utf-8-sig'))
        with os.fdopen(os.open(args.destination, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600),'wb') as f:
            f.write(text.encode('utf-8'))
    except FileExistsError: parser.exit(1,'Выходной файл существует; выбери новое имя.\n')
    except (ValueError,OSError) as exc: parser.exit(1,'Проверь формат .conf, AllowedIPs и права доступа ('+type(exc).__name__+'). Исходник не изменён.\n')
    print('Профиль готов. Импортируй его в AmneziaWG вместо исходного.')

if __name__ == '__main__': main()
