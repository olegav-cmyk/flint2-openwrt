#!/bin/sh
# ============================================================
# install.sh — установка наборов пакетов OpenWrt (Flint 2, 25.12.6)
# v1.2, 25.12.2026: набор ntp — прямой NTP через WAN (ntp-direct.sh apply),
#   чтобы после перезагрузки с отставшими часами туннель не блокировал NTP.
# v1.1, 25.12.2026: do_set возвращает ошибку apk add (раньше её съедал
#   последующий echo и мастер считал установку успешной); для AWG выбираются
#   APK строго под текущий релиз/архитектуру/цель (в /tmp могли лежать два
#   релиза сразу), при отсутствии в /tmp — берутся из /root/scripts/awg-apk.
# v1.0, 16.12.2026. Каноническое место: /root/scripts/install.sh
#
# Требует рабочий WAN (кроме набора awg — пакеты ставятся из локальных /tmp/*.apk,
# но зависимости всё равно качаются из фида, так что WAN нужен всегда).
#
# Запуск: sh install.sh          — меню
#         sh install.sh <набор>  — без меню:
#         awg | torrents | dlna | samba | sftp | vnstat | tailscale | adguard | web | ntp | all
# ============================================================

die() { echo "ОШИБКА: $*"; exit 1; }

# apk update — один раз за вызов (набор all не дёргает индекс 8 раз подряд)
refresh() {
    [ -n "$REFRESHED" ] && return 0
    apk update >/dev/null 2>&1 || echo "ВНИМАНИЕ: apk update не прошёл — проверьте WAN (ping 8.8.8.8)"
    REFRESHED=1
}

