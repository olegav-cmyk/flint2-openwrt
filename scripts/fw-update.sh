#!/bin/sh
# ============================================================
# fw-update.sh — проверка и скачивание обновления прошивки OpenWrt
#               и совместимых пакетов AmneziaWG (Flint 2 / GL-MT6000)
# v1.5, 25.12.2026: кэш индексов не сохраняется при IDXFAIL>0 (раньше
#   частичный список фидов залипал и навсегда скрывал пакеты после сбоя сети);
#   таймауты wget/curl; без обновления версии не печатаются AWG-пакеты при
#   выбранном другом VPN; в подсказке после прошивки — автоустановка мастером.
# v1.4, 25.12.2026: для не-AWG VPN-клиентов проверяется наличие их пакетов
#   в официальных индексах целевого релиза (base/luci/packages/routing/telephony/video,
#   target packages, kmods; разбор через `apk adbdump`, кэш /tmp/fw-index-<версия>).
# v1.3, 25.12.2026: проверка совместимости учитывает выбранный VPN-клиент:
#   --vpn awg|wireguard|openvpn|singbox|xray|openconnect|strongswan|zerotier|none|auto
#   (или env VPN_CLIENT). AmneziaWG проверяется только когда выбран awg (или auto
#   нашёл установленный awg); для остальных GitHub-релиз AWG не запрашивается.
# v1.2, 25.12.2026: кэш /tmp/awg-latest.json при недоступном/лимитированном GitHub API
#   (анонимный лимит 60 запросов/час, общий IP туннеля), пропуск уже скачанных APK,
#   откат на прямой URL при ошибке API asset.
# v1.1, 25.12.2026: в sha256sums OpenWrt 25.12.7+ имя файла с ведущей `*`
#   (формат sha256sum -b: "<hash> *<файл>") — разбираем оба формата;
#   APK AmneziaWG качаются через GitHub API asset (Accept: application/octet-stream):
#   прямой github.com/.../releases/download с роутера может не открываться.
# v1.0, 20.12.2026. Каноническое место: /root/scripts/fw-update.sh
#
# Что делает:
#   - определяет текущую версию OpenWrt, целевую платформу и профиль (из board_name);
#   - проверяет последнюю стабильную версию на downloads.openwrt.org;
#   - при доступном обновлении проверяет, выпущен ли AmneziaWG под НОВЫЙ релиз:
#     kmod собирается под конкретное ядро — с несовпадающим ABI модуль не заведётся,
#     и туннель после прошивки останется без VPN;
#   - скачивает в /tmp: прошивку + официальные sha256sums (сверка SHA-256) и,
#     если AmneziaWG совместим, 4 APK из релиза GitHub;
#   - ПРОШИВКУ НЕ ВЫПОЛНЯЕТ: запуск sysupgrade — вручную пользователем
#     (sysupgrade -k /tmp/<файл>.bin либо LuCI → System → Backup/Flash Firmware,
#     галка Keep settings and configuration). Только sysupgrade.bin, не factory.bin.
#
# Запуск:
#   sh fw-update.sh              — full: проверка, затем скачивание при готовности
#   sh fw-update.sh check        — только проверка, ничего не качает
#   sh fw-update.sh download     — скачивание (после прошедшей проверки)
#   sh fw-update.sh full --force — скачать прошивку даже если AmneziaWG под новый
#                                  релиз ещё не выпущен (туннель после обновления
#                                  работать НЕ будет, пока пакеты не появятся).
#   sh fw-update.sh --vpn wireguard   — выбрать VPN-клиент для проверки совместимости
#   sh fw-update.sh --vpn none        — без VPN (проверка AWG не выполняется)
#   VPN_CLIENT=openvpn sh fw-update.sh — то же через переменную окружения;
#   по умолчанию auto: awg проверяется, только если awg уже установлен/настроен.
#
# Отладка/тесты (не нужны в обычной работе):
#   TEST_OPENWRT_RELEASE=25.12.5  — подменить текущую версию
#   TEST_RELEASES_HTML=<файл>     — использовать локальный индекс релизов вместо сети
#   TEST_AWG_LATEST_JSON=<файл>   — использовать локальный JSON релиза AWG вместо сети
#
# Требования: busybox ash; curl или wget; рабочий WAN (напрямую или через туннель).
# ============================================================

die() { echo "ОШИБКА: $*"; exit 1; }

