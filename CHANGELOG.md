# Changelog

Формат — [Keep a Changelog](https://keepachangelog.com/ru/), версии — [SemVer](https://semver.org/).

## [1.0.0] — 2026-12-15

### Добавлено
- Демон `local.tailnet-kit.relays` (`relay/sync.py`, `relay/manage.sh`): host-маршруты к IPv4 реле Tailscale через физический шлюз, журнал своих маршрутов на время загрузки, присвоение «ничьих» протухших маршрутов с нашей парой, снятие своей scoped-копии перед ремонтом, опциональный PF в отдельном anchor.
- `profile.py` / `kit.sh setup`: split-профиль AmneziaVPN с исключениями `100.64.0.0/10`, `fd7a:115c:a1e0::/48`, `192.200.0.0/24`, `199.165.136.0/24`.
- `kit.sh verify`: десять проверок (Tailscale, демон, маршруты, HTTPS, `/etc/hosts`, под AWG — control plane и DNS, netcheck) с подсказками и кодом возврата.
- `kit.sh check | diagnose | recover`.
- `install.sh`: установка одним скриптом (`--dry-run`, `--yes`, идемпототентный pin `/etc/hosts`, подготовка профиля `--awg-conf`).
- README на английском и русском, `SECURITY.md` (модель угроз в двух треках), CI (тесты, shellcheck, pyflakes, privacy-check), `tools/privacy-check.sh`.

### Исправлено в ходе подготовки
- Статические маршруты после смены DHCP-адреса сохраняли устаревший исходный IP: TCP к реле падал с `EADDRNOTAVAIL`, UDP уходил со старым адресом. Демон теперь спрашивает ядро, какой source оно выберет, и пересоздаёт маршрут (#1).
- Scoped-копия нашего маршрута (`UGHSI`) блокировала ремонт навсегда (#2).
- Control plane Tailscale уходил в туннель AWG → `offline`, `no netmap` (#3).

[1.0.0]: https://github.com/Muryginds/tailnet-awg-kit/releases/tag/v1.0.0
