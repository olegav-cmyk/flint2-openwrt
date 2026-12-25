#!/bin/sh
# ============================================================
# ntp-direct.sh — NTP напрямую через WAN (Flint 2, OpenWrt 25.12.6)
# v1.1, 25.12.2026: NTP-серверы заменены на российские ВНИИФТРИ
#   (ntp1.vniiftri.ru=89.109.251.21, ntp2.vniiftri.ru=89.109.251.22, stratum 1).
# v1.0, 25.12.2026. Каноническое место: /root/scripts/ntp-direct.sh
#
# Зачем: у Flint 2 нет RTC, после перезагрузки часы могут уйти назад.
# AmneziaWG/WireGuard кладёт в handshake метку TAI64N (wall clock), и
# сервер отбрасывает старые метки как replay. Если default-маршрут уже в
# awg, NTP-серверы (зарубежные IP) тоже уходят в мёртвый туннель — время
# не синхронизируется. Скрипт задаёт NTP IP-литералами и ставит для них
# статические /32 через WAN, чтобы часы синхронизировались всегда.
#
# Запуск: sh ntp-direct.sh [apply|check|remove]
# ============================================================

NTP_IPS="89.109.251.21 89.109.251.22"
WAN_IF="${WAN_IF:-wan}"
SYS_NTP_DEFAULT="0.openwrt.pool.ntp.org 1.openwrt.pool.ntp.org 2.openwrt.pool.ntp.org 3.openwrt.pool.ntp.org"

die() { echo "ОШИБКА: $*"; exit 1; }

get_wan() {
    DEV=""
    GW=""
    LINE=$(ip -4 route show default 2>/dev/null | grep -Ev ' dev (awg|wg|tun|tailscale)' | head -n1)
    if [ -n "$LINE" ]; then
        GW=$(echo "$LINE" | sed -n 's/.* via \([0-9.]*\).*/\1/p')
        DEV=$(echo "$LINE" | sed -n 's/.* dev \([^ ]*\).*/\1/p')
    fi
    [ -n "$GW" ] || GW=$(uci -q get "network.$WAN_IF.gateway" 2>/dev/null)
    [ -n "$DEV" ] || DEV=$(uci -q get "network.$WAN_IF.device" 2>/dev/null)
    [ -n "$DEV" ] || DEV="eth1"
}

route_sec_for() {
    ip="$1"
    uci -q show network 2>/dev/null | sed -n 's/^\(network\.[^=]*\)=route$/\1/p' | while read -r s; do
        [ "$(uci -q get "$s.target")" = "$ip" ] && { echo "$s"; break; }
    done
}

cmd_apply() {
    get_wan
    [ -n "$GW" ] || die "не удалось определить WAN-шлюз (проверьте WAN и повторите)"
    echo "WAN: $DEV, шлюз: $GW"

    uci -q delete system.ntp.server
    for ip in $NTP_IPS; do
        uci add_list system.ntp.server="$ip" >/dev/null
    done
    uci -q set system.ntp.enabled='1'
    uci commit system

    i=1
    for ip in $NTP_IPS; do
        sec=$(route_sec_for "$ip")
        if [ -z "$sec" ]; then
            sec="ntp_direct$i"
            uci -q set "network.$sec=route"
        fi
        uci -q set "network.$sec.interface=$WAN_IF"
        uci -q set "network.$sec.target=$ip"
        uci -q set "network.$sec.netmask=255.255.255.255"
        uci -q set "network.$sec.gateway=$GW"
        i=$((i + 1))
    done
    uci commit network

    for ip in $NTP_IPS; do
        ip route replace "$ip/32" via "$GW" dev "$DEV" || die "не удалось добавить маршрут $ip"
    done
    [ -x /etc/init.d/sysntpd ] && /etc/init.d/sysntpd restart >/dev/null 2>&1
    echo "Готово: NTP идёт напрямую через $DEV ($GW), туннель для NTP не используется."
    echo "Проверка: sh $0 check"
}

cmd_check() {
    get_wan
    echo "--- время ---"
    date
    echo "--- NTP-серверы (UCI) ---"
    uci -q show system.ntp 2>/dev/null | grep '\.server=' || echo "(не заданы)"
    echo "--- UCI route для NTP ---"
    for ip in $NTP_IPS; do
        sec=$(route_sec_for "$ip")
        if [ -n "$sec" ]; then
            echo "$ip: $sec (interface=$(uci -q get "$sec.interface"), gateway=$(uci -q get "$sec.gateway"))"
        else
            echo "$ip: секции route нет"
        fi
    done
    echo "--- фактические маршруты ---"
    BAD=0
    for ip in $NTP_IPS; do
        r=$(ip route get "$ip" 2>/dev/null | head -n1)
        echo "$ip -> ${r:-нет маршрута}"
        case "$r" in
            *"dev awg"*|*"dev wg"*|*"dev tun"*|"") BAD=1 ;;
            *" via "*) ;;
            *) BAD=1 ;;
        esac
    done
    if [ "$BAD" = 0 ]; then
        echo "OK: NTP-серверы маршрутизируются напрямую через WAN, не через туннель."
        return 0
    fi
    echo "ВНИМАНИЕ: NTP может уходить в туннель — выполните: sh $0 apply"
    return 1
}

cmd_remove() {
    get_wan
    uci -q delete system.ntp.server
    for s in $SYS_NTP_DEFAULT; do
        uci add_list system.ntp.server="$s" >/dev/null
    done
    uci commit system
    for ip in $NTP_IPS; do
        sec=$(route_sec_for "$ip")
        [ -n "$sec" ] && uci -q delete "$sec"
        ip route del "$ip/32" 2>/dev/null
    done
    uci commit network
    [ -x /etc/init.d/sysntpd ] && /etc/init.d/sysntpd restart >/dev/null 2>&1
    echo "Удалено: NTP-серверы возвращены на pool.ntp.org, маршруты /32 удалены (применится при следующем boot)."
}

case "${1:-apply}" in
    apply) cmd_apply ;;
    check) cmd_check ;;
    remove) cmd_remove ;;
    *) echo "Использование: $0 apply | check | remove"; exit 1 ;;
esac
