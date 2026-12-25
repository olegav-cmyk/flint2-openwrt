#!/bin/sh
# ============================================================
# amz-switch.sh — переключение серверов Amnezia Premium на роутере
# v1.1, 25.12.2026: проверка имени профиля (без ../ и слэшей).
# v1.0, 21.12.2026. Каноническое место: /root/scripts/amz-switch.sh
#
# Профили: /etc/amz-servers/<код>.conf — готовые awg-конфиги (с приватным
# ключом клиента). Загружаются с ПК утилитой tools/amz-fetch.py.
# Переключение идёт через awg-mgr.sh apply-conf (та же проверка и ifup).
#
# Запуск: amz-switch.sh            — список профилей и активный сервер
#         amz-switch.sh current    — подробное состояние туннеля
#         amz-switch.sh de         — переключиться на сервер de
# ============================================================

DIR=/etc/amz-servers
ACT="$DIR/active"
MGR=/root/scripts/awg-mgr.sh

die() { echo "ОШИБКА: $*"; exit 1; }

cmd_list() {
    echo "== Профили в $DIR:"
    found=0
    for f in "$DIR"/*.conf; do
        [ -f "$f" ] || continue
        found=1
        n=$(basename "$f" .conf)
        ep=$(sed -n 's/^[[:space:]]*[Ee]ndpoint[[:space:]]*=[[:space:]]*//p' "$f" | head -n1)
        mark=""
        [ "$(cat "$ACT" 2>/dev/null)" = "$n" ] && mark=" *"
        printf "  %-6s %s%s\n" "$n" "$ep" "$mark"
    done
    [ "$found" = 1 ] || echo "  (пусто — загрузите профили с ПК: tools/amz-fetch.py --key ... de nl se fr cz)"
    [ -f "$ACT" ] && echo "Активный профиль: $(cat "$ACT") (*)"
}

cmd_current() {
    echo "== Активный профиль: $(cat "$ACT" 2>/dev/null || echo 'не записан')"
    awg show awg 2>/dev/null | grep -E '^peer|endpoint|allowed ips|latest handshake|transfer' || echo "awg не поднят"
    echo "-- маршрут 8.8.8.8:"
    ip route get 8.8.8.8 2>/dev/null | head -n1
}

case "$1" in
    ""|list)
        cmd_list ;;
    current|status)
        cmd_current ;;
    *)
        n="$1"
        case "$n" in ""|*[!a-z0-9_-]*) echo "Некорректное имя профиля: $n"; exit 1 ;; esac
        f="$DIR/$n.conf"
        [ -f "$f" ] || { echo "Нет профиля '$n'."; cmd_list; exit 1; }
        [ -f "$MGR" ] || die "не найден $MGR"
        echo "== Переключение на '$n' ..."
        sh "$MGR" apply-conf "$f" || die "apply-conf не прошёл"
        echo "$n" > "$ACT"
        echo "== Активен: $n"
        cmd_current ;;
esac
