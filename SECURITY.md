# Security / Безопасность

**English summary.** Run the installer and diagnostics as a regular user. The installer uses sudo for an optional hosts entry, the one-time service manager and the optional autostart job (root, at most one attempt in the first 180 seconds of a subsequent boot; no enable, policy reset or timer). This requires the supported vendor plist and signature, root-owned files and an explicit enabled launchd entry. This does not verify background consent; never deploy against policy. Keep matching source for removal. A protected lock with the last boot ID remains to prevent races. The privileged daemon validates route arguments, manages public IPv4 relay host routes and keeps a root-only journal. It does not change the default route, DNS, global PF rules or KillSwitch. Optional PF support requires a dedicated anchor. Only `recover --reconnect` can disconnect Tailscale; keep backup access.

The default policy does not take over unmanaged routes. `--migrate` requests individual consent on the initial apply; `--adopt-stale` grants continuing permission for stale matching routes, which can later be removed. Matching the gateway and interface does not establish ownership. Relay traffic bypasses the VPN. The kit needs no stored credentials in the repository. The optional profile converter handles key material locally; never publish the input or output.

**Границы защиты.** Трафик к реле идёт вне туннеля. Скрипты не меняют KillSwitch. Без него трафик при обрыве VPN может пойти напрямую. Для `recover --reconnect` нужен запасной доступ: Tailscale может остаться выключенным.

## Что выполняется с правами администратора

| Компонент | Права | Что делает | Чего не делает |
|---|---|---|---|
| `relay/manage.sh install/remove` | root, один раз, через `sudo` | копирует `relay/sync.py` → `/Library/PrivilegedHelperTools/local.tailnet-kit.relays.py` и `relay/job.plist` → `/Library/LaunchDaemons/…` (root:wheel, 0644), регистрирует LaunchDaemon, пишет журнал в `/var/log/local.tailnet-kit.install.log` | не трогает чужие plist и службы (кроме подтверждённого в терминале переноса прежнего `local.tailscale-awg-bypass`), не меняет PF вне своего anchor |
| `awg-autostart.sh install/remove` и `local.tailnet-kit.awg-autostart` | `sudo` для изменения, задача root | В `/Library/PrivilegedHelperTools/` ставит `.sh` (0755), `.py` (0644, Python `-I -B`) и сохраняет скрытый файл блокировки (0600, идентификатор последней загрузки); в `/Library/LaunchDaemons/` — свой plist. Однократный `RunAtLoad`, окно 180 с. Перед запуском проверяются plist приложения, права, подпись `AmneziaVPN-service` команды `X7UJ388FXK` и явное разрешение launchd. Только код `113` означает отсутствие. | Не включает отключённую службу, не изменяет настройки фоновой работы, файлы приложения и маршруты. Не распознаёт намеренную выгрузку до проверки. При отказе регистрации пытается откатить только свои файлы; при неопределённом состоянии сохраняет их для проверки. Блокировка остаётся после удаления. |
| `relay/sync.py --apply` (демон, каждые 300 с) | root | читает `netstat`, `ifconfig`, `sysctl`; запрашивает карту реле у Tailscale CLI **от имени пользователя консоли** (`sudo -n -u #uid`); добавляет/удаляет только host-маршруты `<публичный IPv4 реле> → физический шлюз` (≤1024 адресов, `is_global`, интерфейс `en[0-9]+`); ведёт журнал `/private/var/run/local.tailnet-kit.relays.routes/owned.json` | не меняет default, DNS, PF (кроме opt-in `--pf` в заранее созданном пустом anchor), не читает и не пишет ключи, профили VPN и пользовательские файлы |
| `install.sh` | пользователь; `sudo` — только по шагам и после подтверждения или `--yes` | для указанного HTTPS-сервера пишет `local.conf` (0600) и две строки в `/etc/hosts` (с меткой `# tailnet-awg-kit`); вызывает `relay/manage.sh install` и `kit.sh verify` | не запускается от root, не читает `.conf` профиля AWG, кроме явного `--awg-conf` (тогда `profile.py` копирует его в новый файл 0600 вне репозитория; ключи не печатаются) |
| `kit.sh verify / check / diagnose` | пользователь, без `sudo`; `local.conf` читается как данные | только читает состояние | ничего не меняет (только `recover --reconnect` может переподключить лишь Tailscale от имени пользователя) |

