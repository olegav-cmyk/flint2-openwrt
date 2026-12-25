# ============================================================
# install.ps1 — загрузка репозитория на роутер одним действием (Windows)
# v1.2, 25.12.2026: amz-switch.sh, копии apk в /root/scripts/awg-apk,
#   запись путей в /etc/sysupgrade.conf (скрипты и профили переживают
#   прошивку с сохранением настроек).
# v1.1, 20.12.2026: создаётся /root/scripts (scp в несуществующий каталог
#   падал), исправлен запуск команд по ssh (было «ssh -O» — неверный ключ,
#   ssh такого флага не принимает), проверка кода возврата scp/ssh.
# v1.0, 16.12.2026
#
# Запуск из корня репозитория (папка, где лежат scripts/, data/, packages/):
#   powershell -ExecutionPolicy Bypass -File tools\install.ps1
# Другой IP (пока не сменили LAN):
#   powershell -ExecutionPolicy Bypass -File tools\install.ps1 -Ip 192.168.1.1
# Загрузить и сразу запустить меню пакетов:
#   powershell -ExecutionPolicy Bypass -File tools\install.ps1 -Run install
#
# Кладёт на роутер:
#   data/*.txt                        -> /etc/  (ru-ipv4-cidr.txt, extra-cidr.txt)
#   scripts/ru-direct.sh              -> /etc/ru-direct.sh
#   scripts/ru-update.sh              -> /etc/ru-update.sh
#   scripts/backup.sh                 -> /etc/backup.sh
#   scripts/*.sh (остальные)          -> /root/scripts/
#   packages/*.apk                    -> /tmp/  (для install.sh awg)
# ============================================================
param(
    [string]$Ip = "192.168.0.1",
    [string]$User = "root",
    [string]$Run = ""
)
$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path "$repo\scripts")) { throw "Не найден каталог scripts — запускайте из корня репозитория" }
$dest = "${User}@${Ip}"
$Persist = @("/root/scripts", "/etc/ru-direct.sh", "/etc/ru-update.sh", "/etc/backup.sh", "/etc/extra-cidr.txt", "/etc/ru-ipv4-cidr.txt", "/etc/amz-servers", "/etc/sysupgrade.conf")

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe завершился с кодом $LASTEXITCODE — см. вывод выше" }
}

Write-Host "== Роутер: $dest"
Write-Host "== Проверка связи по SSH (при первом подключении ответьте yes на отпечаток)..."
Invoke-Checked ssh @("-o", "ConnectTimeout=8", $dest, "true")

Write-Host "== Подготовка каталогов (/root/scripts, /etc, /tmp)"
Invoke-Checked ssh @($dest, "mkdir -p /root/scripts /etc /tmp /etc/amz-servers /root/scripts/awg-apk")

if (Test-Path "$repo\data") {
    Write-Host "== data/ -> /etc/"
    foreach ($f in Get-ChildItem "$repo\data" -File) {
        Invoke-Checked scp @("-O", "$($f.FullName)", "${dest}:/etc/$($f.Name)")
    }
}

Write-Host "== Скрипты -> /etc/ и /root/scripts/"
foreach ($f in Get-ChildItem "$repo\scripts" -File -Filter *.sh) {
    if ($f.Name -in @("ru-direct.sh", "ru-update.sh", "backup.sh")) {
        Invoke-Checked scp @("-O", "$($f.FullName)", "${dest}:/etc/$($f.Name)")
    } else {
        Invoke-Checked scp @("-O", "$($f.FullName)", "${dest}:/root/scripts/$($f.Name)")
    }
}

if (Test-Path "$repo\packages") {
    Write-Host "== Пакеты apk -> /tmp/ и /root/scripts/awg-apk/"
    foreach ($f in Get-ChildItem "$repo\packages" -File -Filter *.apk) {
        Invoke-Checked scp @("-O", "$($f.FullName)", "${dest}:/tmp/$($f.Name)")
        Invoke-Checked scp @("-O", "$($f.FullName)", "${dest}:/root/scripts/awg-apk/$($f.Name)")
    }
}
if (Test-Path "$repo\tools\amz-switch.sh") {
    Write-Host "== tools/amz-switch.sh -> /root/scripts/"
    Invoke-Checked scp @("-O", "$repo\tools\amz-switch.sh", "${dest}:/root/scripts/amz-switch.sh")
}

Write-Host "== Права на исполнение и сохранение при прошивке (sysupgrade.conf)"
$persistCmd = "touch /etc/sysupgrade.conf; for p in " + ($Persist -join " ") + "; do grep -qxF `"`$p`" /etc/sysupgrade.conf || echo `"`$p`" >> /etc/sysupgrade.conf; done; chmod 755 /etc/ru-direct.sh /etc/ru-update.sh /etc/backup.sh /root/scripts/*.sh 2>/dev/null; cat /etc/sysupgrade.conf"
Invoke-Checked ssh @($dest, $persistCmd)

if ($Run -ne "") {
    Write-Host "== Запуск: sh /root/scripts/$Run.sh"
    Invoke-Checked ssh @($dest, "sh /root/scripts/$Run.sh")
}

Write-Host "== Готово. Дальше по инструкции: SSH root@$Ip"