# --- параметры запуска -------------------------------------------------
MODE="full"
FORCE=""
VPN_ARG=""
while [ $# -gt 0 ]; do
  case "$1" in
    check)    MODE="check" ;;
    download) MODE="download" ;;
    full)     MODE="full" ;;
    --force)  FORCE="1" ;;
    --vpn)    shift; [ $# -gt 0 ] || die "не указано значение --vpn"; VPN_ARG="$1" ;;
    --vpn=*)  VPN_ARG="${1#--vpn=}" ;;
    *) die "неизвестный аргумент: $1 (см. заголовок скрипта)" ;;
  esac
  shift
done

VPN_SEL="${VPN_ARG:-${VPN_CLIENT:-auto}}"
case "$VPN_SEL" in
  auto|none|awg|wireguard|openvpn|singbox|xray|openconnect|strongswan|zerotier) ;;
  *) die "неизвестный VPN-клиент: $VPN_SEL (awg|wireguard|openvpn|singbox|xray|openconnect|strongswan|zerotier|none|auto)" ;;
esac
if [ "$VPN_SEL" = "auto" ]; then
  if command -v awg >/dev/null 2>&1 || uci -q get network.awg >/dev/null 2>&1; then
    VPN_SEL="awg"
  else
    VPN_SEL="none"
  fi
fi

vpn_label() {
  case "$1" in
    awg) echo "AmneziaWG" ;;
    wireguard) echo "WireGuard" ;;
    openvpn) echo "OpenVPN" ;;
    singbox) echo "sing-box" ;;
    xray) echo "Xray-core" ;;
    openconnect) echo "OpenConnect" ;;
    strongswan) echo "StrongSwan (IPsec/IKEv2)" ;;
    zerotier) echo "ZeroTier" ;;
    none) echo "без VPN" ;;
    *) echo "$1" ;;
  esac
}

vpn_pkgs() {
  case "$1" in
    wireguard)   echo "kmod-wireguard wireguard-tools luci-proto-wireguard rpcd-mod-wireguard" ;;
    openvpn)     echo "openvpn-openssl luci-app-openvpn luci-i18n-openvpn-ru" ;;
    singbox)     echo "sing-box" ;;
    xray)        echo "xray-core v2ray-geoip v2ray-geosite" ;;
    openconnect) echo "openconnect luci-proto-openconnect" ;;
    strongswan)  echo "strongswan-default luci-app-strongswan-swanctl luci-i18n-strongswan-swanctl-ru" ;;
    zerotier)    echo "zerotier" ;;
    *) echo "" ;;
  esac
}

URL_REL="https://downloads.openwrt.org/releases"
URL_AWG="https://api.github.com/repos/Slava-Shchipunov/awg-openwrt/releases/latest"
DL="/tmp"
AWG_PKGS="kmod-amneziawg amneziawg-tools luci-proto-amneziawg luci-i18n-amneziawg-ru"

fetch() { # $1 URL, $2 файл
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --max-time 300 -o "$2" "$1"
  else
    wget -q -T 300 -O "$2" "$1"
  fi
}

fetch_h() { # $1 URL, $2 файл, $3 HTTP-заголовок
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --max-time 300 -H "$3" -o "$2" "$1"
  else
    wget -q -T 300 --header="$3" -O "$2" "$1"
  fi
}

asset_id() { # $1 имя файла -> id asset в JSON релиза AWG (или пусто)
  grep -oE '"url":"[^"]+/releases/assets/[0-9]+","id":[0-9]+,"node_id":"[^"]+","name":"[^"]*"' "$AJ" \
    | grep -F "\"name\":\"$1\"" \
    | sed -n 's#.*/releases/assets/\([0-9]*\)".*#\1#p' | head -n1
}

ver_num() { # $1 версия X.Y.Z -> число для сравнения
  echo "$1" | awk -F. '{ printf "%d", ($1 * 1000000) + ($2 * 1000) + $3 }'
}

# --- текущая версия и профиль ------------------------------------------
TARGET_URL="mediatek/filogic"
TARGET_FILE="mediatek-filogic"
TARGET_AWG="mediatek_filogic"
ARCH="aarch64_cortex-a53"
PROFILE="glinet_gl-mt6000"

if [ -n "$TEST_OPENWRT_RELEASE" ]; then
  CUR="$TEST_OPENWRT_RELEASE"
