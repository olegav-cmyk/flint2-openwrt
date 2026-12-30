# Мастер роутера Flint 2

Локальный веб-мастер для GL-MT6000 (Flint 2, OpenWrt 25.12.x): подключение по SSH,
прошивка OpenWrt, загрузка набора скриптов из каталога репозитория, установка приложений,
Telegram-помощник (бот) и диагностика. Автоматические шаги — кнопками; где нужно ручное действие (прошивка
через LuCI с заводской прошивки, мастер AdGuard Home, вход Tailscale, форматирование
USB) — на экране короткая пошаговая инструкция.

В репозитории мастер лежит в каталоге `wizard/`: `wizard/run-wizard.cmd`,
`wizard/run-wizard.ps1`, `wizard/server.py`, `wizard/web/`, `wizard/requirements.txt`.
Репозиторий для скриптов ищется автоматически: в exe используется встроенный набор; при запуске из репозитория — родительский каталог `wizard/` (там `scripts/`, `data/`, `packages/`, `tools/`), также поддерживается `..\OpenWrt` и переменная `OPENWRT_REPO`. Жёстко прописанных локальных путей нет.

## Запуск

Дважды щёлкните `run-wizard.cmd` (или `run-wizard.ps1`). Лаунчер сам ищет Python 3.11+
(в `%LOCALAPPDATA%\OpenWrtWizard\python`, PATH, реестре PythonCore, а также окружение
мастера Яндекс Станций). Если Python не найден, `run-wizard.ps1` скачивает официальный
установщик Python 3.13.17 с python.org (amd64/arm64/x86), проверяет подпись Authenticode
Python Software Foundation и ставит его для текущего пользователя в
`%LOCALAPPDATA%\OpenWrtWizard\python`. Затем создаётся окружение
`%LOCALAPPDATA%\OpenWrtWizard\venv`, ставится `paramiko` и открывается браузер на
`http://127.0.0.1:8787/`.

Требования: Windows 10/11, доступ по SSH к роутеру (Dropbear, порт 22) и каталог
репозитория со `scripts/`, `data/`, `packages/`. Python в системе не обязателен —
при отсутствии он будет скачан и установлен автоматически (нужен интернет).

## Готовая сборка exe (без Python)

В релизе v6 лежит `OpenWrtWizard.exe` (Windows x64, ~16 МБ): собран PyInstaller `--onefile --console` из `wizard/server.py`; внутрь упакованы `web/`, `scripts/`, `data/`, `packages/`, `tools/`, `station-bot/` (при старте распаковываются в `%TEMP%\_MEI…`, поэтому исходники репозитория рядом не нужны). Python и `paramiko` в системе не требуются; пароль/настройки по-прежнему хранятся в `%LOCALAPPDATA%\OpenWrtWizard\config.json`. Двойной щелчок открывает браузер `http://127.0.0.1:8787/`; окно консоли не закрывать, пока идёт операция.

Ограничения: только 64-битная Windows; exe не подписан — SmartScreen/антивирус может предупредить («Подробнее» → «Выполнить всё равно»).

Пересборка (из корня репозитория, в окружении с `pyinstaller` и `paramiko`):

```powershell
python -m PyInstaller --noconfirm --onefile --console --name OpenWrtWizard ^
  --add-data "wizard/web;web" --add-data "scripts;repo/scripts" --add-data "data;repo/data" ^
  --add-data "packages;repo/packages" --add-data "tools;repo/tools" ^
  --add-data "station-bot;repo/station-bot" wizard/server.py
```

## Шаги мастера

1. **Подключение** — IP (по умолчанию 192.168.0.1), пользователь root, пароль.
   Пароль запоминается после первого успешного входа: хранится в `%LOCALAPPDATA%\OpenWrtWizard\config.json` в зашифрованном виде (Windows DPAPI) и подставляется при следующих запусках.
2. **VPN-клиент** — выбор из списка (или «Без VPN»): AmneziaWG, WireGuard, OpenVPN,
   sing-box, Xray-core, OpenConnect, StrongSwan (IPsec/IKEv2), ZeroTier. Выбор
   сохраняется в `config.json` и используется дальше — в том числе при проверке
   обновлений прошивки. При выборе запускается проверка совместимости:
   OpenWrt 25.12+ с `apk`, версия/архитектура, свободное место на `/overlay`,
   уже установленные другие VPN, наличие пакетов в фиде (`apk search -x`) и
   разрешимость зависимостей (`apk add --simulate`); для AmneziaWG — наличие
   совместимых APK в `/tmp` или репозитории `packages/`. Кнопка «Скачать и
   установить» активна только после успешной проверки: для фидовых клиентов
   выполняется `apk update && apk add …`, для AmneziaWG — `install.sh awg`
   (пакеты при необходимости заливаются из `packages/`). Настройка подключения —
   вручную по инструкции в карточке выбранного клиента. Если выбран не AmneziaWG,
   карточка AmneziaWG в приложениях и раздел серверов Amnezia скрываются.