do_set() {
    case "$1" in
      awg)
        . /etc/openwrt_release 2>/dev/null
        A_REL="${DISTRIB_RELEASE:-}"
        A_ARCH="${DISTRIB_ARCH:-}"
        A_TGT=$(echo "${DISTRIB_TARGET:-}" | sed 's|/|_|g')
        AWG_SETS="kmod-amneziawg amneziawg-tools luci-proto-amneziawg luci-i18n-amneziawg-ru"
        # ищем подходящие файлы: сначала /tmp, затем сохранённые до прошивки
        for p in $AWG_SETS; do
            found=""
            for c in /tmp/${p}_*.apk /root/scripts/awg-apk/${p}_*.apk; do
                [ -f "$c" ] || continue
                case "$c" in *"_${A_ARCH}_${A_TGT}"*) ;; *) continue ;; esac
                if [ -n "$A_REL" ]; then
                    case "$c" in *"_v${A_REL}_"*) ;; *) continue ;; esac
                fi
                found="$c"; break
            done
            [ -n "$found" ] || die "нет подходящего $p APK под ${A_REL} ${A_ARCH} ${A_TGT} (ни в /tmp, ни в /root/scripts/awg-apk)"
            case "$found" in /tmp/*) ;; *) cp "$found" /tmp/ || die "не скопировать $found в /tmp" ;; esac
        done
        AWG_ADD=""
        for p in $AWG_SETS; do
            for c in /tmp/${p}_*.apk; do
                case "$c" in *"_${A_ARCH}_${A_TGT}"*) ;; *) continue ;; esac
                if [ -n "$A_REL" ]; then
                    case "$c" in *"_v${A_REL}_"*) ;; *) continue ;; esac
                fi
                AWG_ADD="$AWG_ADD $c"; break
            done
        done
        apk add --allow-untrusted $AWG_ADD || return 1
        echo "Готово. Перезагрузите роутер: reboot (модуль ядра подхватится при старте)" ;;
      torrents)
        refresh
        apk add block-mount kmod-usb-storage kmod-usb-storage-uas kmod-fs-ext4 e2fsprogs \
                transmission-daemon transmission-web transmission-remote luci-app-transmission || return 1
        echo "Если демон не стартует с 'jail: failed to load libpreload-seccomp.so' —"
        echo "доустановите: apk add procd-ujail procd-seccomp" ;;
      dlna)
        refresh
        apk add minidlna luci-app-minidlna || return 1 ;;
      samba)
        refresh
        apk add samba4-server luci-app-samba4 luci-i18n-samba4-ru || return 1 ;;
      sftp)
        refresh
        apk add openssh-sftp-server || return 1
        echo "SFTP готов: Dropbear сам подхватит /usr/libexec/sftp-server" ;;
      vnstat)
        refresh
        apk add vnstat2 luci-app-vnstat2 luci-i18n-vnstat2-ru || return 1 ;;
      tailscale)
        refresh
        apk add tailscale || return 1
        echo "Далее: sh /root/scripts/tailscale-setup.sh (зоны файрвола + tailscale up)" ;;
      adguard)
        refresh
        apk add adguardhome || return 1
        echo "Далее: sh /root/scripts/dns-aguard.sh on (освободить порт 53),"
        echo "затем мастер http://192.168.0.1:3000, затем dns-aguard.sh dhcp-option и direct-route" ;;
      web)
        refresh
        echo "== Память до установки (free -m):"
        free -m | head -n 3
        apk add nginx-full php8 php8-cli php8-fpm php8-mod-mysqli php8-mod-pdo php8-mod-pdo-mysql \
                php8-mod-curl php8-mod-mbstring php8-mod-gd php8-mod-ctype php8-mod-filter \
                php8-mod-dom php8-mod-simplexml php8-mod-session php8-mod-iconv php8-mod-opcache \
                mariadb-server mariadb-server-extra mariadb-client || return 1
        echo "Далее: sh /root/scripts/webstack-setup.sh (конфиги nginx/php/mariadb)"
        echo "Если apk отказался (unable to select packages) — проверьте имена: apk search -v <имя>" ;;
      ntp)
        [ -f /root/scripts/ntp-direct.sh ] || return 1
        sh /root/scripts/ntp-direct.sh apply || return 1 ;;
      all)
        RC=0
        for s in torrents dlna samba sftp vnstat tailscale adguard web ntp; do
            echo; echo "=== Набор: $s ==="
            do_set "$s" || { echo "(набор $s не установился — смотрите вывод выше)"; RC=1; }
        done
        return $RC ;;
      *) return 1 ;;
    esac
}

if [ -n "$1" ]; then
    case "$1" in
        awg|torrents|dlna|samba|sftp|vnstat|tailscale|adguard|web|ntp|all) ;;
        *) die "неизвестный набор: $1 (доступны: awg torrents dlna samba sftp vnstat tailscale adguard web ntp all)" ;;
    esac
    do_set "$1" || die "набор $1 установился с ошибками (см. вывод выше)"
    exit 0
fi

while :; do
cat <<'MENU'

=== Установка пакетов (OpenWrt 25.12.6, Flint 2) ===
 1) awg        — AmneziaWG (из локальных /tmp/*.apk)
 2) torrents   — Transmission + USB-драйверы
 3) dlna       — miniDLNA
 4) samba      — Samba4 + LuCI
 5) sftp       — openssh-sftp-server
 6) vnstat     — учёт трафика (vnstat2)
 7) tailscale  — Tailscale
 8) adguard    — AdGuard Home
 9) web        — nginx + PHP8 + MariaDB (веб-стек)
 n) ntp        — прямой NTP через WAN (защита туннеля после ребута)
 a) all        — всё, кроме awg, по одному (включая ntp)
 q) выход
MENU
printf "Выбор: "
read c
case "$c" in
  1) do_set awg ;;
  2) do_set torrents ;;
  3) do_set dlna ;;
  4) do_set samba ;;
  5) do_set sftp ;;
  6) do_set vnstat ;;
  7) do_set tailscale ;;
  8) do_set adguard ;;
  9) do_set web ;;
  n|N) do_set ntp ;;
  a|A) do_set all ;;
  q|Q|"") break ;;
  *) echo "Нет такого пункта: $c" ;;
esac
done