else
  [ -r /etc/openwrt_release ] || die "нет /etc/openwrt_release — это OpenWrt?"
  . /etc/openwrt_release
  CUR="$DISTRIB_RELEASE"
  [ -n "$DISTRIB_TARGET" ] && TARGET_URL="$DISTRIB_TARGET" && { TARGET_FILE=$(echo "$DISTRIB_TARGET" | sed 's|/|-|'); TARGET_AWG=$(echo "$DISTRIB_TARGET" | sed 's|/|_|'); }
  [ -n "$DISTRIB_ARCH" ] && ARCH="$DISTRIB_ARCH"
fi
[ -r /tmp/sysinfo/board_name ] && PROFILE=$(sed 's/,/_/g' /tmp/sysinfo/board_name)

# --- последняя стабильная версия ----------------------------------------
RH="$DL/openwrt-releases.html"
if [ -n "$TEST_RELEASES_HTML" ]; then
  [ -r "$TEST_RELEASES_HTML" ] || die "не найден тестовый индекс: $TEST_RELEASES_HTML"
  RH="$TEST_RELEASES_HTML"
else
  fetch "$URL_REL/" "$RH" || die "не удалось получить список релизов OpenWrt (WAN? curl/wget?)"
fi

NEWLIST=$(grep -oE 'href="[0-9]+(\.[0-9]+)+/"' "$RH" | sed 's/.*"\(.*\)\/"/\1/' | grep -v -- '-rc' | sort -u)
[ -n "$NEWLIST" ] || die "не найдено ни одного релиза в индексе $URL_REL/"

BEST=""; BESTN=0
for v in $NEWLIST; do
  n=$(ver_num "$v")
  if [ "$n" -gt "$BESTN" ]; then BESTN="$n"; BEST="$v"; fi
done
[ -n "$BEST" ] || die "не удалось определить последнюю версию"

CURN=$(ver_num "$CUR")

echo "Текущая версия OpenWrt: $CUR ($TARGET_FILE, $ARCH, профиль $PROFILE)"
echo "Последний стабильный релиз: $BEST"
echo "VPN-клиент: $(vpn_label "$VPN_SEL")"
echo

if [ "$CURN" -ge "$BESTN" ]; then
  echo "Обновление прошивки не требуется — стоит последняя стабильная версия."
  if [ "$VPN_SEL" = "awg" ]; then
    echo
    echo "Установленные пакеты AmneziaWG:"
    apk list -I 2>/dev/null | grep -i amneziawg || echo "  (не найдены)"
  fi
  exit 0
fi

FW_NAME="openwrt-${BEST}-${TARGET_FILE}-${PROFILE}-squashfs-sysupgrade.bin"

# --- совместимость VPN-клиента с новым релизом ---------------------------
AWG_OK=0
VPN_OK=1
if [ "$VPN_SEL" = "awg" ]; then
echo "Проверка совместимости AmneziaWG с релизом $BEST ..."
AJ="$DL/awg-latest.json"
if [ -n "$TEST_AWG_LATEST_JSON" ]; then
  [ -r "$TEST_AWG_LATEST_JSON" ] || die "не найден тестовый JSON: $TEST_AWG_LATEST_JSON"
  AJ="$TEST_AWG_LATEST_JSON"
else
  AJ_TMP="$AJ.tmp"
  if fetch "$URL_AWG" "$AJ_TMP"; then
    mv "$AJ_TMP" "$AJ"
  else
    rm -f "$AJ_TMP"
    if [ -s "$AJ" ]; then
      echo "  ВНИМАНИЕ: GitHub API не отдал список релизов (лимит 60/час или сеть) — использую сохранённый $AJ"
    else
      die "не удалось получить список релизов AmneziaWG (GitHub API: лимит 60/час или сеть). Попробуйте позже или скачайте APK вручную с https://github.com/Slava-Shchipunov/awg-openwrt/releases"
    fi
  fi
fi