3. **Набор скриптов** — загрузка `scripts/`, `data/`, `packages/` и `amz-switch.sh`
   на роутер одним нажатием (аналог `tools/install.ps1`, без scp/GCM): пакеты
   кладутся в `/tmp/` и `/root/scripts/awg-apk/`, а пути (`/root/scripts`,
   `/etc/ru-direct.sh`, `/etc/ru-update.sh`, `/etc/backup.sh`, `/etc/extra-cidr.txt`,
   `/etc/ru-ipv4-cidr.txt`, `/etc/amz-servers`, `/etc/sysupgrade.conf`) — в
   `/etc/sysupgrade.conf`, чтобы пережить прошивку с сохранением настроек.
   При прошивке мастер загружает набор автоматически до и после перезагрузки.
4. **Прошивка** — `fw-update.sh check` / скачивание обновления с учётом выбранного
   на шаге 2 VPN-клиента: для AmneziaWG проверяется совместимость пакетов AWG с
   новым релизом (и скачиваются APK); для остальных клиентов — наличие их пакетов
   в официальных индексах целевого релиза (base/luci/packages/routing/telephony/video,
   target packages, kmods; кэш `/tmp/fw-index-<версия>`, разбор через `apk adbdump`),
   при отсутствии — скачивание блокируется; для «Без VPN» проверка пропускается.
   Ручная инструкция для LuCI (в том числе с заводской GL.iNet) и автоматическая
   прошивка по SSH (`sysupgrade -k`) с сверкой SHA-256 и бэкапом; только после
   галочки подтверждения. Сам процесс прошивки: загрузка набора + запись
   sysupgrade.conf → копия APK AWG для новой версии в `/root/scripts/awg-apk` →
   бэкап → `sysupgrade -k` → ожидание перезагрузки → переподключение по старому
   адресу или `192.168.1.1` с сохранённым паролем → повторная загрузка набора →
   автоматическая установка выбранного VPN-пакета (`install.sh awg` для AWG или
   `apk update && apk add …` с повторами для остальных клиентов). Если адрес или
   пароль изменились, подключитесь на шаге 1 — мастер сам дозавершит загрузку
   набора и установку VPN (флаг `post_flash_pending` в `config.json`).
5. **Сеть и Wi-Fi** — смена LAN-адреса (`setup-lan.sh`), настройка Wi-Fi обоих
   диапазонов (`setup-wifi.sh`), ручная инструкция по WAN.
6. **Приложения** — AmneziaWG (если выбран), Transmission, miniDLNA, Samba, SFTP,
   vnStat, Tailscale, AdGuard Home, веб-стек (nginx+PHP+MariaDB): список в
   столбец с флажком, названием (рядом — особенные кнопки «Настроить» и т.п.),
   статусами «установлено/включено»; общие кнопки «Установить», «Включить»,
   «Отключить», «Удалить», «Проверить (новые версии)», «Обновить» и «Все»
   работают по отмеченным строкам. Ручные шаги (монтирование USB, мастер
   AdGuard, ссылка Tailscale) — в раскрывающемся блоке строки.
7. **Telegram-помощник (бот)** — экран установки/настройки/удаления лёгкого Rust-помощника
   для Flint 2 (`aarch64`): копирует `station-bot`, `knowledge.json` и
   `/etc/init.d/station-bot` в `/opt/station-bot`, сохраняет существующий `config.json`
   (права 600), прописывает пути в `/etc/sysupgrade.conf`; настройки
   `telegram_bot_token`, `deepseek_api_key`, `allowed_chats`, `model`, `control_port`,
   `bridge_secret` (пустые поля сохраняют текущие значения); ставит Rust PC-мост и
   Startup VBS, проверяет `--check` и control `/api/status`. Удаление чистит только
   `/opt/station-bot`, `/etc/init.d/station-bot` и их строки в `sysupgrade.conf`;
   на ПК мост и Startup VBS удаляются только после отдельного подтверждения.
8. **Серверы Amnezia Premium** — профили `/etc/amz-servers/*.conf` и переключение
   через `amz-switch.sh` (показывается при выборе AmneziaWG).
