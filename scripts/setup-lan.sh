#!/bin/sh
# ============================================================
# setup-lan.sh — шаг 3 инструкции: подсеть LAN под ZTE-терминал МТС
# v1.1, 25.12.2026: проверка корректности IPv4 (раньше опечатка в адресе
#   молча ломала LAN).
# v1.0, 16.12.2026. Каноническое место: /root/scripts/setup-lan.sh
#
# Использование: sh setup-lan.sh [192.168.0.1]
# Сеть по умолчанию OpenWrt — 192.168.1.x, а ZTE-терминал МТС занимает 192.168.1.1,
# поэтому LAN роутера переводится на 192.168.0.1/24.
# Заодно задаётся WAN metric=10 — резервный default для fail-open
# (при падении туннеля awg интернет не пропадает; полная настройка — awg-mgr.sh fail-open).
#
# ВНИМАНИЕ: после применения SSH-сессия оборвётся — роутер станет доступен
# на новом адресе (ssh root@<новый IP>, веб http://<новый IP>).
# ============================================================

die() { echo "ОШИБКА: $*"; exit 1; }

NEWIP="${1:-192.168.0.1}"
echo "$NEWIP" | grep -qE '^([0-9]{1,3}\.){3}[0-9]{1,3}$' || die "некорректный IPv4: $NEWIP"
for o in $(echo "$NEWIP" | tr '.' ' '); do
    [ "$o" -le 255 ] || die "некорректный IPv4: $NEWIP (октет $o > 255)"
done
LAST=$(echo "$NEWIP" | sed 's/.*\.//')
[ "$LAST" != "0" ] && [ "$LAST" != "255" ] || die "адрес $NEWIP заканчивается на .0/.255 — это адрес сети/широковещательный"
uci -q get network.lan >/dev/null || die "секция network.lan не найдена"

uci set network.lan.ipaddr="$NEWIP" || die "uci set lan.ipaddr не прошёл"
uci set network.lan.netmask=255.255.255.0
uci set network.wan.metric=10
uci commit network || die "uci commit network не прошёл"

echo "== LAN -> $NEWIP/24, WAN metric=10 (резерв fail-open)."
echo "   Сеть перезапускается в фоне; SSH сейчас оборвётся."
echo "   Далее: ssh root@$NEWIP ; веб-интерфейс http://$NEWIP"
echo "   Перезагрузка сети занимает 30–60 секунд — ждите перед повторным подключением."

( sleep 2; /etc/init.d/network restart ) >/dev/null 2>&1 &
exit 0
