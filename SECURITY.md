# Security / Безопасность

**English summary.** The kit runs exactly two things with root: a one-time installer (`relay/manage.sh`) that copies two root-owned files and registers a LaunchDaemon, and the daemon itself (`relay/sync.py --apply`, every 5 minutes) that adds and removes *host routes to public Tailscale relay IPv4 addresses via the physical gateway* and keeps a root-only journal of the routes it created. It never changes the default route, DNS, system settings or global PF rules (PF is opt-in, in a dedicated empty anchor), never reads or writes VPN keys, and validates every argument before calling `route`. The repository contains no secrets; an attacker who knows its contents gains nothing without root. Report issues via GitHub private vulnerability reporting.

## Что выполняется с правами администратора

| Компонент | Права | Что делает | Чего не делает |
|---|---|---|---|
| `relay/manage.sh install/remove` | root, один раз, через `sudo` | копирует `relay/sync.py` → `/Library/PrivilegedHelperTools/local.tailnet-kit.relays.py` и `relay/job.plist` → `/Library/LaunchDaemons/…` (root:wheel, 0644), регистрирует LaunchDaemon, пишет журнал в `/var/log/local.tailnet-kit.install.log` | не трогает чужие plist и службы (кроме подтверждённого в терминале переноса прежнего `local.tailscale-awg-bypass`), не меняет PF вне своего anchor |
| `relay/sync.py --apply` (демон, каждые 300 с) | root | читает `netstat`, `ifconfig`, `sysctl`; запрашивает карту реле у Tailscale CLI **от имени пользователя консоли** (`sudo -n -u #uid`); добавляет/удаляет только host-маршруты `<публичный IPv4 реле> → физический шлюз` (≤1024 адресов, `is_global`, интерфейс `en[0-9]+`); ведёт журнал `/private/var/run/local.tailnet-kit.relays.routes/owned.json` | не меняет default, DNS, PF (кроме opt-in `--pf` в заранее созданном пустом anchor), не читает и не пишет ключи, профили VPN и пользовательские файлы |
| `install.sh` | пользователь; `sudo` — только по шагам и с явным вопросом | пишет `local.conf` (0600) и две строки в `/etc/hosts` (с меткой `# tailnet-awg-kit`); вызывает `relay/manage.sh install` и `kit.sh verify` | не запускается от root, не читает `.conf` профиля AWG, кроме явного `--awg-conf` (тогда `profile.py` копирует его в новый файл 0600 вне репозитория; ключи не печатаются) |
| `kit.sh verify / check / diagnose` | пользователь (или `sudo sh kit.sh verify` — тогда PATH сбрасывается в `secure_path`) | только читает состояние | ничего не меняет (`recover` переподключает лишь Tailscale от имени пользователя) |

## Модель угроз

**Атакующий — локальный пользователь без прав на том же Mac** (или процесс, способный подменять вывод Tailscale CLI от имени пользователя консоли).

- Может заранее создать host- или scoped-маршруты к адресам реле с другой парой шлюз/интерфейс → демон считает их чужими и **не трогает**; обход реле отключается, `kit.sh verify` покажет `conflicts`/`other-path`. Это отказ в обслуживании обхода, не эскалация привилегий; принято сознательно («никогда не присваивать чужое»).
- Может подставить карту с произвольными публичными IPv4 (≤1024) → root добавит host-маршруты к ним через шлюз физического интерфейса. Последствие — трафик к этим адресам обойдёт VPN-туннель; это то же, что получает атакующий, контролируя Tailscale пользователя. Ограничения: только публичные IPv4, только через уже существующий шлюз, не более 1024 адресов.
- **Не может:** читать или менять журнал демона (root, 0700/0600, `O_NOFOLLOW`, одна ссылка, лимит 256 КиБ, проверка владельца); заставить демона удалить маршрут вне журнала — кроме verifiably-протухших `stale-unmanaged` ровно с нашей парой и scoped-копий **наших же** маршрутов; внедрить аргументы в `route` (каждый IP, `enN`, `utunN` валидируются регулярным выражением до запуска); подменить установку (`manage.sh` сверяет `sync.py` байт-в-байт, поле `TailnetKitFormat`, отказывается при symlink и при чужом содержимом).

**Атакующий знает содержимое репозитория.** В нём нет ключей, адресов и имён чужих сетей: `.gitignore` — белый список, `tools/privacy-check.sh` и CI проверяют файлы, историю и авторов коммитов (допускаются только `@users.noreply.github.com`). Знание меток (`local.tailnet-kit.relays`, пути plist и журнала) ничего не даёт без прав root: все защищаемые пути принадлежат root. PF-режим opt-in требует включённый PF и заранее созданный пустой anchor — скрипт отказывается работать в чужих anchor и никогда не правит глобальные правила.

**Данные.** Вне Git остаются `local.conf` (имя, порт и Tailscale-IP сервера), профили AWG (`*.conf`), журнал установки. `kit.sh diagnose` печатает маршрут и ping (приватный вывод) — не вставляйте его в issue без удаления адресов.

## Обновление и откат

Демон обновляется только переустановкой из каталога установленной версии: `sudo sh relay/manage.sh remove` → `git pull` → `sudo sh relay/manage.sh install auto`. `remove` удаляет только маршруты из журнала демона. Полный откат — `remove`, удалить две строки с меткой `# tailnet-awg-kit` в `/etc/hosts`, снять исключения в AmneziaVPN.

## Сообщить о проблеме

GitHub → **Security → Report a vulnerability** (private vulnerability reporting). Не открывайте issue с деталями эксплуатации.