9. **Диагностика** — `status.sh`, проверка AWG и DNS/AdGuard.

## Telegram-помощник (бот)

- Ассеты лежат в `station-bot/`: `station-bot` (статический Rust-бинарь aarch64/musl),
  `knowledge.json`, `init.d/station-bot`, `station-router-bridge.exe` (Rust PC-мост).
  Python на роутере не нужен; компонент ставится только на Flint 2 (проверка
  `model` содержит `mt6000`, `arch` начинается с `aarch64`).
- Установка: копирует файлы через SFTP на `/opt/station-bot/` и `/etc/init.d/station-bot`,
  переименовывает через временные файлы (работающий сервис не ломается), сохраняет
  существующий `config.json` без изменений, выставляет 600, дописывает в
  `/etc/sysupgrade.conf` только `/opt/station-bot` и `/etc/init.d/station-bot`,
  делает `enable` и `restart`, проверяет `station-bot --check`. Если конфига ещё нет,
  файлы устанавливаются, но сервис не запускается до сохранения настроек.
- Настройка: читает существующий `config.json` через SFTP и дополняет его; пустые
  секреты (`telegram_bot_token`, `deepseek_api_key`, `bridge_secret`) сохраняются,
  отсутствующий `bridge_secret` генерируется. Токены и секреты никогда не пишутся
  в интерфейс/журнал и вырезаются из вывода проверок. После записи обновляет
  `knowledge.json`, перезапускает сервис, проверяет `--check` и
  `GET /api/status` с `X-Bridge-Secret`.
