#!/bin/sh
# ============================================================
# tailscale-setup.sh — шаг 14 инструкции: домашняя сеть в кармане
# v1.1, 25.12.2026: исправлена логическая ошибка — NET брался из $1,
#   а $1 это режим (up/firewall/check), поэтому tailscale up получал
#   --advertise-routes="up". Теперь режим в $1, подсеть — во втором аргументе.
# v1.0, 16.12.2026. Каноническое место: /root/scripts/tailscale-setup.sh
#
# firewall — зоны и forwarding для tailscale (идемпотентно)
# up       — enable/start сервиса + tailscale up (покажет ссылку входа)
# check    — статус узла и подсети
#
# Работает за двойным NAT и CGNAT без пробросов портов. --advertise-routes
# расшаривает домашнюю сеть (192.168.0.0/24), --accept-dns=false ОБЯЗАТЕЛЕН:
# без него Tailscale перехватит DNS роутера и конфликтует с AdGuard Home.
# ============================================================

MODE="$1"
NET="${2:-192.168.0.0/24}"
die() { echo "ОШИБКА: $*"; exit 1; }
echo "$NET" | grep -qE '^([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}$' || die "некорректная подсеть: $NET"

cmd_firewall() {
    if uci -q show firewall | grep -q "name='tailscale'"; then
        echo "Зона tailscale уже есть — пропускаю."
    else
        uci add firewall zone
        uci set firewall.@zone[-1].name=tailscale
        uci set firewall.@zone[-1].input=ACCEPT
        uci set firewall.@zone[-1].output=ACCEPT
        uci set firewall.@zone[-1].forward=ACCEPT
        uci set firewall.@zone[-1].masq=1
        uci add_list firewall.@zone[-1].device=tailscale0
        uci add firewall forwarding
        uci set firewall.@forwarding[-1].src=tailscale
        uci set firewall.@forwarding[-1].dest=lan
        uci commit firewall
        /etc/init.d/firewall restart
        echo "== Зона tailscale и forwarding созданы."
    fi
}

cmd_up() {
    cmd_firewall
    /etc/init.d/tailscale enable
    /etc/init.d/tailscale start
    sleep 3
    echo "== tailscale up (скрипт подождёт входа; ссылку откройте на ПК):"
    tailscale up --advertise-routes="$NET" --accept-dns=false
    cmd_check
    echo
    echo "=== ОБЯЗАТЕЛЬНО (шаг 14.2, самый частый грабль) ==="
    echo "В консоли https://login.tailscale.com/admin/machines найдите роутер,"
    echo "«…» → Edit route settings → включите subnet routes ($NET) → Save."
    echo "Без одобрения маршруты на телефоне не появятся — это не баг роутера."
}

cmd_check() {
    if command -v tailscale >/dev/null 2>&1; then
        tailscale status 2>/dev/null | head -n 5
    else
        echo "tailscale не установлен (sh install.sh tailscale)"
    fi
    echo "-- ошибка про отсутствие TUN лечится: apk add kmod-tun и перезагрузка роутера."
    echo "-- проверка с телефона (после одобрения маршрута): откройте http://192.168.0.1:9091"
}

case "$MODE" in
    firewall) cmd_firewall ;;
    up)       cmd_up ;;
    check)    cmd_check ;;
    *) echo "Использование: $0 up [подсеть] | firewall | check"; exit 1 ;;
esac
