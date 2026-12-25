# Flint 2 (GL-MT6000) — OpenWrt 25.12.6: настройка «под ключ»

Полная инструкция по переводу роутера GL.iNet Flint 2 на OpenWrt 25.12.6: прошивка, AmneziaWG-туннель, маршрутизация RU-трафика и торрентов мимо VPN, AdGuard Home, живучий DNS, Transmission, DLNA, Samba, SFTP, vnstat, Tailscale и веб-стек (nginx + PHP-FPM + MariaDB) на самом роутере.

Репозиторий: https://github.com/olegav-cmyk/flint2-openwrt

## Что в наборе

- **docs/flint2-openwrt-setup.md** — пошаговая инструкция (v8.8). Все шаги, где это возможно, выполняются готовыми скриптами из `scripts/`; вручную остаются только GUI-этапы: прошивка, мастера LuCI/AdGuard Home, админка Tailscale, проброс портов на терминале провайдера.
- **scripts/** — 18 скриптов автоматизации (busybox ash, без массивов и `[[ ]]`):
  - `awg-mgr.sh` (v1.2) — управление туннелем AmneziaWG: check / single / apply-conf / on / off / restart / fail-open; парсер .conf с заменой endpoint, PrivateKey не печатается; `single` оставляет пир с живым хендшейком, `apply-conf` сам создаёт network.awg и секцию пира на чистом роутере, пишет опции обфускации с фактическим префиксом `awg_` (пакет 25.12.6; детект по `proto_config_add_int "awg_jc"`) и поддерживает поля AmneziaWG 2.x;
  - `ru-direct.sh` (v10.1) — правила RU-direct: nft-набор RU-подсетей, fail-open, отдельная таблица `torrentdirect` — трафик Transmission идёт напрямую, мимо туннеля, а локальные сети LAN/Tailscale остаются в таблице 260 (иначе веб-морда :9091 не открывалась);
  - `dns-aguard.sh` — перенос DNS на AdGuard Home (порт 53, DHCP-опция 6, прямой маршрут для DoH-апстрима), одинаковые on/off/check;
  - `dns-survival.sh` — живучий DNS на dnsmasq без зависимости от туннеля;
  - `setup-lan.sh`, `setup-wifi.sh` — LAN и Wi-Fi (SSID/каналы/пароли аргументами или интерактивно);
  - `install.sh` (v1.2) — меню установки пакетов: AWG-модули, торренты, DLNA, Samba, SFTP, vnstat, Tailscale, AdGuard Home, веб-стек, `ntp` (прямой NTP через WAN);
  - `status.sh` — сводная проверка состояния системы, туннеля, DNS (включая детектор DNS-подмен провайдера), маршрутов (включая таблицу 260), сервисов и портов;
  - `transmission-setup.sh` — носитель, конфиг и файрвол для Transmission;
  - `minidlna-setup.sh`, `samba-setup.sh`, `vnstat-setup.sh`, `tailscale-setup.sh` — настройка соответствующих сервисов;
  - `webstack-setup.sh` — PHP-FPM / nginx / MariaDB: сокеты, конфиги, «безопасная установка» и база под сайт;
  - `ru-update.sh`, `backup.sh`, `cron-setup.sh` — обновление RU-списка, бэкап конфига, планировщик;
  - `ntp-direct.sh` — прямой NTP через WAN: фиксированные IP-серверы 89.109.251.21/89.109.251.2123 + статические /32-маршруты через WAN; не даёт туннелю заблокировать синхронизацию часов после перезагрузки (иначе отставшие часы → TAI64N старше последнего handshake → сервер отбрасывает его как replay).
  - `fw-update.sh` (v1.5) — обновление прошивки OpenWrt: проверка последнего стабильного релиза, контроль совместимости выбранного VPN-клиента (AmneziaWG по релизу GitHub; остальные — наличие пакетов в индексах целевого релиза), скачивание sysupgrade.bin (со сверкой SHA-256) и APK AWG новой версии в /tmp; прошивку не выполняет — sysupgrade -k вручную.
- **tools/install.ps1** (v1.2; UTF-8 с BOM) — загрузка всего набора на роутер одной командой с ПК (PowerShell): создаёт `/root/scripts`, `/etc/amz-servers`, `/root/scripts/awg-apk`, раскладывает файлы по местам (`/etc/` и `/root/scripts/`), ставит права, прописывает пути в `/etc/sysupgrade.conf` (скрипты и профили переживают прошивку), проверяет код возврата каждого scp/ssh, умеет сразу запустить скрипт (`-Run`).
- **packages/** — APK AmneziaWG для OpenWrt 25.12.6 (mediatek/filogic, aarch64) — ставятся с роутера из /tmp без сети.
- **data/** — `ru-ipv4-cidr.txt` (RU-подсети ScaniteX) и `extra-cidr.txt` (добавленные исключения).
- **firmware/** — sysupgrade-образ OpenWrt 25.12.6 + sha256sums.
- **tools/router_diagnostics.bat** — диагностика с ПК.
- **tools/amz-fetch.py** + **tools/amz-switch.sh** — переключение серверов Amnezia Premium на роутере: `amz-fetch.py` (ПК, нужен установленный AmneziaVPN) по ключу подписки `vpn://…` получает awg-профили стран через официальный шлюз и кладёт их в `/etc/amz-servers/`; `amz-switch.sh` на роутере переключает профили (`sh /root/scripts/amz-switch.sh de`), без аргументов — список. Каждый профиль занимает один слот устройства в подписке (лимит 7); освободить: `amz-fetch.py --key … --revoke <код>`.

## Как пользоваться

1. Прошить роутер (шаг 1 инструкции).
2. На ПК: `tools/install.ps1 -Ip 192.168.1.1` (адрес роутера до смены LAN) — загрузит скрипты и данные.
3. Дальше по инструкции: `sh /root/scripts/install.sh` для пакетов, `awg-mgr.sh apply-conf` для туннеля, `ru-direct.sh apply` для правил; мастера LuCI/AdGuard Home — по редким ручным шагам.
4. Сводное состояние одним вызовом: `sh /root/scripts/status.sh`.

Пароли скрипты спрашивают интерактивно; секреты в вывод не печатаются.

## Переключение серверов Amnezia Premium

```powershell
# с ПК (нужен установленный AmneziaVPN и ключ подписки vpn://...)
python tools\amz-fetch.py --key "vpn://..." --list          # страны и занятые устройства
python tools\amz-fetch.py --key "vpn://..." --ip 192.168.0.1 de nl se fr cz
python tools\amz-fetch.py --key "vpn://..." --revoke se     # освободить слот устройства
```
```sh
# на роутере
sh /root/scripts/amz-switch.sh        # список профилей и активный
sh /root/scripts/amz-switch.sh de     # переключиться на Германию (перезаймёт ~25 с)
sh /root/scripts/amz-switch.sh current
```
Профили лежат в `/etc/amz-servers/<код>.conf` (права 600); переключение идёт через `awg-mgr.sh apply-conf`.

## Изменения набора v5 (инструкция v8.2)

- Исправление: веб-морда Transmission `:9091` не открывалась из LAN — ответы демона (метка 0x2000 → таблица 260) уходили в WAN. `ru-direct.sh` v10 добавляет в таблицу 260 локальные маршруты `192.168.0.0/24 dev br-lan` и `100.64.0.0/10 dev tailscale0` (в apply и boot).
- Исправление: `tools/install.ps1` — создаётся `/root/scripts` (раньше scp в несуществующий каталог падал), исправлен запуск команд по ssh (было `ssh -O`), проверяются коды возврата scp/ssh.
- Исправление: `ru-update.sh` работает через встроенный `wget` (curl в базовой системе нет — cron-задание молча падало), с проверкой успеха скачивания.
- Исправление: `dns-aguard.sh on` сразу выставляет DHCP-опцию 6 (как и обещала инструкция) — клиенты не остаются без DNS до завершения мастера AdGuard Home.
- Исправление: `awg-mgr.sh` — `single` оставляет пир с живым хендшейком (а не первый: при двух импортах рабочих конфигов живым может быть второй); `apply-conf` пишет опции обфускации с фактическим префиксом `awg_` (luci-proto-amneziawg 25.12.6) и поддерживает поля AmneziaWG 2.x (S3/S4, I1–I5, HeaderProtectionKey, ContentPaddingAddition, RekeyAfterTime, RekeyTimeout, RejectAfterTime, KeepaliveTimeout, MaxHandshakeAttempts, RandomTrailers, DisableCookies), несколько Address через запятую — UCI-списком.
- Улучшения: `minidlna-setup.sh` идемпотентен и включает inotify; `transmission-setup.sh` обновляет rpc-whitelist под сеть 192.168.0.*; `install.sh` делает `apk update` один раз за вызов; `status.sh` показывает таблицу маршрутов 260 и корректно обрабатывает init-скрипты без команды status (php8-fpm).
- Аудит всех скриптов 25.12.2026: `tailscale-setup.sh` v1.1 — в `--advertise-routes` попадал режим `up`; `install.sh` v1.1 — ошибки `apk add` больше не скрываются, APK AWG выбираются под текущий релиз/архитектуру/цель из `/tmp` или `/root/scripts/awg-apk`; `backup.sh`/`transmission-setup.sh`/`minidlna-setup.sh`/`samba-setup.sh`/`webstack-setup.sh` — проверка реального монтирования `/mnt/sda1` (раньше каталог существовал на overlay и данные/бэкапы писались во флеш), `webstack-setup.sh` проверяет пароль БД; `ru-direct.sh` v10.1 — `remove` чистит таблицы через `flush`, CIDR дедуплицируются и валидируются, таблица 260 получает default и без шлюза; `awg-mgr.sh` v1.2 — `apply-conf` создаёт интерфейс/пир на чистом роутере, IPv6-проверка по `ip -6 addr`; `fw-update.sh` v1.5 — частичный кэш индексов не залипает, таймауты сети; `dns-aguard.sh` v1.2 — `off` отключает автозапуск AGH; `setup-lan.sh` v1.1 — проверка IPv4; `ru-update.sh` v1.2 — код возврата при неудачном откате; `status.sh` v1.1; `amz-switch.sh` v1.1 — проверка имени профиля. Сохранение при прошивке: мастер и `install.ps1` пишут пути в `/etc/sysupgrade.conf` (без этого «Keep settings» не сохранял `/root/scripts`, `/etc/ru-direct.sh`, `/etc/extra-cidr.txt` и профили Amnezia).
- Список приложений в мастере (26.12.2026): шаг 6 — строки с флажками, статусами «установлено/включено» и особенными кнопками рядом с названием; общие кнопки «Установить», «Включить», «Отключить», «Удалить», «Проверить (новые версии)», «Обновить» применяются к отмеченным приложениям (`apps_batch`).
- Автовосстановление приложений после прошивки (26.12.2026): мастер перед sysupgrade запоминает установленные приложения (`pre_flash_apps` в `config.json`), после возврата роутера ставит их наборы `install.sh`, включает/запускает сервисы, AdGuard Home возвращает на порт 53 (с откатом DNS на dnsmasq при сбое). Ручной повтор — `POST /api/action {action:"restore_apps"}`.
- После прошивки 25.12.2026: `dns-survival.sh` v1.1 — `on` выставляет dnsmasq `port=53` (после удаления AdGuard Home оставался `port=0`, DNS на роутере/LAN не работал — из-за этого падал `apk update` при восстановлении); мастер после sysupgrade сам чинит DNS, доустанавливает `openssh-sftp-server` (без него SFTP-загрузка падала с EOF), применяет RU-direct, ставит AWG и поднимает туннель без ручного reboot; таймаут ожидания SSH увеличен до 20 мин (реальная загрузка заняла ~15 мин).
- NTP после перезагрузки (25.12.2026): `scripts/ntp-direct.sh` (v1.1, серверы ВНИИФТРИ 89.109.251.21/22) — NTP-серверы заданы IP-литералами и статическими `/32` через WAN; применено на роутере (`system.ntp.server=89.109.251.21 89.109.251.2123`, `network.ntp_direct1/2`); `install.sh` v1.2 — новый набор `ntp` (входит в `all`). Причина: Flint 2 без RTC, после ребута часы отстали на 5 ч 14 мин, WireGuard/AmneziaWG handshake с TAI64N в прошлом сервер отбросил как replay (TX 908 KiB / RX 0), default ушёл в мёртвый `awg`, и NTP тоже не мог пройти; лечится только прямым маршрутом NTP через WAN. Мастер получил кнопки включения/отключения приложений и VPN.
- `fw-update.sh` v1.4: для не-AWG VPN-клиентов проверяется наличие их пакетов в официальных индексах целевого релиза OpenWrt (`base/luci/packages/routing/telephony/video`, target packages, kmods; разбор `apk adbdump`, кэш `/tmp/fw-index-<версия>`); при отсутствии пакетов скачивание прошивки блокируется (как для AWG), для `none` проверка пропускается.
- `fw-update.sh` v1.3: проверка совместимости учитывает выбранный VPN-клиент (`--vpn …`/`VPN_CLIENT=…`): AmneziaWG проверяется только при выборе awg (или auto с установленным awg), для WireGuard/OpenVPN/sing-box/Xray/OpenConnect/StrongSwan/ZeroTier и «Без VPN» GitHub-релиз AWG не запрашивается; мастер передаёт выбранный на шаге 2 клиент.
- Исправление `fw-update.sh` v1.2: анонимный GitHub API отдаёт 403 при исчерпании лимита 60 запросов/час (общий IP туннеля) — скрипт использует сохранённый `/tmp/awg-latest.json`, уже скачанные APK не перекачивает, при ошибке API asset откатывается на прямой URL и печатает ссылку для ручного скачивания.
- Исправление `fw-update.sh` v1.1: sha256sums OpenWrt 25.12.7+ содержит имя файла с ведущей `*` (`<hash> *<файл>`) — прежний grep не находил файл и обламывал скачивание; разбор исправлен. APK AmneziaWG теперь качаются через GitHub API asset (`Accept: application/octet-stream`), потому что прямой `github.com/.../releases/download` с роутера может уходить в таймаут (api.github.com при этом работает).
- `data/extra-cidr.txt` синхронизирован с роутером: 106 префиксов — Беларусь (104), `/32` API-шлюза модели `api.modeler.market` (111.88.227.182) и `/32` `api.deepseek.com` (3.173.21.63, CloudFront edge) — запросы Hermes Agent идут напрямую без VPN. Адреса YouTube (upload/studio/yt3/jnn-pa) из исключений убраны 21.12.2026: приложение YouTube на Android не проигрывало видео из-за смешанной маршрутизации — теперь весь YouTube идёт через туннель.
- Инструкция v8.2: обновлены контрольные суммы, шаг 7.4 и диагностика по `:9091`, таблица UCI-полей AWG (`awg_*`, поля AWG 2.x), примечание про wget/curl. Тексты анонсов для 4PDA (исходные посты и новый уточняющий) — в `docs/4pda/`.

## Изменения набора v4 (инструкция v8.1)

- Инструкция переведена на скриптовый путь: прежние блоки `uci`/heredoc заменены вызовами скриптов; в тексте остались пояснения и проверенная механика, а не копипаста.
- `ru-direct.sh` v10: трафик Transmission вынесен в отдельную nft-таблицу `torrentdirect` (mark 0x2000, таблица 260, приоритет 50) — качание идёт напрямую мимо туннеля; прежние «skuid»-правила из основной таблицы убраны; в таблицу 260 добавлены локальные маршруты (`192.168.0.0/24 dev br-lan`, `100.64.0.0/10 dev tailscale0`) — без них ответы демона LAN-клиентам уходили в WAN и веб-морда :9091 не открывалась.
- DNS: апстрим AdGuard Home переведён на DoH `9.9.9.9` с закреплённым прямым маршрутом через WAN (DoH не зависит от состояния туннеля); в `status.sh` — детектор DNS-заглушек провайдера.
- Добавлен `tools/install.ps1` — вся загрузка одним действием.
- Добавлен `scripts/fw-update.sh` (в инструкции — шаг 2.6): проверка и скачивание обновлений прошивки с контролем совместимости пакетов AmneziaWG; прошивку не выполняет.

## О методе

Инструкция — выжимка реальной настройки: грабли и проверки — то, на что наступили на живом роутере. Тексты готовились с ИИ-агентом Алиса AI (режим «Действуй!»), а работа руками — моя. Вопросы — на 4PDA (Олег Верещагин) или в Issues.

## Лицензия

См. LICENSE.