- PC-мост: устанавливается в `%LOCALAPPDATA%\OpenWrtWizard\station-bot`
  (`station-router-bridge.exe`, `bridge_config.json`), Startup VBS —
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\StationRouterBridge.vbs`.
  При наличии прежнего `bridge_config.json` (в целевом каталоге или по пути из
  текущего Startup VBS) его несекретные поля и секрет сохраняются; перезапуск моста —
  `taskkill` старого процесса → замена файлов → скрытый запуск нового. Мост шлёт lease
  на `control_port` (по умолчанию 18977), чтобы бот не опрашивал Telegram при живом
  Hermes; при выключенном ПК lease истекает через 20 с и роутер отвечает сам.
- Удаление: `stop`/`disable`, удаление `/opt/station-bot`, `/etc/init.d/station-bot`
  и только их строк в `/etc/sysupgrade.conf`; остальные приложения не трогаются.
  На ПК после отдельного подтверждения удаляются Startup VBS и каталог моста.
- После `sysupgrade -k` мастер в `finish_post_flash()` включает и запускает
  `station-bot`, если сохранённые файлы и конфиг на месте.
- API: `bot_install`, `bot_check`, `bot_config` (поля конфига), `bot_remove`
  (`remove_pc: true/false`). `/api/state`: `installed.bot`, `installed.bot_config`,
  `running.bot`, `bot_pc {installed,startup,dir}`, `bot_assets`.
- Тесты без роутера и сети: `python wizard/test_bot.py` (платформа, разбор
  `allowed_chats`, сохранение секретов/неизвестных полей, валидация, генерация
  `bridge_config.json`/VBS, удаление только своих файлов, область удаления на роутере).

## Включение и отключение приложений и VPN

- В списке приложений (шаг 6) отметьте флажками нужные строки и нажмите общую
  кнопку **«Отключить»** или **«Включить»**: отключение останавливает сервис и
  снимает автозапуск (`/etc/init.d/<svc> stop/disable`), включение возвращает
  автозапуск и запускает сервис (`enable/start`). Пакеты, конфиги и данные на
  USB не удаляются. Статусы показываются плашками **«установлено/не установлено»**
  и **«включено/выключено»**. SFTP без сервиса — включение/отключение для него
  не поддерживается; AWG в списке управляется теми же кнопками (через
  `network.awg.auto` и `ifup/ifdown awg`), кнопка в карточке VPN на шаге 2 тоже
  осталась.
- В карточке выбранного VPN (шаг 2) у установленного клиента есть кнопка
  **«Отключить VPN»/«Включить VPN»**:
  - AmneziaWG: `ifdown awg` + `network.awg.auto=0` / `ifup awg` + `auto=1`;
  - WireGuard и OpenConnect: перебор UCI-интерфейсов с этим протоколом,
    установка `auto=0/1` и `ifdown`/`ifup`;
  - OpenVPN, sing-box, Xray, StrongSwan, ZeroTier: `stop/disable` или
    `enable/start` соответствующего init-скрипта.
  Пакеты и конфиги при этом сохраняются; отключённый VPN не поднимется сам после
  перезагрузки (автозапуск снят).
- API: `POST /api/action {"action":"apps_batch","params":{"op":"on|off|install|remove|check|update","apps":["vnstat","samba"]}}`
  — пакетная операция по отмеченным приложениям (`check` — `apk version` после
  `apk update`, `update` — `apk upgrade` выбранных пакетов); старые
  `app_toggle`/`remove_app` и `{"action":"vpn_toggle","params":{"client":"awg","on":false}}`
  сохранены для совместимости. `/api/state` содержит словари `installed` и `running`.
- Перед отключением спрашивается подтверждение; во время операции кнопки
  заблокированы, после неё состояние обновляется автоматически.

## Удаление приложений и VPN

- В списке приложений (шаг 6) отметьте флажками установленные приложения и
  нажмите общую кнопку **«Удалить»**: мастер останавливает и отключает сервис,
  удаляет только пакеты приложения через `apk del`, а настройки, конфиги и
  данные на USB сохраняет (их можно вернуть повторной установкой). USB-драйверы
  (`block-mount`, `kmod-usb-storage`, `kmod-fs-ext4`) при удалении Transmission
  не трогаются.
- В карточке выбранного VPN (шаг 2) у установленного клиента есть кнопка
  **«Удалить VPN-пакет»**: снимает интерфейс/сервис и удаляет пакеты клиента
  (`apk del`); UCI-конфиги, профили `/etc/amz-servers`, ключи и конфиги
  `/etc/openvpn`, `/etc/swanctl`, `/etc/sing-box`, `/usr/share/xray` остаются.
- Перед удалением спрашивается подтверждение. После удаления AmneziaWG раздел 7
  «Серверы Amnezia» автоматически скрывается (он показывается только когда выбран
  и установлен AmneziaWG).

## После прошивки (sysupgrade): что делает мастер

- `sysupgrade` штатно закрывает SSH-сессии и возвращает ненулевой код (246/255) даже при успешно начатой прошивке. Мастер считает прошивку запущенной, если в выводе есть `Commencing upgrade` / `Closing all shell sessions`; только явная ошибка до этого считается отказом. Ожидание SSH — до 20 минут (реальная загрузка 25.12.7 заняла около 15 минут).
- После возврата роутера мастер: проверяет DNS (если AdGuard Home снесён и у dnsmasq остался `port=0`, возвращает порт 53), при необходимости сам ставит `openssh-sftp-server` (иначе SFTP-подсистема Dropbear недоступна и загрузка скриптов падает с `EOF during negotiation`), заново заливает набор скриптов, применяет `/etc/ru-direct.sh apply`, ставит выбранный VPN и для AWG загружает модуль, перезапускает сеть и поднимает `awg` (проверяет handshake).
- Если автоматически подключиться не удалось (сменился адрес/пароль) — подключитесь на шаге 1: флаг `post_flash_pending` в `config.json` заставит мастера выполнить всё перечисленное.
- Перед `sysupgrade` мастер снимает список установленных приложений (`pre_flash_apps`: sftp, transmission, minidlna, samba, vnstat, tailscale, web, adguard) и сохраняет его в `config.json`. После возврата роутера `restore_apps_after_flash()` ставит наборы через `install.sh` (с 6 повторами при сбое), включает и запускает сервисы; AdGuard Home возвращает DNS на порт 53 через `dns-aguard.sh on` (если AGH не поднялся — откат `dns-survival.sh on`). Неустановленные приложения пишутся в журнал; их можно дожать строками шага 6 (флажок + «Установить») или `POST /api/action {action:"restore_apps"}` (без `apps` — из `pre_flash_apps`, либо `apps:[...]` для точечного восстановления). Конфиги и данные на USB остаются.

## Заметки

- Загрузка/установка выполняется синхронно в фоновой операции; вывод и код возврата
  видны в верхней панели. Пока операция идёт, кнопки заблокированы.
- Сервер слушает только `127.0.0.1`; наружу порт не открывается.
- Прошивка с заводской GL.iNet по SSH не выполняется (там нет OpenWrt SSH) — для этого
  шаг 4 содержит инструкцию для LuCI `http://192.168.8.1`.
- Файлы репозитория ищутся автоматически: в exe — встроенный набор; при запуске из
  `wizard/` — родительский каталог репозитория (или `..\OpenWrt`); переопределяется
  переменной окружения `OPENWRT_REPO`. Жёстко прописанных локальных путей нет.