AWG_TAG=$(sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' "$AJ" | head -n1)
[ -n "$AWG_TAG" ] || die "не удалось определить последний релиз AmneziaWG"

URLS=$(grep -oE '"browser_download_url": *"[^"]+"' "$AJ" | sed 's/.*: *"//; s/"$//')

AWG_OK=1
MISSING=""
for p in $AWG_PKGS; do
  echo "$URLS" | grep -q "${p}_v${BEST}_${ARCH}_${TARGET_AWG}.apk" || { AWG_OK=0; MISSING="$MISSING $p"; }
done

if [ "$AWG_OK" = "1" ]; then
  echo "  OK: пакет AmneziaWG v${BEST} выпущен (последний релиз AWG: $AWG_TAG)."
else
  echo "  НЕТ совместимых пакетов AmneziaWG под релиз $BEST"
  echo "  (последний релиз AWG: $AWG_TAG; отсутствуют:$MISSING)"
  echo "  После прошивки на $BEST туннель НЕ поднимется, пока пакеты не выйдут."
  if [ -z "$FORCE" ]; then
    echo
    echo "Скачивание прошивки отменено. Проверьте позже: sh /root/scripts/fw-update.sh"
    echo "(если очень нужно — sh /root/scripts/fw-update.sh full --force)"
    exit 2
  fi
  echo "  --force: скачиваю прошивку по вашему указанию."
fi
elif [ "$VPN_SEL" = "none" ]; then
  echo "Проверка VPN-совместимости не требуется: VPN не выбран."
else
  echo "Проверка совместимости $(vpn_label "$VPN_SEL") с релизом $BEST ..."
  VPN_PKGS=$(vpn_pkgs "$VPN_SEL")
  IDXDIR="$DL/fw-index-$BEST"
  LIST="$IDXDIR/packages.list"
  mkdir -p "$IDXDIR"
  if [ ! -s "$LIST" ]; then
    IDXFAIL=0
    for feed in base luci packages routing telephony video; do
      f="$IDXDIR/feed-$feed.adb"
      if [ ! -s "$f" ]; then
        fetch "$URL_REL/$BEST/packages/$ARCH/$feed/packages.adb" "$f" || { rm -f "$f"; IDXFAIL=$((IDXFAIL + 1)); }
      fi
    done
    f="$IDXDIR/target-packages.adb"
    if [ ! -s "$f" ]; then
      fetch "$URL_REL/$BEST/targets/$TARGET_URL/packages/packages.adb" "$f" || { rm -f "$f"; IDXFAIL=$((IDXFAIL + 1)); }
    fi
    KDIR=""
    if fetch "$URL_REL/$BEST/targets/$TARGET_URL/kmods/" "$IDXDIR/kmods.html"; then
      KDIR=$(grep -oE 'href="[0-9][^"/]+/"' "$IDXDIR/kmods.html" | head -n1 | sed 's/href="//;s/\/"//')
    fi
    if [ -n "$KDIR" ]; then
      f="$IDXDIR/kmods.adb"
      if [ ! -s "$f" ]; then
        fetch "$URL_REL/$BEST/targets/$TARGET_URL/kmods/$KDIR/packages.adb" "$f" || { rm -f "$f"; IDXFAIL=$((IDXFAIL + 1)); }
      fi
    else
      IDXFAIL=$((IDXFAIL + 1))
    fi
    : > "$LIST.tmp"
    for f in "$IDXDIR"/*.adb; do
      [ -s "$f" ] || continue
      apk adbdump "$f" 2>/dev/null | sed -n 's/^  - name: //p' >> "$LIST.tmp"
    done
    sort -u "$LIST.tmp" > "$LIST.sorted" 2>/dev/null || cp "$LIST.tmp" "$LIST.sorted"
    if [ -s "$LIST.sorted" ]; then
      rm -f "$LIST.tmp"
      if [ "$IDXFAIL" -eq 0 ]; then
        mv "$LIST.sorted" "$LIST"
      else
        # частичный индекс не кэшируем: иначе один сбой сети навсегда «спрячет» пакеты
        mv "$LIST.sorted" "$IDXDIR/packages.partial"
        LIST="$IDXDIR/packages.partial"
        echo "  ВНИМАНИЕ: не скачано индексов фида: $IDXFAIL — проверка может быть неполной"
      fi
      echo "$IDXFAIL" > "$IDXDIR/failed"
    else
      rm -f "$LIST.tmp" "$LIST.sorted"
      die "не удалось получить индексы пакетов для $BEST (проверьте WAN или повторите позже)"
    fi
  fi
  IDXFAIL=$(cat "$IDXDIR/failed" 2>/dev/null || echo 0)
  MISSING_PKGS=""
  for p in $VPN_PKGS; do
    grep -qx "$p" "$LIST" || MISSING_PKGS="$MISSING_PKGS $p"
  done
  if [ -n "$MISSING_PKGS" ]; then
    VPN_OK=0
    echo "  НЕТ: в официальном фиде $BEST нет пакетов:$MISSING_PKGS"
    [ "$IDXFAIL" -gt 0 ] && echo "  (не скачано индексов: $IDXFAIL — часть фидов могла быть недоступна)"
    echo "  После прошивки на $BEST выбранный VPN-клиент не установится из фида."
    if [ -z "$FORCE" ]; then
      echo
      echo "Скачивание прошивки отменено. Проверьте позже или выберите другой VPN-клиент."
      echo "(если очень нужно — sh /root/scripts/fw-update.sh full --force)"
      exit 2
    fi
    echo "  --force: скачиваю прошивку по вашему указанию."
  else
    echo "  OK: все пакеты $(vpn_label "$VPN_SEL") есть в фиде $BEST."
    [ "$IDXFAIL" -gt 0 ] && echo "  (не скачано индексов: $IDXFAIL — после прошивки проверьте установку через мастер)"
  fi
fi

if [ "$MODE" = "check" ]; then
  echo
  echo "Режим check: скачивание не выполнялось."
  exit 0
fi

# --- скачивание прошивки и сверка SHA-256 --------------------------------
echo
echo "Скачивание прошивки: $FW_NAME"
fetch "$URL_REL/$BEST/targets/$TARGET_URL/sha256sums" "$DL/openwrt-sha256sums" \
  || die "не удалось скачать sha256sums"
fetch "$URL_REL/$BEST/targets/$TARGET_URL/$FW_NAME" "$DL/$FW_NAME" \
  || die "не удалось скачать прошивку"

WANT=$(awk -v f="$FW_NAME" '{ n=$2; sub(/^\*/,"",n); if (n==f) { print $1; exit } }' "$DL/openwrt-sha256sums")
[ -n "$WANT" ] || die "имя $FW_NAME не найдено в официальных sha256sums"
GOT=$(sha256sum "$DL/$FW_NAME" | awk '{print $1}')
[ "$GOT" = "$WANT" ] || die "SHA-256 прошивки не совпал с официальным! ($GOT vs $WANT) — удалите файл и повторите"
echo "  SHA-256 совпадает с официальным: $GOT"

