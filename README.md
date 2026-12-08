# Tailscale + AmneziaWG на macOS

## Настройка

Нужны Python 3, Tailscale с выполненным входом и экспортированный текстовый профиль AmneziaWG (`.conf`, не `vpn://`). Выполни из каталога проекта:

```sh
sh kit.sh setup ~/Downloads/original.conf ~/Downloads/awg-split.conf
```

Скрипт исключит `100.64.0.0/10` и `fd7a:115c:a1e0::/48` из `AllowedIPs` каждого peer. Остальные сети останутся в AWG. Ключи и параметры обфускации сохраняются; исходный файл не меняется. Копия содержит ключи: храни её вне Git.

1. Импортируй `awg-split.conf` в AmneziaWG и включи его **вместо** старого профиля.
2. Подключи Tailscale после AWG. Если он уже подключён, отключи и подключи **только Tailscale**; дождись окончания `Starting`.
3. Открой свой сервис по адресу Tailscale. Для отката верни исходный профиль AWG.

Разделение сетей не меняет DNS, маршруты до публичных реле или маршруты подсетей, объявленных через Tailscale. С выключенным Tailscale исключённый трафик не защищён AWG.

## Если нужны обходные маршруты до реле Tailscale

```sh
/usr/bin/python3 -I relay/sync.py auto       # посмотреть план, не меняя сеть
sudo sh relay/manage.sh install auto         # установить; обновление каждые 5 минут
sudo sh relay/manage.sh remove               # остановить и удалить эту версию
```

Нужны Tailscale.app в `/Applications`, `/usr/bin/python3` ≥ 3.8 и пользователь, вошедший в Tailscale. Если шлюзов несколько, замени `auto` на физический интерфейс, например `en0`. В обход AWG пойдёт **весь трафик к IPv4-адресам реле**. Старый демон `local.tailscale-awg-bypass` установщик не заменяет. После удаления временные маршруты могут остаться до перезагрузки.

**PF — только если он уже настроен.** Вместо обычной установки используй `sudo sh relay/manage.sh install auto --pf utunN`, где `utunN` — интерфейс Tailscale. Нужен включённый PF и отдельный пустой anchor, видимый в `sudo pfctl -sr` как `anchor "local.tailnet-kit.relays" all`. Глобальные правила скрипт не меняет. При смене `utunN` удали установку той же версией скрипта и установи заново.

## Проверка (не нужна для установки)

Скопируй `local.conf.example` в `local.conf`, укажи имя, порт и Tailscale IPv4 своего сервера.

```sh
sh kit.sh check      # HTTPS по имени
sh kit.sh diagnose   # HTTPS по имени и IP, маршрут и ping
sh kit.sh recover    # при отсутствии HTTP-ответа переподключить Tailscale
sh test.sh           # автономные тесты, без VPN и личных ключей
```
