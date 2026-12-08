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

## Проверка (не нужна для установки)

Скопируй `local.conf.example` в `local.conf`, укажи имя, порт и Tailscale IPv4 своего сервера.

```sh
sh kit.sh check      # HTTPS по имени
sh kit.sh diagnose   # HTTPS по имени и IP, маршрут и ping
sh kit.sh recover    # при отсутствии HTTP-ответа переподключить Tailscale
sh test.sh           # автономные тесты, без VPN и личных ключей
```