# --- скачивание APK AmneziaWG --------------------------------------------
if [ "$AWG_OK" = "1" ]; then
  echo
  echo "Скачивание пакетов AmneziaWG ($AWG_TAG):"
  for p in $AWG_PKGS; do
    FN="${p}_v${BEST}_${ARCH}_${TARGET_AWG}.apk"
    if [ -s "$DL/$FN" ]; then
      echo "  уже есть: $FN ($(wc -c < "$DL/$FN") Б)"
      continue
    fi
    U=$(echo "$URLS" | grep "$FN" | head -n1)
    [ -n "$U" ] || die "не найден URL для $p"
    AID=$(asset_id "$FN")
    OKDL=0
    if [ -n "$AID" ]; then
      fetch_h "https://api.github.com/repos/Slava-Shchipunov/awg-openwrt/releases/assets/$AID" "$DL/$FN" "Accept: application/octet-stream" && OKDL=1
    fi
    if [ "$OKDL" != "1" ]; then
      rm -f "$DL/$FN"
      fetch "$U" "$DL/$FN" && OKDL=1
    fi
    if [ "$OKDL" = "1" ] && [ -s "$DL/$FN" ]; then
      echo "  скачан: $FN ($(wc -c < "$DL/$FN") Б)"
    else
      die "не удалось скачать $p — скачайте вручную: $U (и положите в $DL/$FN)"
    fi
  done
fi

echo
echo "=== Готово к прошивке ==="
echo "1) (рекомендуется) sh /etc/backup.sh — свежий бэкап конфига на USB"
echo "2) Прошивка с сохранением настроек:"
echo "   sysupgrade -k $DL/$FW_NAME"
echo "   или LuCI → System → Backup/Flash Firmware → галка Keep settings"
echo "3) После перезагрузки мастер сам переподключится, загрузит набор скриптов и установит выбранный VPN;"
echo "   вручную: sh /root/scripts/install.sh <набор>, затем sh /root/scripts/status.sh."
if [ "$VPN_SEL" = "awg" ] && [ "$AWG_OK" = "0" ]; then
  echo "ВНИМАНИЕ: пакеты AmneziaWG под $BEST НЕ скачаны (не выпущены) — туннель после прошивки не поднимется."
elif [ "$VPN_SEL" != "awg" ] && [ "$VPN_SEL" != "none" ] && [ "$VPN_OK" = "0" ]; then
  echo "ВНИМАНИЕ: пакеты $(vpn_label "$VPN_SEL") в фиде $BEST не найдены — после прошивки клиент не установится."
fi
exit 0