## Модель угроз

Устанавливайте только из проверенной копии, недоступной для записи другим пользователям. `sudo` доверяет скрипту установки, шаблону plist и коду службы. На общем Mac пользователь консоли влияет на исходные данные службы. Совпадающая одиночная статическая scoped-запись при управляемом основном маршруте считается его копией. Ядро не гарантирует такую атрибуцию: не используйте автоматическую установку при сторонних правилах к тем же адресам.

**Атакующий — локальный пользователь без прав на том же Mac** (или процесс, способный подменять вывод Tailscale CLI от имени пользователя консоли).

- Может заранее создать host- или scoped-маршруты к адресам реле с другой парой шлюз/интерфейс → демон считает их чужими и **не трогает**; обход реле отключается, `kit.sh verify` покажет `conflicts`/`other-path`. Это отказ в обслуживании обхода, не эскалация привилегий; принято сознательно («никогда не присваивать чужое»).
- Может подставить карту с произвольными публичными IPv4 (≤1024) → root добавит host-маршруты к ним через шлюз физического интерфейса. Последствие — трафик к этим адресам обойдёт VPN-туннель; это то же, что получает атакующий, контролируя Tailscale пользователя. Ограничения: только публичные IPv4, только через уже существующий шлюз, не более 1024 адресов.
- **Не может:** читать или менять журнал демона (root, 0700/0600, `O_NOFOLLOW`, одна ссылка, лимит 256 КиБ, проверка владельца); заставить демона удалить маршрут вне журнала — кроме устаревших `stale-unmanaged` с совпадающими шлюзом и интерфейсом при явном `--migrate` (разовое подтверждение каждой записи) или `--adopt-stale` (постоянное разрешение) и совпадающих scoped-копий управляемых маршрутов; внедрить аргументы в `route` (каждый IP, `enN`, `utunN` валидируются регулярным выражением до запуска); подменить установку (`manage.sh` сверяет `sync.py` байт-в-байт, поле `TailnetKitFormat`, отказывается при symlink и при чужом содержимом).

**Атакующий знает содержимое репозитория.** В нём нет ключей, адресов и имён чужих сетей: `.gitignore` — белый список, `tools/privacy-check.sh` и CI проверяют файлы, историю и авторов коммитов (допускаются только `@users.noreply.github.com`). Знание меток (`local.tailnet-kit.relays`, пути plist и журнала) ничего не даёт без прав root: все защищаемые пути принадлежат root. PF-режим opt-in требует включённый PF и заранее созданный пустой anchor — скрипт отказывается работать в чужих anchor и никогда не правит глобальные правила.

**Данные.** Вне Git остаются `local.conf` (имя, порт и Tailscale-IP сервера), профили AWG (`*.conf`), журнал установки. `kit.sh diagnose` печатает маршрут и ping (приватный вывод) — не вставляйте его в issue без удаления адресов.

## Обновление и откат

Демон обновляется только переустановкой из каталога установленной версии: `sh upgrade.sh` проверяет обновление и возможность fast-forward до удаления службы, затем обновляет файлы до проверенного коммита и переустанавливает службу. Используйте только доверенную ветку. `remove` удаляет управляемые маршруты, включая принятые ранее. Старый журнал не различает созданные и принятые записи. Не включайте `--adopt-stale` на машине с неизвестными маршрутами. Полный откат — `sh uninstall.sh --dry-run`, затем `sh uninstall.sh` и снятие исключений в AmneziaVPN. Неподтверждённую запись в `/etc/hosts` проверьте вручную. Не публикуйте предпросмотр с адресами.

## Сообщить о проблеме

Если доступна кнопка GitHub → **Security → Report a vulnerability**, используйте её. Иначе попросите автора в issue указать приватный канал, **без** описания проблемы, логов и данных сети.

Use private reporting if available. Otherwise ask the maintainer for a private channel without disclosing details publicly.
