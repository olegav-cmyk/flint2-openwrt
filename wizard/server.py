#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Мастер настройки роутера Flint 2 (GL-MT6000, OpenWrt 25.12.x).

Локальный веб-сервер: подключение по SSH, прошивка, загрузка набора скриптов
из каталога репозитория (рядом со wizard/ или OPENWRT_REPO), установка приложений и диагностика.
"""
import argparse, base64, codecs, hashlib, json, os, re, secrets, shlex, shutil, subprocess, sys, threading, time, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

try:
    import paramiko
except ImportError:
    sys.exit("Не установлен paramiko. Запустите run-wizard.cmd (он поставит зависимости) или: python -m pip install -r requirements.txt")

FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent)
REPO = Path(os.environ["OPENWRT_REPO"]) if os.environ.get("OPENWRT_REPO") else None
if REPO is None:
    if FROZEN and (APP_DIR / "repo" / "scripts").is_dir():
        REPO = APP_DIR / "repo"
    else:
        for _cand in (APP_DIR.parent, APP_DIR.parent / "OpenWrt"):
            if (_cand / "scripts").is_dir():
                REPO = _cand
                break
        else:
            REPO = APP_DIR.parent / "OpenWrt"
WEB = APP_DIR / "web"
PORT = 8787

LOCK = threading.RLock()
STATE = {
    "host": "192.168.0.1", "user": "root", "password": None, "saved_password": False, "connected": False,
    "info": {}, "installed": {}, "running": {}, "profiles": [], "active_profile": "",
    "pre_flash_apps": [],
    "vpn_client": "", "vpn_check": {}, "post_flash_pending": False,
    "owner_mode": False,
    "repo": str(REPO), "firmware": [],
}
FIRMWARE_CACHE = []
JOB = {"id": 0, "title": "", "running": False, "output": "", "exit": None, "ok": None, "started": 0}
AUTH_MARK = re.compile(r"^[A-Za-z0-9._-]+$")

VPN_CLIENTS = [
    {"id": "none", "name": "Без VPN", "short": "Обычный роутер: интернет напрямую, VPN не устанавливается.",
     "desc": "Мастер не будет скачивать и ставить VPN-пакеты. Пункты AmneziaWG, RU-direct и серверы Amnezia Premium можно пропустить.",
     "packages": [], "flag": "", "install": "none",
     "manual": ["Настройте WAN и Wi-Fi на шаге 5 — этого достаточно для обычного интернета.",
                "Если позже понадобится VPN, вернитесь на этот шаг и выберите клиент."]},
    {"id": "awg", "name": "AmneziaWG", "short": "Обфусцированный WireGuard (Amnezia). Пакеты из /tmp репозитория.",
     "desc": "Тот же протокол, что в приложении AmneziaVPN. Ставится из локальных APK (kmod + tools + LuCI), не из интернет-фида.",
     "packages": ["kmod-amneziawg", "amneziawg-tools", "luci-proto-amneziawg", "luci-i18n-amneziawg-ru"], "flag": "awg", "install": "awg",
     "manual": ["После установки перезагрузите роутер: <code>reboot</code> (модуль ядра подхватится при старте).",
                "Импорт .conf: LuCI → Сеть → Интерфейсы → awg → Импорт (или <code>sh /root/scripts/awg-mgr.sh apply-conf файл.conf</code>).",
                "У пира в LuCI проверьте галочку <b>Route Allowed IPs</b> — без неё трафик не пойдёт в туннель."]},
    {"id": "wireguard", "name": "WireGuard", "short": "Лёгкий и быстрый VPN (официальный пакет OpenWrt).",
     "desc": "Стандартный WireGuard: kmod-wireguard, утилита wg и протокол для LuCI. Подходит для .conf от любого WireGuard-провайдера.",
     "packages": ["kmod-wireguard", "wireguard-tools", "luci-proto-wireguard", "rpcd-mod-wireguard"], "flag": "wireguard", "install": "apk",
     "manual": ["LuCI → Сеть → Интерфейсы → Добавить интерфейс → протокол <b>WireGuard</b>.",
                "Перенесите PrivateKey, Address, PublicKey, PresharedKey и Endpoint из .conf (или сгенерируйте ключи кнопкой).",
                "В Allowed IPs укажите <code>0.0.0.0/0</code> и включите <b>Route Allowed IPs</b>, чтобы весь трафик пошёл в туннель."]},
    {"id": "openvpn", "name": "OpenVPN", "short": "Классический OpenVPN (OpenSSL) + LuCI-приложение.",
     "desc": "Пакет openvpn-openssl с ядерным ускорением (kmod-ovpn-backports) и веб-интерфейсом luci-app-openvpn.",
     "packages": ["openvpn-openssl", "luci-app-openvpn", "luci-i18n-openvpn-ru"], "flag": "openvpn", "install": "apk",
     "manual": ["LuCI → Сервисы → OpenVPN → загрузите .ovpn (или положите файл в <code>/etc/openvpn/</code>).",
                "Включите <b>Enabled</b> и <b>Autostart</b>; если конфиг от провайдера без маршрутизации — добавьте в .ovpn строку <code>redirect-gateway def1</code>.",
                "Проверьте статус внизу страницы OpenVPN (должен появиться tun-интерфейс)."]},
    {"id": "singbox", "name": "sing-box", "short": "Универсальный прокси: VLESS, VMess, Trojan, Shadowsocks, Hysteria.",
     "desc": "sing-box 1.13 из официального фида OpenWrt. Конфигурация — JSON-файл (без отдельного LuCI-приложения).",
     "packages": ["sing-box"], "flag": "singbox", "install": "apk",
     "manual": ["Положите конфиг в <code>/etc/sing-box/config.json</code> (JSON из панели/подписки или собранный вручную).",
                "Запуск: <code>/etc/init.d/sing-box enable &amp;&amp; /etc/init.d/sing-box start</code>; лог: <code>logread -e sing-box</code>.",
                "Для прозрачного проксирования трафика LAN нужны правила TPROXY/nftables (вручную; sing-box сам маршруты не меняет)."]},
    {"id": "xray", "name": "Xray-core", "short": "VLESS/VMess/Reality/Trojan; гео-базы geoip и geosite.",
     "desc": "xray-core 26.11 из официального фида + базы geoip/geosite. Управление — через JSON-конфиг или v2rayA (не входит в набор).",
     "packages": ["xray-core", "v2ray-geoip", "v2ray-geosite"], "flag": "xray", "install": "apk",
     "manual": ["Конфиг: <code>/usr/share/xray/config.json</code> (пример — в /usr/share/xray или в пакете xray-example).",
                "Запуск: <code>/etc/init.d/xray enable &amp;&amp; /etc/init.d/xray start</code>.",
                "Для прозрачного прокси нужны правила TPROXY/nftables — настраиваются вручную (или через v2rayA)."]},
    {"id": "openconnect", "name": "OpenConnect", "short": "Cisco AnyConnect, Pulse, GlobalProtect, ocserv.",
     "desc": "SSL-VPN клиент openconnect + протокол OpenConnect для LuCI.",
     "packages": ["openconnect", "luci-proto-openconnect"], "flag": "openconnect", "install": "apk",
     "manual": ["LuCI → Сеть → Интерфейсы → Добавить интерфейс → протокол <b>OpenConnect</b>.",
                "Укажите адрес сервера и логин/пароль (или сертификат), при необходимости — группу и VPN-протокол.",
                "Включите интерфейс и проверьте маршрут по умолчанию через него."]},
    {"id": "strongswan", "name": "StrongSwan (IPsec/IKEv2)", "short": "IPsec/IKEv2-клиент с LuCI swanctl. Тяжёлый — 65 пакетов.",
     "desc": "Полный стек IPsec: strongswan-default + графическая настройка через luci-app-strongswan-swanctl.",
     "packages": ["strongswan-default", "luci-app-strongswan-swanctl", "luci-i18n-strongswan-swanctl-ru"], "flag": "strongswan", "install": "apk",
     "manual": ["LuCI → VPN → StrongSwan: добавьте подключение IKEv2 (сервер, PSK или сертификат, логин/пароль).",
                "Альтернатива: положите конфиг в <code>/etc/swanctl/conf.d/*.conf</code> и выполните <code>/etc/init.d/strongswan restart</code>.",
                "Проверьте статус: <code>swanctl --list-sas</code>."]},
    {"id": "zerotier", "name": "ZeroTier", "short": "Виртуальная сеть (mesh/SD-WAN), не выход в интернет.",
     "desc": "zerotier 1.16: объединяет устройства в общую частную сеть. Для доступа в интернет через внешний выход не подходит.",
     "packages": ["zerotier"], "flag": "zerotier", "install": "apk",
     "manual": ["Включите сервис: <code>/etc/init.d/zerotier enable &amp;&amp; /etc/init.d/zerotier start</code>.",
                "Подключитесь к сети: <code>zerotier-cli join &lt;network-id&gt;</code>, затем подтвердите устройство в ZeroTier Central.",
                "Это виртуальная частная сеть, а не VPN-выход для всего трафика."]},
]
VPN_BY_ID = {v["id"]: v for v in VPN_CLIENTS}
CONFIG_PATH = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OpenWrtWizard" / "config.json"
OWNER_HASH = "216020990a9555d2572170fef5ad5fdc66520619125b69940d63c057142f0400"

BOT_DIR = "station-bot"
BOT_REMOTE = "/opt/station-bot"
BOT_INIT = "/etc/init.d/station-bot"
BOT_PERSIST = [BOT_REMOTE, BOT_INIT]
BOT_DEFAULTS = {
    "deepseek_base_url": "https://api.deepseek.com",
    "model": "deepseek-flash",
    "web_search": True,
    "require_mention": False,
    "knowledge_path": "/opt/station-bot/knowledge.json",
    "data_dir": "/opt/station-bot/data",
    "control_bind": "0.0.0.0",
    "control_port": 18977,
    "lease_ttl_seconds": 20,
    "startup_grace_seconds": 4,
    "poll_timeout": 2,
    "max_history": 8,
    "max_file_bytes": 8388608,
    "max_image_bytes": 6291456,
    "max_log_chars": 24000,
    "api_timeout": 150,
}


def _dpapi(data, decrypt):
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    fn.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(DATA_BLOB)]
    fn.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.c_void_p))
    blob_out = DATA_BLOB()
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("DPAPI error %d" % ctypes.get_last_error())
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def protect_password(text):
    if not text:
        return ""
    try:
        if os.name == "nt":
            return "dpapi:" + base64.b64encode(_dpapi(text.encode("utf-8"), False)).decode()
    except Exception:
        pass
    return "plain:" + base64.b64encode(text.encode("utf-8")).decode()


def unprotect_password(secret):
    if not secret:
        return ""
    try:
        if secret.startswith("dpapi:"):
            return _dpapi(base64.b64decode(secret[6:]), True).decode("utf-8")
        if secret.startswith("plain:"):
            return base64.b64decode(secret[6:]).decode("utf-8")
    except Exception:
        pass
    return ""


def load_saved():
    try:
        d = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return (d.get("host") or "192.168.0.1", d.get("user") or "root",
                unprotect_password(d.get("secret") or ""), d.get("vpn_client") or "",
                bool(d.get("post_flash_pending")),
                [str(x) for x in (d.get("pre_flash_apps") or [])],
                bool(d.get("owner_mode")))
    except Exception:
        return "192.168.0.1", "root", "", "", False, [], False


def save_saved():
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        d = {"host": STATE["host"], "user": STATE["user"],
             "secret": protect_password(STATE["password"] or ""),
             "vpn_client": STATE.get("vpn_client") or "",
             "post_flash_pending": bool(STATE.get("post_flash_pending")),
             "pre_flash_apps": list(STATE.get("pre_flash_apps") or []),
             "owner_mode": bool(STATE.get("owner_mode"))}
        CONFIG_PATH.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        print("Не удалось сохранить параметры подключения:", e, file=sys.stderr)


def auto_connect():
    try:
        refresh_state()
        with LOCK:
            STATE["connected"] = True
    except Exception:
        with LOCK:
            STATE["connected"] = False


def log_line(job_id, text):
    with LOCK:
        if JOB["id"] == job_id:
            JOB["output"] += text
            if len(JOB["output"]) > 60000:
                JOB["output"] = JOB["output"][-50000:]


def set_job_output(job_id, text):
    with LOCK:
        if JOB["id"] == job_id:
            JOB["output"] += text


def ssh_connect():
    p = STATE["password"]
    if not p:
        raise RuntimeError("Сначала подключитесь к роутеру (шаг 1)")
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(STATE["host"], username=STATE["user"], password=p, timeout=10,
              banner_timeout=10, auth_timeout=10, look_for_keys=False, allow_agent=False)
    return c


def ssh_run(cmd, timeout=120):
    c = ssh_connect()
    try:
        _, so, se = c.exec_command(cmd, timeout=timeout)
        out = so.read().decode("utf-8", "replace")
        err = se.read().decode("utf-8", "replace")
        rc = so.channel.recv_exit_status()
        return rc, out + err
    finally:
        c.close()


def ssh_stream(cmd, job_id, timeout=2400):
    c = ssh_connect()
    try:
        ch = c.get_transport().open_session()
        ch.settimeout(0.5)
        ch.exec_command(cmd)
        dec_out = codecs.getincrementaldecoder("utf-8")("replace")
        dec_err = codecs.getincrementaldecoder("utf-8")("replace")
        end = time.time() + timeout
        while True:
            got = False
            while ch.recv_ready():
                got = True
                set_job_output(job_id, dec_out.decode(ch.recv(4096)))
            while ch.recv_stderr_ready():
                got = True
                set_job_output(job_id, dec_err.decode(ch.recv_stderr(4096)))
            if ch.exit_status_ready() and not ch.recv_ready() and not ch.recv_stderr_ready():
                break
            if time.time() > end:
                raise TimeoutError(f"команда выполняется дольше {timeout} с")
            if not got:
                time.sleep(0.05)
        set_job_output(job_id, dec_out.decode(b"", final=True))
        set_job_output(job_id, dec_err.decode(b"", final=True))
        return ch.recv_exit_status()
    finally:
        c.close()


def refresh_state():
    """Читает факты роутера и статусы установленного (только чтение)."""
    cmd = r'''
echo "model=$(cat /tmp/sysinfo/board_name 2>/dev/null)"
echo "distrib=$( . /etc/openwrt_release 2>/dev/null; printf '%s' "${DISTRIB_DESCRIPTION:-}" )"
echo "kernel=$(uname -r 2>/dev/null)"
echo "uptime=$(awk -F. '{print $1}' /proc/uptime 2>/dev/null)"
echo "lan=$(ip -4 addr show br-lan 2>/dev/null | sed -n 's/.*inet \([^ ]*\).*/\1/p' | head -n1)"
echo "wan=$(ip -4 addr show eth1 2>/dev/null | sed -n 's/.*inet \([^ ]*\).*/\1/p' | head -n1)"
echo "route=$(ip route show default 2>/dev/null | head -n1)"
echo "memfree=$(awk '/MemFree/{print $2}' /proc/meminfo 2>/dev/null)kB"
echo "release=$( . /etc/openwrt_release 2>/dev/null; printf '%s' "${DISTRIB_RELEASE:-}" )"
echo "arch=$( . /etc/openwrt_release 2>/dev/null; printf '%s' "${DISTRIB_ARCH:-}" )"
echo "target=$( . /etc/openwrt_release 2>/dev/null; printf '%s' "${DISTRIB_TARGET:-}" )"
echo "overlay_free_kb=$(df -k /overlay 2>/dev/null | awk 'NR==2{print $4}')"
echo "scripts=$(test -f /root/scripts/status.sh && echo 1 || echo 0)"
echo "awg=$(command -v awg >/dev/null 2>&1 && echo 1 || echo 0)"
echo "awg_handshake=$(awg show awg 2>/dev/null | grep -c 'latest handshake')"
echo "wireguard=$(command -v wg >/dev/null 2>&1 && echo 1 || echo 0)"
echo "openvpn=$(command -v openvpn >/dev/null 2>&1 && echo 1 || echo 0)"
echo "singbox=$(command -v sing-box >/dev/null 2>&1 && echo 1 || echo 0)"
echo "xray=$(command -v xray >/dev/null 2>&1 && echo 1 || echo 0)"
echo "openconnect=$(command -v openconnect >/dev/null 2>&1 && echo 1 || echo 0)"
echo "strongswan=$( (command -v swanctl || command -v charon) >/dev/null 2>&1 && echo 1 || echo 0)"
echo "zerotier=$(command -v zerotier-cli >/dev/null 2>&1 && echo 1 || echo 0)"
echo "transmission=$(ls /etc/init.d/transmission* 2>/dev/null | grep -q . && echo 1 || echo 0)"
echo "minidlna=$(test -f /etc/init.d/minidlna && echo 1 || echo 0)"
echo "samba=$(test -f /etc/init.d/samba4 && echo 1 || echo 0)"
echo "sftp=$(test -x /usr/libexec/sftp-server -o -x /usr/lib/sftp-server && echo 1 || echo 0)"
echo "vnstat=$(test -f /etc/init.d/vnstat -o -f /etc/init.d/vnstatd && echo 1 || echo 0)"
echo "tailscale=$(command -v tailscale >/dev/null 2>&1 && echo 1 || echo 0)"
echo "adguard=$(ls /etc/init.d/AdGuardHome /etc/init.d/adguardhome /usr/bin/AdGuardHome 2>/dev/null | head -n1 | grep -q . && echo 1 || echo 0)"
echo "web=$(test -f /etc/init.d/nginx && echo 1 || echo 0)"
echo "bot=$(test -x /opt/station-bot/station-bot && test -x /etc/init.d/station-bot && echo 1 || echo 0)"
echo "bot_config=$(test -f /opt/station-bot/config.json && echo 1 || echo 0)"
echo "run_awg=$(ifstatus awg 2>/dev/null | grep -q '"up": true' && echo 1 || echo 0)"
echo "run_wireguard=$(wg show interfaces 2>/dev/null | grep -q . && echo 1 || echo 0)"
echo "run_openvpn=$(pidof openvpn >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_singbox=$(pidof sing-box >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_xray=$(pidof xray >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_openconnect=$(pidof openconnect >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_strongswan=$(pidof charon >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_zerotier=$(pidof zerotier-one >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_transmission=$(pidof transmission-daemon >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_minidlna=$(pidof minidlnad >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_samba=$(pidof smbd >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_vnstat=$(pidof vnstatd >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_tailscale=$(pidof tailscaled >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_adguard=$(pidof AdGuardHome >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_web=$(pidof nginx >/dev/null 2>&1 && echo 1 || echo 0)"
echo "run_bot=$(pidof station-bot >/dev/null 2>&1 && echo 1 || echo 0)"
echo "rudirect=$(nft list table inet rudirect >/dev/null 2>&1 && echo 1 || echo 0)"
echo "profiles=$(ls /etc/amz-servers/*.conf 2>/dev/null | sed 's#.*/##;s#\.conf$##' | tr '\n' ',')"
echo "active=$(cat /etc/amz-servers/active 2>/dev/null)"
echo "tmpfw=$(ls -t /tmp/openwrt-*-sysupgrade.bin 2>/dev/null | head -n1)"
'''
    rc, out = ssh_run(cmd, timeout=40)
    if rc != 0 and not out.strip():
        raise RuntimeError("роутер не ответил на запрос состояния")
    info, installed, running = {}, {}, {}
    for line in out.splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if k in ("model", "distrib", "kernel", "uptime", "lan", "wan", "route", "memfree", "tmpfw",
                 "release", "arch", "target", "overlay_free_kb"):
            info[k] = v
        elif k == "profiles":
            STATE["profiles"] = [x for x in v.split(",") if x]
        elif k == "active":
            STATE["active_profile"] = v
        elif k == "awg_handshake":
            info[k] = v
        elif k.startswith("run_"):
            running[k[4:]] = v == "1"
        else:
            installed[k] = v == "1"
    STATE["info"] = info
    STATE["installed"] = installed
    STATE["running"] = running
    # uptime в человекочитаемый вид
    try:
        sec = int(info.get("uptime") or 0)
        d, sec = divmod(sec, 86400)
        h, sec = divmod(sec, 3600)
        m = sec // 60
        info["uptime_h"] = (f"{d} д {h} ч {m} мин" if d else f"{h} ч {m} мин")
    except Exception:
        info["uptime_h"] = info.get("uptime", "")


def local_firmware():
    out = []
    fwdir = REPO / "firmware"
    if fwdir.is_dir():
        for f in sorted(fwdir.glob("*.bin")):
            h = hashlib.sha256()
            with open(f, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            out.append({"name": f.name, "size": f.stat().st_size, "sha256": h.hexdigest()})
    return out


def start_job(title, target):
    with LOCK:
        if JOB["running"]:
            raise RuntimeError("Дождитесь завершения текущей операции")
        JOB.update({"id": JOB["id"] + 1, "title": title, "running": True, "output": "", "exit": None, "ok": None, "started": time.time()})
        jid = JOB["id"]

    def run():
        ok = None
        try:
            code = target(jid)
            with LOCK:
                JOB["exit"] = code
                JOB["ok"] = code == 0
        except Exception as e:
            with LOCK:
                JOB["exit"] = -1
                JOB["ok"] = False
                JOB["output"] += f"\n[ошибка] {e}\n"
        finally:
            try:
                refresh_state()
            except Exception as e:
                log_line(jid, f"\n[состояние] не обновлено: {e}\n")
            with LOCK:
                JOB["running"] = False

    threading.Thread(target=run, daemon=True).start()
    return jid


def job_cmd(title, cmd, timeout=2400, disconnect_ok=False):
    def target(jid):
        log_line(jid, f"$ {cmd}\n\n")
        try:
            rc = ssh_stream(cmd, jid, timeout=timeout)
            log_line(jid, f"\n\n[код возврата {rc}]\n")
            return rc
        except Exception as e:
            if disconnect_ok:
                log_line(jid, f"\n\n{cmd.split()[0]} выполнен, соединение оборвалось ({e}).\n"
                               "Это нормально: роутер перезагружается/меняет адрес. Подождите 2–3 минуты и подключитесь заново.\n")
                return 0
            raise
    return start_job(title, target)


def cmd_quote(words):
    return " ".join(shlex.quote(str(w)) for w in words)


PERSIST_PATHS = ["/root/scripts", "/etc/ru-direct.sh", "/etc/ru-update.sh", "/etc/backup.sh",
                 "/etc/extra-cidr.txt", "/etc/ru-ipv4-cidr.txt", "/etc/amz-servers", "/etc/sysupgrade.conf"]


def ensure_dns(jid):
    """После flash: AdGuard Home теряется, а dnsmasq мог остаться с port=0."""
    cmd = ("if ! nslookup downloads.openwrt.org 127.0.0.1 >/dev/null 2>&1; then "
           "if [ \"$(uci -q get dhcp.@dnsmasq[0].port)\" = \"0\" ]; then uci -q delete dhcp.@dnsmasq[0].port; uci commit dhcp; fi; "
           "/etc/init.d/dnsmasq restart >/dev/null 2>&1; sleep 2; fi; "
           "nslookup downloads.openwrt.org 127.0.0.1 >/dev/null 2>&1")
    rc, out = ssh_run(cmd, timeout=60)
    log_line(jid, "DNS проверен" + (" — OK.\n" if rc == 0 else " — ВНИМАНИЕ: не резолвит.\n"))
    if out.strip() and rc != 0:
        log_line(jid, out.strip()[-800:] + "\n")
    return rc == 0


def upload_files(jid):
    log_line(jid, f"Репозиторий: {REPO}\n")
    if not (REPO / "scripts").is_dir():
        raise RuntimeError("не найден репозиторий B:\\AI\\OpenWrt")
    c = ssh_connect()
    try:
        try:
            s = c.open_sftp()
        except Exception as e:
            # После sysupgrade пакет openssh-sftp-server теряется (overlay чистый),
            # а без него Dropbear не поднимает SFTP-подсистему.
            log_line(jid, f"SFTP недоступен ({e}) — ставлю openssh-sftp-server...\n")
            c.close()
            ensure_dns(jid)
            rc_pkg, out_pkg = ssh_run("apk update && apk add openssh-sftp-server", timeout=300)
            if out_pkg.strip():
                log_line(jid, out_pkg[-1500:].rstrip() + "\n")
            log_line(jid, f"[код возврата {rc_pkg}]\n")
            if rc_pkg != 0:
                raise RuntimeError("не удалось установить openssh-sftp-server для загрузки файлов")
            c = ssh_connect()
            s = c.open_sftp()
        _, mkout, mkerr = c.exec_command("mkdir -p /root/scripts /etc /etc/amz-servers /tmp /root/scripts/awg-apk")
        out = mkout.read().decode() + mkerr.read().decode()
        if out.strip():
            log_line(jid, out + "\n")
        files = []
        if (REPO / "data").is_dir():
            for f in sorted((REPO / "data").iterdir()):
                if f.is_file():
                    files.append((f, "/etc/" + f.name))
        for f in sorted((REPO / "scripts").glob("*.sh")):
            files.append((f, "/etc/" + f.name if f.name in ("ru-direct.sh", "ru-update.sh", "backup.sh") else "/root/scripts/" + f.name))
        if (REPO / "packages").is_dir():
            for f in sorted((REPO / "packages").glob("*.apk")):
                files.append((f, "/tmp/" + f.name))
                files.append((f, "/root/scripts/awg-apk/" + f.name))
        amz = REPO / "tools" / "amz-switch.sh"
        if amz.is_file():
            files.append((amz, "/root/scripts/amz-switch.sh"))
        for src, dst in files:
            s.put(str(src), dst)
            log_line(jid, f"  {src.name} -> {dst}\n")
        s.close()
        persist = ("touch /etc/sysupgrade.conf; for p in " + " ".join(PERSIST_PATHS) +
                   "; do grep -qxF \"$p\" /etc/sysupgrade.conf || echo \"$p\" >> /etc/sysupgrade.conf; done; true")
        _, prout, prerr = c.exec_command("chmod 755 /etc/ru-direct.sh /etc/ru-update.sh /etc/backup.sh /root/scripts/*.sh 2>/dev/null; " + persist)
        prout.read(); prerr.read()
        log_line(jid, f"\nЗагружено файлов: {len({dst for _, dst in files})}. Права на исполнение выставлены.\n")
        log_line(jid, "Скрипты, профили Amnezia и APK AWG прописаны в /etc/sysupgrade.conf — сохранятся при прошивке с keep settings.\n")
        return 0
    finally:
        c.close()


def action_upload(jid):
    return upload_files(jid)


def ssh_probe(host, timeout=4):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        c.connect(host, username=STATE["user"], password=STATE["password"], timeout=timeout,
                  banner_timeout=timeout, auth_timeout=timeout, look_for_keys=False, allow_agent=False)
        return True
    except Exception:
        return False
    finally:
        try:
            c.close()
        except Exception:
            pass


def wait_for_router(jid, old_host, down_timeout=120, up_timeout=1200):
    start = time.time()
    saw_down = False
    while time.time() - start < down_timeout:
        if not ssh_probe(old_host, 3):
            saw_down = True
            break
        time.sleep(3)
    if not saw_down:
        log_line(jid, f"\nSSH на старом адресе не пропадал {down_timeout} с — проверяю доступность после прошивки...\n")
    hosts = [old_host] + (["192.168.1.1"] if old_host != "192.168.1.1" else [])
    log_line(jid, f"Жду SSH до {up_timeout // 60} мин (адреса: {', '.join(hosts)})...\n")
    deadline = time.time() + up_timeout
    last_log = time.time()
    while time.time() < deadline:
        for h in hosts:
            if ssh_probe(h, 4):
                return h, saw_down
        if time.time() - last_log >= 30:
            last_log = time.time()
            log_line(jid, f"  ...ещё жду ({int(time.time() - start)} с)\n")
        time.sleep(5)
    return None, saw_down


def activate_awg_after_install(jid):
    log_line(jid, "Загружаю модуль AmneziaWG и поднимаю туннель...\n")
    try:
        ssh_run("modprobe amneziawg 2>/dev/null; (/etc/init.d/network restart >/tmp/netrestart.log 2>&1 &); echo ok", timeout=15)
    except Exception as e:
        log_line(jid, f"(перезапуск сети: {e})\n")
    time.sleep(8)
    for _ in range(15):
        try:
            _, out = ssh_run("ifstatus awg 2>/dev/null | grep -q amneziawg && echo ready || echo wait", timeout=10)
            if "ready" in out:
                break
        except Exception:
            pass
        time.sleep(2)
    try:
        _, out = ssh_run("ifup awg; sleep 8; awg show awg 2>/dev/null | grep -E 'latest handshake|transfer'", timeout=40)
        if out.strip():
            log_line(jid, out.strip() + "\n")
        if "latest handshake" in out:
            log_line(jid, "Туннель AmneziaWG поднят автоматически.\n")
            return True
        log_line(jid, "AmneziaWG установлен, но handshake не появился — проверьте туннель на шаге 2; при необходимости выполните reboot.\n")
    except Exception as e:
        log_line(jid, f"AmneziaWG установлен, но автоматически поднять туннель не удалось ({e}); выполните reboot.\n")
    return False


def install_vpn_auto(jid, client):
    if client == "none":
        log_line(jid, "VPN не выбран — VPN-пакеты не ставятся.\n")
        return True
    entry = VPN_BY_ID.get(client)
    if not entry:
        log_line(jid, f"Неизвестный VPN-клиент: {client}\n")
        return False
    if client == "awg":
        cmd = "for i in 1 2 3 4 5 6; do sh /root/scripts/install.sh awg && exit 0; sleep 5; done; exit 1"
        log_line(jid, f"$ {cmd}\n\n")
        rc = ssh_stream(cmd, jid, timeout=600)
        log_line(jid, f"\n[код возврата {rc}]\n")
        if rc == 0:
            log_line(jid, "AmneziaWG установлен автоматически.\n")
            activate_awg_after_install(jid)
        else:
            log_line(jid, "Не удалось автоматически установить AmneziaWG (нет подходящих APK или WAN). Установите на шаге 2 после проверки.\n")
        return rc == 0
    pkgs = " ".join(shlex.quote(p) for p in entry["packages"])
    cmd = "i=0; while [ $i -lt 8 ]; do apk update && apk add " + pkgs + " && exit 0; i=$((i+1)); sleep 5; done; exit 1"
    log_line(jid, f"$ {cmd}\n\n")
    rc = ssh_stream(cmd, jid, timeout=1200)
    log_line(jid, f"\n[код возврата {rc}]\n")
    if rc == 0:
        log_line(jid, f"{entry['name']} установлен автоматически. Настройте подключение вручную — инструкция в карточке VPN.\n")
    else:
        log_line(jid, f"Не удалось автоматически установить {entry['name']} (проверьте WAN). Повторите установку на шаге 2.\n")
    return rc == 0


def finish_post_flash(jid):
    log_line(jid, "\n== После прошивки: проверяю DNS...\n")
    ensure_dns(jid)
    log_line(jid, "\n== После прошивки: заново загружаю набор скриптов...\n")
    upload_files(jid)
    log_line(jid, "\n== После прошивки: применяю правила RU-direct...\n")
    rc_rd = ssh_stream("sh /etc/ru-direct.sh apply", jid, timeout=180)
    log_line(jid, f"\n[код возврата {rc_rd}]\n")
    log_line(jid, "\n== После прошивки: ставлю выбранный VPN-клиент...\n")
    ok = install_vpn_auto(jid, STATE.get("vpn_client") or "none")
    apps_ok = restore_apps_after_flash(jid)
    restore_bot_after_flash(jid)
    with LOCK:
        STATE["post_flash_pending"] = False
        STATE["pre_flash_apps"] = []
    save_saved()
    try:
        refresh_state()
    except Exception as e:
        log_line(jid, f"[состояние] не обновлено: {e}\n")
    return 0 if (ok and apps_ok) else 1


def action_post_flash(jid):
    return finish_post_flash(jid)


def action_restore_apps(jid, apps):
    return 0 if restore_apps_after_flash(jid, apps) else 1


def action_flash(jid, p):
    if not p.get("confirm"):
        raise RuntimeError("прошивка не подтверждена")
    vpn = str(STATE.get("vpn_client") or "")
    if not vpn:
        raise RuntimeError("сначала выберите VPN-клиент на шаге 2")
    name = os.path.basename(str(p.get("firmware") or ""))
    # приоритет — уже скачанная на роутер прошивка из /tmp (проверена fw-update.sh)
    rc, remote_fw_out = ssh_run("ls -t /tmp/openwrt-*-sysupgrade.bin 2>/dev/null | head -n1")
    remote_fw = remote_fw_out.strip().splitlines()[-1].strip() if remote_fw_out.strip() else ""
    if remote_fw and (not name or os.path.basename(remote_fw) == name):
        name = os.path.basename(remote_fw)
        log_line(jid, f"Прошивка с роутера: {remote_fw}\n(скачана fw-update.sh, SHA-256 сверен при скачивании)\n")
    else:
        local = REPO / "firmware" / name
        if not name.endswith(".bin") or "sysupgrade" not in name or not local.is_file():
            raise RuntimeError("не найдена прошивка: ни в /tmp на роутере, ни в firmware/")
        sha = hashlib.sha256(local.read_bytes()).hexdigest()
        log_line(jid, f"Прошивка: {name}\nSHA-256: {sha}\n")
        c = ssh_connect()
        try:
            s = c.open_sftp()
            log_line(jid, "Заливаю прошивку в /tmp/ ...\n")
            s.put(str(local), "/tmp/" + name)
            s.close()
        finally:
            c.close()
        sha_out = ssh_run(f"sha256sum /tmp/{shlex.quote(name)}")[1].split()[0]
        if sha_out != sha:
            raise RuntimeError(f"SHA-256 на роутере не совпал: {sha_out}")
        log_line(jid, "SHA-256 на роутере совпал.\n")

    log_line(jid, "\n== Перед прошивкой: загружаю набор скриптов и прописываю его в /etc/sysupgrade.conf...\n")
    upload_files(jid)
    if vpn == "awg":
        m = re.match(r"openwrt-([^-]+)-", name)
        rel = m.group(1) if m else (STATE.get("info", {}).get("release") or "")
        cmd = (
            "mkdir -p /root/scripts/awg-apk; "
            "for p in kmod-amneziawg amneziawg-tools luci-proto-amneziawg luci-i18n-amneziawg-ru; do "
            f"f=$(ls /tmp/${{p}}_v{rel}_*.apk 2>/dev/null | head -n1); "
            'if [ -n "$f" ]; then cp "$f" /root/scripts/awg-apk/; else echo "MISSING:$p"; fi; done; '
            "ls /root/scripts/awg-apk/ 2>/dev/null | tr '\\n' ' '; echo"
        )
        rc, out = ssh_run(cmd, timeout=60)
        log_line(jid, "APK AWG для новой прошивки (сохранены в /root/scripts/awg-apk): " + out.strip() + "\n")
        if "MISSING:" in out:
            log_line(jid, "ВНИМАНИЕ: не все APK AWG для версии " + rel + " найдены в /tmp — после прошивки AWG может не установиться автоматически; скачайте обновление и повторите.\n")
    pre_uptime = 0
    try:
        pre_uptime = int((ssh_run("cut -d. -f1 /proc/uptime", timeout=15)[1] or "0").strip() or 0)
    except Exception:
        pass
    backup = ssh_run("test -f /etc/backup.sh && sh /etc/backup.sh || true", timeout=60)
    log_line(jid, backup[1] + "\n")
    old_host = STATE["host"]
    try:
        refresh_state()
    except Exception as e:
        log_line(jid, f"[список приложений] не обновлён: {e}\n")
    planned = [a for a in APP_RESTORE_ORDER if STATE.get("installed", {}).get(a)]
    log_line(jid, "Приложения до прошивки (будут восстановлены): " + (", ".join(planned) if planned else "нет") + "\n")
    log_line(jid, "Запускаю sysupgrade -k ... Не выключайте питание роутера!\n\n")
    with LOCK:
        STATE["post_flash_pending"] = True
        STATE["pre_flash_apps"] = planned
    save_saved()
    su_started = False
    try:
        rc_su, out_su = ssh_run(f"sysupgrade -k /tmp/{shlex.quote(name)}", timeout=30)
        if out_su.strip():
            log_line(jid, out_su + "\n")
        # sysupgrade штатно закрывает сессии: в выводе Commencing upgrade / Closing all
        # shell sessions, а код возврата может быть 246/255 из-за обрыва SSH.
        su_started = ("Commencing upgrade" in out_su) or ("Closing all shell sessions" in out_su)
        if rc_su != 0 and not su_started:
            with LOCK:
                STATE["post_flash_pending"] = False
            save_saved()
            raise RuntimeError(f"sysupgrade не запущен (код возврата {rc_su}) — прошивка не выполнялась")
        if rc_su != 0:
            log_line(jid, "\n(SSH-сессия закрыта штатно при sysupgrade — жду перезагрузку роутера.)\n")
    except RuntimeError:
        raise
    except Exception as e:
        # Обрыв SSH во время sysupgrade — ожидаемое поведение, прошивка уже пошла.
        su_started = True
        log_line(jid, f"Соединение оборвалось ({e}) — роутер перезагружается.\n")
    with LOCK:
        STATE["connected"] = False
    log_line(jid, "\nЖду перезагрузку роутера (обычно 1–3 минуты)...\n")
    new_host, saw_down = wait_for_router(jid, old_host)
    if not new_host:
        log_line(jid, "\nРоутер не стал доступен по SSH за отведённое время.\n"
                      "Если адрес изменился (например, 192.168.1.1) или сбросился пароль — подключитесь на шаге 1 с новым адресом/паролем:\n"
                      "после подключения мастер сам загрузит набор скриптов и установит выбранный VPN.\n")
        return 1
    if new_host != old_host:
        log_line(jid, f"Роутер доступен по новому адресу: {new_host}\n")
    with LOCK:
        STATE["host"] = new_host
        STATE["connected"] = True
    save_saved()
    try:
        post_uptime = int((ssh_run("cut -d. -f1 /proc/uptime", timeout=15)[1] or "0").strip() or 0)
        if pre_uptime > 120 and post_uptime >= pre_uptime:
            log_line(jid, f"ВНИМАНИЕ: uptime не сбросился (было {pre_uptime} с, стало {post_uptime} с) — возможно, sysupgrade не выполнился. Проверьте версию прошивки.\n")
    except Exception:
        pass
    if not saw_down:
        log_line(jid, "SSH старого адреса не пропадал — перезагрузка могла быть очень быстрой.\n")
    return finish_post_flash(jid)


AWG_REMOVE = {"title": "AmneziaWG", "stop": "ifdown awg 2>/dev/null",
              "pkgs": ["kmod-amneziawg", "amneziawg-tools", "luci-proto-amneziawg", "luci-i18n-amneziawg-ru"],
              "note": "Конфиг network.awg и профили /etc/amz-servers сохранены. Для возврата VPN установите пакеты заново и перезагрузите роутер."}

APP_REMOVE = {
    "awg": AWG_REMOVE,
    "transmission": {"title": "Transmission", "stop": "[ -x /etc/init.d/transmission ] && /etc/init.d/transmission stop; [ -x /etc/init.d/transmission ] && /etc/init.d/transmission disable",
                     "pkgs": ["transmission-daemon", "transmission-web", "transmission-remote", "luci-app-transmission"],
                     "note": "Данные торрентов на USB и /etc/config/transmission сохранены; USB-драйверы не тронуты."},
    "minidlna": {"title": "miniDLNA", "stop": "[ -x /etc/init.d/minidlna ] && /etc/init.d/minidlna stop; [ -x /etc/init.d/minidlna ] && /etc/init.d/minidlna disable",
                 "pkgs": ["minidlna", "luci-app-minidlna"],
                 "note": "База и медиафайлы на USB (/mnt/sda1/minidlna, /mnt/sda1/media) сохранены."},
    "samba": {"title": "Samba", "stop": "[ -x /etc/init.d/samba4 ] && /etc/init.d/samba4 stop; [ -x /etc/init.d/samba4 ] && /etc/init.d/samba4 disable",
              "pkgs": ["samba4-server", "luci-app-samba4", "luci-i18n-samba4-ru"],
              "note": "Общие папки (/etc/config/samba4) и данные на USB сохранены."},
    "sftp": {"title": "SFTP-сервер", "stop": "",
             "pkgs": ["openssh-sftp-server"], "note": "Доступ по SSH остаётся; пропадёт только передача файлов по SFTP."},
    "vnstat": {"title": "vnStat", "stop": "[ -x /etc/init.d/vnstat ] && /etc/init.d/vnstat stop; [ -x /etc/init.d/vnstat ] && /etc/init.d/vnstat disable; [ -x /etc/init.d/vnstatd ] && /etc/init.d/vnstatd stop",
               "pkgs": ["vnstat2", "luci-app-vnstat2", "luci-i18n-vnstat2-ru"],
               "note": "Накопленная статистика в /var/lib/vnstat не удаляется."},
    "tailscale": {"title": "Tailscale", "stop": "[ -x /etc/init.d/tailscale ] && /etc/init.d/tailscale stop; [ -x /etc/init.d/tailscale ] && /etc/init.d/tailscale disable",
                  "pkgs": ["tailscale"], "note": "Состояние узла и настройки сохранены; узел перестанет быть в сети Tailscale."},
    "adguard": {"title": "AdGuard Home", "stop": "for s in AdGuardHome adguardhome; do [ -x /etc/init.d/$s ] && /etc/init.d/$s stop && /etc/init.d/$s disable; done; true",
                "pkgs": ["adguardhome"],
                "note": "Настройки AGH в /etc/AdGuardHome сохранены. Если порт 53 освободился, проверьте DNS: sh /root/scripts/dns-survival.sh on."},
    "web": {"title": "Веб-стек (nginx+PHP+MariaDB)",
            "stop": "for s in nginx php8-fpm mysqld; do [ -x /etc/init.d/$s ] && /etc/init.d/$s stop; done; [ -x /etc/init.d/nginx ] && /etc/init.d/nginx disable; true",
            "pkgs": ["nginx-full", "php8", "php8-cli", "php8-fpm", "php8-mod-mysqli", "php8-mod-pdo", "php8-mod-pdo-mysql",
                     "php8-mod-curl", "php8-mod-mbstring", "php8-mod-gd", "php8-mod-ctype", "php8-mod-filter",
                     "php8-mod-dom", "php8-mod-simplexml", "php8-mod-session", "php8-mod-iconv", "php8-mod-opcache",
                     "mariadb-server", "mariadb-server-extra", "mariadb-client"],
            "note": "Конфиги и база данных MariaDB на USB сохранены."},
}

VPN_REMOVE = {
    "none": None,
    "awg": AWG_REMOVE,
    "wireguard": {"title": "WireGuard", "stop": "wg show interfaces 2>/dev/null | tr ' ' '\\n' | while read i; do [ -n \"$i\" ] && ifdown \"$i\" 2>/dev/null; done; true",
                  "pkgs": ["kmod-wireguard", "wireguard-tools", "luci-proto-wireguard", "rpcd-mod-wireguard"],
                  "note": "UCI-интерфейсы и ключи в /etc/config/network сохранены."},
    "openvpn": {"title": "OpenVPN", "stop": "[ -x /etc/init.d/openvpn ] && /etc/init.d/openvpn stop; [ -x /etc/init.d/openvpn ] && /etc/init.d/openvpn disable; true",
                "pkgs": ["openvpn-openssl", "luci-app-openvpn", "luci-i18n-openvpn-ru"],
                "note": "Конфиги /etc/openvpn и /etc/config/openvpn сохранены."},
    "singbox": {"title": "sing-box", "stop": "[ -x /etc/init.d/sing-box ] && /etc/init.d/sing-box stop; [ -x /etc/init.d/sing-box ] && /etc/init.d/sing-box disable; true",
                "pkgs": ["sing-box"], "note": "Конфиг /etc/sing-box/config.json сохранён."},
    "xray": {"title": "Xray-core", "stop": "[ -x /etc/init.d/xray ] && /etc/init.d/xray stop; [ -x /etc/init.d/xray ] && /etc/init.d/xray disable; true",
             "pkgs": ["xray-core", "v2ray-geoip", "v2ray-geosite"], "note": "Конфиг /usr/share/xray/config.json сохранён."},
    "openconnect": {"title": "OpenConnect", "stop": "for i in $(uci -q show network | grep \"proto='openconnect'\" | cut -d. -f2); do ifdown \"$i\" 2>/dev/null; done; true",
                    "pkgs": ["openconnect", "luci-proto-openconnect"], "note": "Настройки интерфейсов сохранены."},
    "strongswan": {"title": "StrongSwan", "stop": "[ -x /etc/init.d/strongswan ] && /etc/init.d/strongswan stop; [ -x /etc/init.d/strongswan ] && /etc/init.d/strongswan disable; true",
                   "pkgs": ["strongswan-default", "luci-app-strongswan-swanctl", "luci-i18n-strongswan-swanctl-ru"],
                   "note": "Конфиги /etc/swanctl сохранены."},
    "zerotier": {"title": "ZeroTier", "stop": "[ -x /etc/init.d/zerotier ] && /etc/init.d/zerotier stop; [ -x /etc/init.d/zerotier ] && /etc/init.d/zerotier disable; true",
                 "pkgs": ["zerotier"], "note": "Настройки и identity сохранены."},
}

def iface_toggle_cmd(proto, on):
    val = "1" if on else "0"
    act = "ifup" if on else "ifdown"
    sel = f'uci -q show network | grep "proto=\'{proto}\'" | cut -d. -f2'
    return (f'for i in $({sel}); do uci -q set "network.$i.auto={val}"; done; uci commit network; '
            f'rc=0; for i in $({sel}); do {act} "$i" || rc=1; done; exit $rc')


APP_CTRL = {
    "transmission": {"title": "Transmission",
                     "start": "/etc/init.d/transmission enable; /etc/init.d/transmission start",
                     "stop": "/etc/init.d/transmission stop; /etc/init.d/transmission disable"},
    "minidlna": {"title": "miniDLNA",
                 "start": "/etc/init.d/minidlna enable; /etc/init.d/minidlna start",
                 "stop": "/etc/init.d/minidlna stop; /etc/init.d/minidlna disable"},
    "samba": {"title": "Samba",
              "start": "/etc/init.d/samba4 enable; /etc/init.d/samba4 start",
              "stop": "/etc/init.d/samba4 stop; /etc/init.d/samba4 disable"},
    "vnstat": {"title": "vnStat",
               "start": "/etc/init.d/vnstat enable; /etc/init.d/vnstat start",
               "stop": "/etc/init.d/vnstat stop; /etc/init.d/vnstat disable"},
    "tailscale": {"title": "Tailscale",
                  "start": "/etc/init.d/tailscale enable; /etc/init.d/tailscale start",
                  "stop": "/etc/init.d/tailscale stop; /etc/init.d/tailscale disable"},
    "adguard": {"title": "AdGuard Home",
                "start": "/etc/init.d/adguardhome enable; /etc/init.d/adguardhome start",
                "stop": "/etc/init.d/adguardhome stop; /etc/init.d/adguardhome disable"},
    "web": {"title": "Веб-стек (nginx+PHP+MariaDB)",
            "start": "rc=0; for s in mysqld php8-fpm nginx; do if [ -x /etc/init.d/$s ]; then /etc/init.d/$s enable >/dev/null 2>&1; if ! /etc/init.d/$s start >/dev/null 2>&1; then /etc/init.d/$s status >/dev/null 2>&1 || rc=1; fi; fi; done; exit $rc",
            "stop": "rc=0; for s in nginx php8-fpm mysqld; do if [ -x /etc/init.d/$s ]; then /etc/init.d/$s stop && /etc/init.d/$s disable || rc=1; fi; done; exit $rc"},
}

APP_CTRL["bot"] = {"title": "Telegram-помощник (бот)",
                   "start": "/etc/init.d/station-bot enable; /etc/init.d/station-bot start",
                   "stop": "/etc/init.d/station-bot stop; /etc/init.d/station-bot disable"}
APP_SETS = {
    "sftp": "sftp", "transmission": "torrents", "minidlna": "dlna", "samba": "samba",
    "vnstat": "vnstat", "tailscale": "tailscale", "web": "web", "adguard": "adguard",
}
APP_RESTORE_ORDER = ["sftp", "transmission", "minidlna", "samba", "vnstat", "tailscale", "web", "adguard"]
BATCH_APPS = ["awg", "transmission", "minidlna", "samba", "sftp", "vnstat", "tailscale", "adguard", "web", "bot"]
BATCH_TITLES = {"install": "установка", "on": "включение", "off": "отключение",
                "remove": "удаление", "check": "проверка обновлений", "update": "обновление"}


def restore_apps_after_flash(jid, apps=None):
    src = apps if apps is not None else (STATE.get("pre_flash_apps") or [])
    apps = [a for a in APP_RESTORE_ORDER if a in src]
    if not apps:
        log_line(jid, "Ранее установленных приложений нет — восстанавливать нечего.\n")
        return True
    log_line(jid, "\n== После прошивки: восстанавливаю приложения: " + ", ".join(apps) + "...\n")
    try:
        refresh_state()
    except Exception as e:
        log_line(jid, f"(состояние: {e})\n")
    failed = []
    for app in apps:
        was_installed = bool(STATE.get("installed", {}).get(app))
        if not was_installed:
            s = APP_SETS[app]
            log_line(jid, f"\n-- {app}: установка набора {s} --\n")
            cmd = f"for i in 1 2 3 4 5 6; do sh /root/scripts/install.sh {shlex.quote(s)} && exit 0; sleep 5; done; exit 1"
            rc = ssh_stream(cmd, jid, timeout=1800)
            log_line(jid, f"\n[код возврата {rc}]\n")
            if rc != 0:
                failed.append(app)
                log_line(jid, f"Не удалось установить {app}.\n")
                continue
        if app == "adguard":
            log_line(jid, "\n-- adguard: переключаю DNS на AdGuard Home и запускаю --\n")
            cmd = ("sh /root/scripts/dns-aguard.sh on; /etc/init.d/adguardhome enable; /etc/init.d/adguardhome start; sleep 4; "
                   "if nslookup ya.ru 127.0.0.1 >/dev/null 2>&1; then echo ADG_DNS_OK; else echo ADG_DNS_FAIL; "
                   "sh /root/scripts/dns-survival.sh on; exit 1; fi")
            rc = ssh_stream(cmd, jid, timeout=240)
            log_line(jid, f"\n[код возврата {rc}]\n")
            if rc != 0:
                failed.append(app)
        elif app in APP_CTRL:
            log_line(jid, f"\n-- {app}: включаю сервис --\n")
            rc = ssh_stream(APP_CTRL[app]["start"], jid, timeout=240)
            log_line(jid, f"\n[код возврата {rc}]\n")
            if rc != 0:
                try:
                    refresh_state()
                except Exception:
                    pass
                if not STATE.get("running", {}).get(app):
                    failed.append(app)
                else:
                    log_line(jid, f"{app} уже работает (код {rc} не критичен).\n")
        try:
            refresh_state()
        except Exception:
            pass
    try:
        refresh_state()
    except Exception:
        pass
    if failed:
        log_line(jid, "\nНе восстановлены полностью: " + ", ".join(failed) + ". Поставьте их вручную на шаге 6.\n")
        return False
    log_line(jid, "\nВсе ранее установленные приложения восстановлены: " + ", ".join(apps) + ".\n")
    return True


VPN_CTRL = {
    "awg": {"title": "AmneziaWG",
            "start": "uci -q set network.awg.auto=1; uci commit network; ifup awg",
            "stop": "uci -q set network.awg.auto=0; uci commit network; ifdown awg"},
    "wireguard": {"title": "WireGuard", "start": iface_toggle_cmd("wireguard", True), "stop": iface_toggle_cmd("wireguard", False)},
    "openvpn": {"title": "OpenVPN",
                "start": "/etc/init.d/openvpn enable; /etc/init.d/openvpn start",
                "stop": "/etc/init.d/openvpn stop; /etc/init.d/openvpn disable"},
    "singbox": {"title": "sing-box",
                "start": "/etc/init.d/sing-box enable; /etc/init.d/sing-box start",
                "stop": "/etc/init.d/sing-box stop; /etc/init.d/sing-box disable"},
    "xray": {"title": "Xray-core",
             "start": "/etc/init.d/xray enable; /etc/init.d/xray start",
             "stop": "/etc/init.d/xray stop; /etc/init.d/xray disable"},
    "openconnect": {"title": "OpenConnect", "start": iface_toggle_cmd("openconnect", True), "stop": iface_toggle_cmd("openconnect", False)},
    "strongswan": {"title": "StrongSwan",
                   "start": "/etc/init.d/strongswan enable; /etc/init.d/strongswan start",
                   "stop": "/etc/init.d/strongswan stop; /etc/init.d/strongswan disable"},
    "zerotier": {"title": "ZeroTier",
                 "start": "/etc/init.d/zerotier enable; /etc/init.d/zerotier start",
                 "stop": "/etc/init.d/zerotier stop; /etc/init.d/zerotier disable"},
}

AWG_PKG_PREFIXES = ["kmod-amneziawg", "amneziawg-tools", "luci-proto-amneziawg", "luci-i18n-amneziawg-ru"]


def remote_awg_packages():
    cmd = ("for p in " + " ".join(AWG_PKG_PREFIXES) + "; do ls /tmp/${p}_*.apk 2>/dev/null | head -n1; done")
    rc, out = ssh_run(cmd, timeout=30)
    return [os.path.basename(x.strip()) for x in out.splitlines() if x.strip().endswith(".apk")]


def awg_name_check(name, info):
    arch, target, rel = info.get("arch") or "", (info.get("target") or "").replace("/", "_"), info.get("release") or ""
    if arch and ("_" + arch + "_") not in name:
        return False, f"архитектура не {arch}"
    if target and target not in name:
        return False, f"цель не {target}"
    if rel and ("_v" + rel + "_") not in name:
        return False, f"версия не v{rel}"
    return True, ""


def action_remove(jid, spec, clear_vpn_check=False):
    log_line(jid, f"Удаление: {spec['title']}\n")
    pkgs = spec["pkgs"]
    cmd = "for p in " + " ".join(shlex.quote(p) for p in pkgs) + "; do apk info -e \"$p\" >/dev/null 2>&1 && echo \"$p\"; done"
    rc, out = ssh_run(cmd, timeout=30)
    installed = [x.strip() for x in out.splitlines() if x.strip()]
    if not installed:
        log_line(jid, "Пакеты не установлены — удалять нечего.\n")
        if clear_vpn_check:
            with LOCK:
                STATE["vpn_check"] = {}
        return 0
    stop = spec.get("stop") or ""
    full = ((stop + "; ") if stop else "") + "apk del " + " ".join(shlex.quote(p) for p in installed)
    log_line(jid, f"Будут удалены: {', '.join(installed)}\n$ {full}\n\n")
    rc = ssh_stream(full, jid, timeout=600)
    log_line(jid, f"\n\n[код возврата {rc}]\n")
    if rc == 0:
        log_line(jid, "Удалено.\n" + (spec.get("note") or "") + "\n")
    if clear_vpn_check:
        with LOCK:
            STATE["vpn_check"] = {}
    return rc


def action_toggle(jid, spec, on):
    verb = "Включение" if on else "Отключение"
    cmd = spec["start"] if on else spec["stop"]
    log_line(jid, f"{verb}: {spec['title']}\n$ {cmd}\n\n")
    rc = ssh_stream(cmd, jid, timeout=180)
    log_line(jid, f"\n\n[код возврата {rc}]\n")
    if rc == 0:
        log_line(jid, "Включено.\n" if on else "Отключено (сервис остановлен, автозапуск снят).\n")
        time.sleep(2)  # дать netifd/сервису поднять или погасить интерфейс до refresh_state()
    return rc


def app_title(app):
    if app == "bot":
        return "Telegram-помощник (бот)"
    return (APP_REMOVE.get(app) or {}).get("title") or app


def action_apps_batch(jid, op, apps):
    log_line(jid, "Выбрано: " + ", ".join(app_title(a) for a in apps) + "\n")
    try:
        refresh_state()
    except Exception as e:
        log_line(jid, f"[состояние] {e}\n")
    failed = []
    if op == "install":
        for app in apps:
            if STATE.get("installed", {}).get(app):
                log_line(jid, f"\n{app_title(app)}: уже установлено — пропуск.\n")
                continue
            if app == "bot":
                log_line(jid, f"\n== Установка: {app_title(app)} ==\n")
                if action_bot_install(jid) != 0:
                    failed.append(app)
                continue
            s = "awg" if app == "awg" else APP_SETS.get(app)
            if not s:
                log_line(jid, f"\n{app_title(app)}: нет набора установки.\n")
                failed.append(app)
                continue
            log_line(jid, f"\n== Установка: {app_title(app)} (набор {s}) ==\n")
            rc = ssh_stream("sh /root/scripts/install.sh " + shlex.quote(s), jid, timeout=1800)
            log_line(jid, f"\n[код возврата {rc}]\n")
            if rc != 0:
                failed.append(app)
            try:
                refresh_state()
            except Exception:
                pass
    elif op in ("on", "off"):
        on = op == "on"
        for app in apps:
            title = app_title(app)
            spec = VPN_CTRL.get("awg") if app == "awg" else APP_CTRL.get(app)
            if app == "sftp" or not spec:
                log_line(jid, f"\n{title}: включение/отключение не поддерживается.\n")
                continue
            if not STATE.get("installed", {}).get(app):
                log_line(jid, f"\n{title}: не установлено — пропуск.\n")
                continue
            run = bool(STATE.get("running", {}).get(app))
            if on == run:
                log_line(jid, f"\n{title}: уже {'включено' if on else 'выключено'} — пропуск.\n")
                continue
            cmd = spec["start"] if on else spec["stop"]
            log_line(jid, f"\n== {'Включение' if on else 'Отключение'}: {title} ==\n$ {cmd}\n\n")
            rc = ssh_stream(cmd, jid, timeout=240)
            log_line(jid, f"\n[код возврата {rc}]\n")
            time.sleep(1)
            try:
                refresh_state()
            except Exception:
                pass
            if rc != 0 and bool(STATE.get("running", {}).get(app)) == on:
                rc = 0
            if rc != 0:
                failed.append(app)
    elif op == "remove":
        for app in apps:
            if app == "bot":
                if action_bot_remove(jid, False) != 0:
                    failed.append(app)
                continue
            spec = APP_REMOVE.get(app)
            if not spec:
                log_line(jid, f"\n{app_title(app)}: удаление не поддерживается.\n")
                continue
            rc = action_remove(jid, spec, clear_vpn_check=(app == "awg"))
            if rc != 0:
                failed.append(app)
            try:
                refresh_state()
            except Exception:
                pass
    elif op == "check":
        installed_apps = [a for a in apps if STATE.get("installed", {}).get(a)]
        for app in apps:
            if not STATE.get("installed", {}).get(app):
                log_line(jid, f"\n{app_title(app)}: не установлено — проверять нечего.\n")
        if not installed_apps:
            log_line(jid, "\nНечего проверять.\n")
        else:
            log_line(jid, "\nОбновляю индексы пакетов и проверяю новые версии...\n")
            rc, out = ssh_run("apk update >/dev/null 2>&1; apk version 2>/dev/null", timeout=240)
            ups = {}
            for line in out.splitlines():
                if "<" not in line or line.strip().startswith("Installed"):
                    continue
                left, right = line.split("<", 1)
                tok = left.strip().split()[0] if left.strip() else ""
                avail = right.strip().split()[0] if right.strip() else ""
                if tok and avail:
                    ups[tok] = avail
            if rc != 0 and not out.strip():
                log_line(jid, f"[ошибка apk version, код {rc}]\n")
                failed.extend(installed_apps)
            for app in installed_apps:
                title = app_title(app)
                if app == "bot":
                    if action_bot_check(jid) != 0:
                        failed.append(app)
                    continue
                if app == "awg":
                    log_line(jid, f"\n{title}: обновляется вместе с прошивкой (шаг 4), не из фида пакетов.\n")
                    continue
                pkgs = (APP_REMOVE.get(app) or {}).get("pkgs") or []
                found = [(tok, av) for tok, av in ups.items() if any(tok.startswith(p + "-") for p in pkgs)]
                if found:
                    log_line(jid, f"\n{title}: есть обновления ({len(found)}):\n")
                    for tok, av in sorted(found):
                        log_line(jid, f"  {tok} → {av}\n")
                else:
                    log_line(jid, f"\n{title}: новых версий нет.\n")
    elif op == "update":
        pkgs = []
        bot_handled = False
        for app in apps:
            if not STATE.get("installed", {}).get(app):
                log_line(jid, f"\n{app_title(app)}: не установлено — пропуск.\n")
                continue
            if app == "bot":
                log_line(jid, f"\n== Обновление: {app_title(app)} ==\n")
                if action_bot_install(jid) != 0:
                    failed.append(app)
                bot_handled = True
                continue
            if app == "awg":
                log_line(jid, f"\n{app_title(app)}: обновляется вместе с прошивкой (шаг 4).\n")
                continue
            for p in (APP_REMOVE.get(app) or {}).get("pkgs") or []:
                if p not in pkgs:
                    pkgs.append(p)
        if not pkgs:
            if not bot_handled:
                log_line(jid, "\nНечего обновлять.\n")
        else:
            cmd = "for p in " + " ".join(shlex.quote(p) for p in pkgs) + "; do apk info -e \"$p\" >/dev/null 2>&1 && echo \"$p\"; done"
            _, out = ssh_run(cmd, timeout=30)
            inst = [x.strip() for x in out.splitlines() if x.strip()]
            if not inst:
                log_line(jid, "\nУстановленных пакетов для обновления нет.\n")
            else:
                log_line(jid, "\nОбновление пакетов: " + ", ".join(inst) + "\n")
                cmd = "apk update && apk upgrade " + " ".join(shlex.quote(p) for p in inst)
                log_line(jid, f"$ {cmd}\n\n")
                rc = ssh_stream(cmd, jid, timeout=1800)
                log_line(jid, f"\n[код возврата {rc}]\n")
                if rc != 0:
                    failed.append("update")
                else:
                    log_line(jid, "\nПакеты обновлены. Если сервис работал — перезапустите его (Отключить → Включить) или перезагрузите роутер.\n")
    try:
        refresh_state()
    except Exception:
        pass
    if failed:
        log_line(jid, "\nНе выполнено для: " + ", ".join(app_title(a) if a in BATCH_APPS else a for a in failed) + ".\n")
        return 1
    return 0


def action_vpn_check(jid, client):
    entry = VPN_BY_ID.get(client)
    if not entry:
        raise RuntimeError("неизвестный VPN-клиент")
    refresh_state()
    info = STATE["info"]
    checks = []

    def add(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail})
        mark = {"ok": "OK", "warn": "ВНИМАНИЕ", "fail": "ОШИБКА"}[status]
        log_line(jid, f"[{mark}] {name}: {detail}\n")

    if client == "none":
        log_line(jid, "VPN не выбран — мастер не будет скачивать и устанавливать VPN-клиент.\n")
        res = {"client": "none", "ok": True, "checks": [], "checked_at": time.strftime("%H:%M:%S"),
               "summary": "VPN не выбран — устанавливать нечего."}
        with LOCK:
            STATE["vpn_check"] = res
        return 0

    log_line(jid, f"Проверка совместимости: {entry['name']}\n\n")
    rc, out = ssh_run("command -v apk >/dev/null 2>&1 && echo yes || echo no", timeout=20)
    if out.strip() == "yes":
        add("Менеджер пакетов apk", "ok", "найден (OpenWrt 25.12+)")
    else:
        add("Менеджер пакетов apk", "fail", "не найден — мастер рассчитан на OpenWrt 25.12+ с apk")
        log_line(jid, "\nИтог: несовместимо (нужен OpenWrt 25.12+).\n")
        with LOCK:
            STATE["vpn_check"] = {"client": client, "ok": False, "checks": checks,
                                  "checked_at": time.strftime("%H:%M:%S"), "summary": "Несовместимо: нужен OpenWrt 25.12+ с apk."}
        return 1

    if (info.get("distrib") or "").startswith("OpenWrt"):
        add("Прошивка", "ok", info.get("distrib", "OpenWrt"))
    else:
        add("Прошивка", "fail", f"не OpenWrt: {info.get('distrib') or 'неизвестно'}")

    try:
        free_kb = int(info.get("overlay_free_kb") or 0)
        need_mb = 160 if client == "strongswan" else 30
        if free_kb >= need_mb * 1024:
            add("Место на /overlay", "ok", f"{free_kb // 1024} МБ свободно")
        elif free_kb >= 15 * 1024:
            add("Место на /overlay", "warn", f"{free_kb // 1024} МБ свободно — рекомендуется ≥ {need_mb} МБ")
        else:
            add("Место на /overlay", "fail", f"{free_kb // 1024} МБ — недостаточно (нужно ≥ {need_mb} МБ)")
    except Exception:
        add("Место на /overlay", "warn", "не удалось определить свободное место")

    # уже установленные другие VPN
    other = [v["name"] for v in VPN_CLIENTS if v["id"] not in ("none", client) and v["flag"] and STATE["installed"].get(v["flag"])]
    if other:
        add("Другие VPN", "warn", "уже установлены: " + ", ".join(other) + " — не включайте два туннеля одновременно")

    if client == "awg":
        if STATE["installed"].get("awg"):
            add("AmneziaWG", "ok", "уже установлен (утилита awg найдена) — переустанавливать не нужно")
        else:
            files = remote_awg_packages()
            missing = [p for p in AWG_PKG_PREFIXES if not any(f.startswith(p + "_") for f in files)]
            if not missing:
                bad = []
                for f in files:
                    okn, why = awg_name_check(f, info)
                    if not okn:
                        bad.append(f"{f}: {why}")
                if bad:
                    add("Пакеты AmneziaWG", "fail", "не совпадают с прошивкой/архитектурой: " + "; ".join(bad))
                else:
                    add("Пакеты AmneziaWG", "ok", "в /tmp найдены все 4 файла: " + ", ".join(files))
            else:
                local = sorted((REPO / "packages").glob("*.apk")) if (REPO / "packages").is_dir() else []
                local_ok = len(local) >= 4
                details = []
                for p in AWG_PKG_PREFIXES:
                    m = [f for f in local if f.name.startswith(p + "_") and f.name.endswith(".apk")]
                    if not m:
                        local_ok = False; details.append(p + " отсутствует"); continue
                    okn, why = awg_name_check(m[0].name, info)
                    if not okn:
                        local_ok = False; details.append(f"{m[0].name}: {why}")
                if local_ok:
                    add("Пакеты AmneziaWG", "warn", "в /tmp ещё не загружены; совместимые пакеты есть в репозитории — мастер зальёт их при установке")
                else:
                    add("Пакеты AmneziaWG", "fail",
                        "нет совместимых пакетов в /tmp и в репозитории: " + ("; ".join(details) or "packages/ не найден") +
                        ". Обновите packages/ под текущую прошивку (fw-update.sh скачивает APK в /tmp) или выберите другой VPN")
    else:
        pkgs = entry["packages"]
        cmd = "apk update >/dev/null 2>&1; for p in " + " ".join(pkgs) + "; do " \
              "if apk info -e \"$p\" >/dev/null 2>&1; then echo \"$p=installed\"; " \
              "elif apk search -x -q \"$p\" >/dev/null 2>&1; then echo \"$p=available\"; " \
              "else echo \"$p=missing\"; fi; done"
        rc, out = ssh_run(cmd, timeout=120)
        states = {}
        for line in out.splitlines():
            if "=" in line:
                k, v = line.split("=", 1); states[k.strip()] = v.strip()
        missing = [p for p in pkgs if states.get(p) == "missing"]
        avail = [p for p in pkgs if states.get(p) in ("available", "installed")]
        if missing:
            add("Пакеты в фиде OpenWrt", "fail", "не найдены: " + ", ".join(missing) + " (проверьте WAN и apk update)")
        elif avail:
            inst = [p for p in pkgs if states.get(p) == "installed"]
            if len(inst) == len(pkgs):
                add("Пакеты в фиде OpenWrt", "ok", "все уже установлены: " + ", ".join(pkgs))
            else:
                add("Пакеты в фиде OpenWrt", "ok", "доступны для установки: " + ", ".join(pkgs))
        if not missing:
            pkgs_str = " ".join(shlex.quote(p) for p in pkgs)
            rc2, out2 = ssh_run(f"apk add --simulate {pkgs_str} 2>&1", timeout=180)
            last = [l for l in out2.splitlines() if l.strip()][-1] if out2.strip() else ""
            if rc2 == 0:
                add("Зависимости и установка", "ok", "apk add --simulate: " + (last or "OK"))
            else:
                tail = " | ".join([l for l in out2.splitlines() if l.strip()][-3:])
                add("Зависимости и установка", "fail", "apk add --simulate: " + (tail or f"код {rc2}"))

    ok = all(c["status"] != "fail" for c in checks)
    warns = [c for c in checks if c["status"] == "warn"]
    if ok and not warns:
        summary = "Совместимо: можно скачивать и устанавливать."
    elif ok:
        summary = "Совместимо с замечаниями: " + "; ".join(c["name"] for c in warns)
    else:
        summary = "Несовместимо: " + "; ".join(c["name"] for c in checks if c["status"] == "fail")
    log_line(jid, f"\nИтог: {summary}\n")
    res = {"client": client, "ok": ok, "checks": checks, "checked_at": time.strftime("%H:%M:%S"), "summary": summary}
    with LOCK:
        STATE["vpn_check"] = res
    return 0 if ok else 1


def action_vpn_install(jid, client):
    entry = VPN_BY_ID.get(client)
    if not entry:
        raise RuntimeError("неизвестный VPN-клиент")
    if client == "none":
        log_line(jid, "VPN не выбран — устанавливать нечего.\n")
        return 0
    with LOCK:
        chk = dict(STATE.get("vpn_check") or {})
    if chk.get("client") != client or not chk.get("ok"):
        raise RuntimeError("сначала выполните проверку совместимости для выбранного VPN-клиента")
    if client == "awg" and STATE["installed"].get("awg"):
        log_line(jid, "AmneziaWG уже установлен — установка не требуется. Настройте туннель вручную (инструкция в карточке).\n")
        return 0
    if client == "awg":
        files = remote_awg_packages()
        missing = [p for p in AWG_PKG_PREFIXES if not any(f.startswith(p + "_") for f in files)]
        if missing:
            rc_p, out_p = ssh_run("ls /root/scripts/awg-apk/*.apk 2>/dev/null | head -n1", timeout=20)
            if not out_p.strip():
                local = sorted((REPO / "packages").glob("*.apk")) if (REPO / "packages").is_dir() else []
                if len(local) < 4:
                    raise RuntimeError("нет пакетов AmneziaWG в /tmp, /root/scripts/awg-apk и в репозитории packages/")
                log_line(jid, "Заливаю пакеты AmneziaWG из репозитория в /tmp и /root/scripts/awg-apk ...\n")
                c = ssh_connect()
                try:
                    s = c.open_sftp()
                    _, mo, me = c.exec_command("mkdir -p /root/scripts/awg-apk")
                    mo.read(); me.read()
                    for f in local:
                        s.put(str(f), "/tmp/" + f.name)
                        s.put(str(f), "/root/scripts/awg-apk/" + f.name)
                        log_line(jid, f"  {f.name} -> /tmp/{f.name}, /root/scripts/awg-apk/{f.name}\n")
                    s.close()
                finally:
                    c.close()
        cmd = "sh /root/scripts/install.sh awg"
        log_line(jid, f"$ {cmd}\n\n")
        rc = ssh_stream(cmd, jid, timeout=600)
        log_line(jid, f"\n\n[код возврата {rc}]\n")
        if rc == 0:
            log_line(jid, "Пакеты AmneziaWG установлены. Перезагрузите роутер (reboot), затем настройте туннель вручную.\n")
        return rc
    pkgs = entry["packages"]
    cmd = "apk update && apk add " + " ".join(shlex.quote(p) for p in pkgs)
    log_line(jid, f"$ {cmd}\n\n")
    rc = ssh_stream(cmd, jid, timeout=1200)
    log_line(jid, f"\n\n[код возврата {rc}]\n")
    if rc == 0:
        log_line(jid, f"Готово: {entry['name']} установлен. Настройте подключение вручную — инструкция в карточке VPN.\n")
    return rc


def bot_assets():
    base = REPO / BOT_DIR
    return {"binary": base / "station-bot", "knowledge": base / "knowledge.json",
            "init": base / "init.d" / "station-bot", "bridge": base / "station-router-bridge.exe"}


def bot_assets_error():
    missing = [str(p.relative_to(REPO)) for p in bot_assets().values() if not p.is_file()]
    return ("в наборе мастера нет файлов Telegram-помощника: " + ", ".join(missing)) if missing else ""


def bot_platform_error(info):
    model = str((info or {}).get("model") or "").lower()
    arch = str((info or {}).get("arch") or "").lower()
    if "mt6000" not in model:
        return "Telegram-помощник поддерживается только на Flint 2 (GL-MT6000); модель: " + (model or "неизвестна")
    if not arch.startswith("aarch64"):
        return "Telegram-помощник требует aarch64; архитектура роутера: " + (arch or "неизвестна")
    return ""


def bot_pc_paths():
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    roaming = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    d = local / "OpenWrtWizard" / "station-bot"
    startup = roaming / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "StationRouterBridge.vbs"
    return d, startup


def _bot_read_json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def bot_pc_existing_config():
    d, startup = bot_pc_paths()
    cfg = d / "bridge_config.json"
    if cfg.is_file():
        return _bot_read_json(cfg)
    if startup.is_file():
        try:
            text = startup.read_text(encoding="mbcs", errors="ignore")
        except Exception:
            text = startup.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'--config\s+"{1,2}([^"]+)"{1,2}', text)
        if m:
            legacy = Path(m.group(1))
            if legacy.is_file():
                return _bot_read_json(legacy)
    return {}


def bot_pc_config(existing, cfg):
    pc = dict(existing or {})
    pc["router_url"] = f"http://{STATE['host']}:{cfg['control_port']}"
    pc["secret"] = cfg["bridge_secret"]
    pc.setdefault("interval_seconds", 2)
    pc.setdefault("timeout_seconds", 5)
    if not str(pc.get("queue_dir") or "").strip():
        pc["queue_dir"] = "B:/AI/Yandex/release-queue"
    if not str(pc.get("hermes_home") or "").strip():
        pc["hermes_home"] = str((Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "hermes").replace("\\", "/"))
    if not str(pc.get("log_path") or "").strip():
        pc["log_path"] = "bridge.log"
    return pc


def bot_vbs_text(exe, cfg):
    return ('Set sh = CreateObject("WScript.Shell")\n'
            'sh.Run """' + str(exe) + '"" --config ""' + str(cfg) + '""", 0, False\n')


def bot_pc_status():
    d, startup = bot_pc_paths()
    exe, cfg = d / "station-router-bridge.exe", d / "bridge_config.json"
    startup_ok = False
    if startup.is_file():
        try:
            text = startup.read_text(encoding="mbcs", errors="ignore")
        except Exception:
            text = startup.read_text(encoding="utf-8", errors="ignore")
        startup_ok = str(exe) in text and str(cfg) in text
    return {"installed": exe.is_file() and cfg.is_file(), "startup": startup_ok, "dir": str(d)}


def parse_allowed_chats(value):
    if isinstance(value, list):
        items = [str(x).strip() for x in value]
    else:
        items = [x for x in re.split(r"[\s,;]+", str(value or "").strip()) if x]
    out = []
    for item in items:
        if not re.fullmatch(r"-?\d{1,20}", item):
            raise RuntimeError("allowed_chats: укажите числовые ID чатов через запятую")
        out.append(int(item))
    return out


def build_bot_config(existing, p):
    cfg = dict(existing or {})
    for k, v in BOT_DEFAULTS.items():
        cfg.setdefault(k, v)
    token = str(p.get("telegram_bot_token") or "").strip()
    if token:
        if any(ch.isspace() for ch in token):
            raise RuntimeError("некорректный telegram_bot_token")
        cfg["telegram_bot_token"] = token
    elif not str(cfg.get("telegram_bot_token") or "").strip():
        raise RuntimeError("укажите telegram_bot_token (или сохраните существующий)")
    key = str(p.get("deepseek_api_key") or "").strip()
    if key:
        if any(ch.isspace() for ch in key):
            raise RuntimeError("некорректный deepseek_api_key")
        cfg["deepseek_api_key"] = key
    elif not str(cfg.get("deepseek_api_key") or "").strip():
        raise RuntimeError("укажите deepseek_api_key (или сохраните существующий)")
    chats_raw = str(p.get("allowed_chats") or "").strip()
    if chats_raw:
        chats = parse_allowed_chats(chats_raw)
        if not chats:
            raise RuntimeError("allowed_chats: укажите хотя бы один ID чата")
        cfg["allowed_chats"] = chats
    elif not isinstance(cfg.get("allowed_chats"), list) or not cfg.get("allowed_chats"):
        raise RuntimeError("укажите allowed_chats — хотя бы один числовой ID чата")
    model = str(p.get("model") or "").strip() or str(cfg.get("model") or "deepseek-flash")
    if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", model):
        raise RuntimeError("некорректное имя модели")
    cfg["model"] = model
    raw_port = p.get("control_port")
    if raw_port not in (None, ""):
        try:
            port = int(str(raw_port).strip())
        except Exception:
            raise RuntimeError("control_port должен быть числом 1024–65535")
    else:
        try:
            port = int(cfg.get("control_port") or 18977)
        except Exception:
            port = 18977
    if not (1024 <= port <= 65535):
        raise RuntimeError("control_port должен быть в диапазоне 1024–65535")
    cfg["control_port"] = port
    secret = str(p.get("bridge_secret") or "").strip()
    if secret:
        if not re.fullmatch(r"\S{8,128}", secret):
            raise RuntimeError("bridge_secret должен быть не короче 8 символов, без пробелов")
        cfg["bridge_secret"] = secret
    elif not str(cfg.get("bridge_secret") or "").strip():
        cfg["bridge_secret"] = secrets.token_urlsafe(32)
    return cfg


def bot_scrub(text, secrets_values=()):
    s = str(text or "")
    for value in secrets_values:
        if value:
            s = s.replace(str(value), "[REDACTED]")
    return re.sub(r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b", "[REDACTED]", s)


def bot_sftp_connect(jid):
    c = ssh_connect()
    try:
        return c, c.open_sftp()
    except Exception as e:
        log_line(jid, f"SFTP недоступен ({e}) — ставлю openssh-sftp-server...\n")
        c.close()
        ensure_dns(jid)
        rc, out = ssh_run("apk update && apk add openssh-sftp-server", timeout=300)
        if out.strip():
            log_line(jid, out[-1500:].rstrip() + "\n")
        log_line(jid, f"[код возврата {rc}]\n")
        if rc != 0:
            raise RuntimeError("не удалось установить openssh-sftp-server для загрузки файлов")
        c = ssh_connect()
        return c, c.open_sftp()


def bot_check_remote(jid, secrets_values=()):
    rc, out = ssh_run(f"/opt/station-bot/station-bot --config /opt/station-bot/config.json --check", timeout=180)
    data = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
                break
            except Exception:
                data = None
    if rc == 0 and isinstance(data, dict) and data.get("ok"):
        bot = data.get("bot")
        username = bot.get("username") if isinstance(bot, dict) else ""
        note = f", бот @{username}" if username else ", но Telegram getMe не ответил — проверьте токен и WAN"
        log_line(jid, f"Проверка --check: OK{note}, версия {data.get('version', '?')}, control {data.get('control', '')}\n")
        return True
    msg = bot_scrub(out.strip(), secrets_values)
    log_line(jid, f"Проверка --check не прошла (код {rc})" + (f": {msg[-500:]}" if msg else "") + "\n")
    return False


def bot_verify_control(jid, cfg):
    try:
        req = urllib.request.Request(f"http://{STATE['host']}:{int(cfg['control_port'])}/api/status",
                                     headers={"X-Bridge-Secret": str(cfg["bridge_secret"])})
        with urllib.request.urlopen(req, timeout=5) as r:
            st = json.loads(r.read().decode("utf-8", "replace"))
        if st.get("ok"):
            log_line(jid, f"Control API /api/status: OK (версия {st.get('version', '?')}, "
                          f"hermes_ready={bool(st.get('hermes_ready'))}, outbox={st.get('outbox', 0)})\n")
            return True
    except Exception as e:
        log_line(jid, "Control API /api/status недоступен: " +
                  bot_scrub(str(e), [cfg.get("bridge_secret")]) + "\n")
    return False


def action_bot_install(jid):
    err = bot_platform_error(STATE.get("info") or {}) or bot_assets_error()
    if err:
        raise RuntimeError(err)
    assets = bot_assets()
    log_line(jid, "Telegram-помощник: установка на роутер (Flint 2, aarch64)...\n")
    out = ""
    c = None
    try:
        c, s = bot_sftp_connect(jid)
        _, so, se = c.exec_command("mkdir -p /opt/station-bot /opt/station-bot/data")
        so.read(); se.read()
        s.put(str(assets["binary"]), "/opt/station-bot/.station-bot.new")
        s.put(str(assets["knowledge"]), "/opt/station-bot/.knowledge.json.new")
        s.put(str(assets["init"]), "/tmp/station-bot.init.new")
        s.close()
        log_line(jid, "  station-bot -> /opt/station-bot/station-bot\n"
                      "  knowledge.json -> /opt/station-bot/knowledge.json\n"
                      "  init.d/station-bot -> /etc/init.d/station-bot\n")
        cmd = (
            "set -e; "
            "chmod 755 /opt/station-bot/.station-bot.new /tmp/station-bot.init.new; "
            "chmod 644 /opt/station-bot/.knowledge.json.new; "
            "mv -f /opt/station-bot/.station-bot.new /opt/station-bot/station-bot; "
            "mv -f /opt/station-bot/.knowledge.json.new /opt/station-bot/knowledge.json; "
            "mv -f /tmp/station-bot.init.new /etc/init.d/station-bot; "
            "chmod 755 /opt/station-bot/station-bot /etc/init.d/station-bot; "
            "mkdir -p /opt/station-bot/data; "
            "if [ -f /opt/station-bot/config.json ]; then chmod 600 /opt/station-bot/config.json; fi; "
            "touch /etc/sysupgrade.conf; "
            "for p in /opt/station-bot /etc/init.d/station-bot; do grep -qxF \"$p\" /etc/sysupgrade.conf || echo \"$p\" >> /etc/sysupgrade.conf; done; "
            "if [ -f /opt/station-bot/config.json ]; then /etc/init.d/station-bot enable; /etc/init.d/station-bot restart; echo BOT_STARTED; "
            "else echo BOT_NO_CONFIG; fi"
        )
        rc, out = ssh_run(cmd, timeout=120)
        if out.strip():
            log_line(jid, out.strip() + "\n")
        log_line(jid, f"[код возврата {rc}]\n")
        if rc != 0:
            return rc
    finally:
        if c:
            c.close()
    time.sleep(2)
    refresh_state()
    if "BOT_NO_CONFIG" in out:
        log_line(jid, "Файлы установлены и прописаны в /etc/sysupgrade.conf. Конфига ещё нет — "
                      "задайте настройки ниже и нажмите «Сохранить настройки и запустить».\n")
        return 0
    if not bot_check_remote(jid):
        return 1
    log_line(jid, "Установка/обновление завершено; существующий config.json сохранён без изменений.\n")
    return 0


def action_bot_check(jid):
    log_line(jid, "Проверка Telegram-помощника...\n")
    rc, out = ssh_run("if [ -f /opt/station-bot/config.json ]; then echo CONFIG_OK; else echo CONFIG_MISSING; fi; "
                      "if pidof station-bot >/dev/null 2>&1; then echo RUNNING; else echo STOPPED; fi")
    if "CONFIG_MISSING" in out:
        log_line(jid, "Конфиг /opt/station-bot/config.json не найден — сначала сохраните настройки.\n")
        return 1
    log_line(jid, "Сервис " + ("запущен. " if "RUNNING" in out else "остановлен. ") + "\n")
    return 0 if bot_check_remote(jid) else 1


def install_pc_bridge(jid, cfg):
    assets = bot_assets()
    d, startup = bot_pc_paths()
    d.mkdir(parents=True, exist_ok=True)
    startup.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/IM", "station-router-bridge.exe", "/F"], capture_output=True, timeout=10)
            time.sleep(0.4)
        except Exception:
            pass
    pc_cfg = bot_pc_config(bot_pc_existing_config(), cfg)
    dst_exe = d / "station-router-bridge.exe"
    shutil.copy2(assets["bridge"], dst_exe)
    cfg_path = d / "bridge_config.json"
    tmp = d / "bridge_config.json.tmp"
    tmp.write_text(json.dumps(pc_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, cfg_path)
    try:
        startup.write_text(bot_vbs_text(dst_exe, cfg_path), encoding="mbcs", newline="\r\n")
    except Exception:
        startup.write_text(bot_vbs_text(dst_exe, cfg_path), encoding="utf-8", newline="\r\n")
    log_line(jid, f"ПК: мост установлен в {d}; bridge_config.json обновлён; Startup VBS: {startup}\n")
    if os.name != "nt":
        return True
    try:
        subprocess.Popen([str(dst_exe), "--config", str(cfg_path)], cwd=str(d),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x08000000, close_fds=True)
        log_line(jid, "ПК: мост перезапущен (lease и очередь черновиков).\n")
        return True
    except Exception as e:
        log_line(jid, "ПК: не удалось запустить мост: " + bot_scrub(str(e), [cfg.get("bridge_secret")]) + "\n")
        return False


def action_bot_config(jid, p):
    err = bot_platform_error(STATE.get("info") or {}) or bot_assets_error()
    if err:
        raise RuntimeError(err)
    assets = bot_assets()
    log_line(jid, "Telegram-помощник: сохранение настроек (секреты не выводятся)...\n")
    existing = {}
    cfg = None
    c = None
    try:
        c, s = bot_sftp_connect(jid)
        try:
            s.stat("/opt/station-bot/config.json")
            present = True
        except IOError:
            present = False
        if present:
            try:
                with s.open("/opt/station-bot/config.json", "rb") as f:
                    existing = json.loads(f.read().decode("utf-8"))
                if not isinstance(existing, dict):
                    raise ValueError
            except Exception:
                raise RuntimeError("существующий config.json повреждён — не перезаписываю; исправьте его вручную")
        cfg = build_bot_config(existing, p)
        data = json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf-8")
        with s.open("/opt/station-bot/.config.json.new", "wb") as f:
            f.write(data)
        with s.open("/opt/station-bot/.knowledge.json.new", "wb") as f:
            f.write(assets["knowledge"].read_bytes())
        s.close()
        cmd = (
            "set -e; chmod 600 /opt/station-bot/.config.json.new; "
            "mv -f /opt/station-bot/.config.json.new /opt/station-bot/config.json; "
            "chmod 600 /opt/station-bot/config.json; "
            "chmod 644 /opt/station-bot/.knowledge.json.new; "
            "mv -f /opt/station-bot/.knowledge.json.new /opt/station-bot/knowledge.json; "
            "/etc/init.d/station-bot enable; /etc/init.d/station-bot restart; echo BOT_STARTED"
        )
        rc, out = ssh_run(cmd, timeout=120)
        if out.strip():
            log_line(jid, out.strip() + "\n")
        log_line(jid, f"[код возврата {rc}]\n")
        if rc != 0:
            return rc
    finally:
        if c:
            c.close()
    time.sleep(2)
    refresh_state()
    secrets_values = [cfg.get("telegram_bot_token"), cfg.get("deepseek_api_key"), cfg.get("bridge_secret")]
    check_ok = bot_check_remote(jid, secrets_values)
    ctrl_ok = bot_verify_control(jid, cfg)
    pc_ok = False
    try:
        pc_ok = install_pc_bridge(jid, cfg)
    except Exception as e:
        log_line(jid, "ПК: ошибка установки моста: " + bot_scrub(str(e), secrets_values) + "\n")
    log_line(jid, "Настройки сохранены; существующий конфиг дополнен без потери секретов.\n")
    return 0 if ((check_ok or ctrl_ok) and pc_ok) else 1


def remove_pc_bridge_files(stop_process=True):
    d, startup = bot_pc_paths()
    removed = []
    if stop_process and os.name == "nt":
        try:
            subprocess.run(["taskkill", "/IM", "station-router-bridge.exe", "/F"], capture_output=True, timeout=10)
            time.sleep(0.4)
        except Exception:
            pass
    if startup.is_file():
        startup.unlink()
        removed.append(str(startup))
    if d.is_dir():
        shutil.rmtree(d, ignore_errors=True)
        removed.append(str(d))
    return removed


def bot_remove_cmd():
    return (
        "rc=0; "
        "if [ -x /etc/init.d/station-bot ]; then /etc/init.d/station-bot stop >/dev/null 2>&1; /etc/init.d/station-bot disable >/dev/null 2>&1; fi; "
        "sleep 1; "
        "for pid in $(pidof station-bot 2>/dev/null); do kill \"$pid\" 2>/dev/null || true; done; sleep 1; "
        "for p in /opt/station-bot /etc/init.d/station-bot; do "
        "if [ -f /etc/sysupgrade.conf ]; then grep -vxF \"$p\" /etc/sysupgrade.conf > /tmp/sysupgrade.conf.tmp || true; mv /tmp/sysupgrade.conf.tmp /etc/sysupgrade.conf; fi; "
        "done; "
        "rm -rf /opt/station-bot; rm -f /etc/init.d/station-bot; "
        "if [ -e /opt/station-bot ] || [ -e /etc/init.d/station-bot ]; then echo REMOVE_FAILED; exit 1; fi; "
        "echo REMOVED_BOT"
    )


def action_bot_remove(jid, remove_pc=False):
    log_line(jid, "Telegram-помощник: удаление с роутера...\n")
    rc, out = ssh_run(bot_remove_cmd(), timeout=60)
    if out.strip():
        log_line(jid, out.strip() + "\n")
    log_line(jid, f"[код возврата {rc}]\n")
    if rc != 0:
        return rc
    if remove_pc:
        removed = remove_pc_bridge_files()
        log_line(jid, "ПК: удалены " + (", ".join(removed) if removed else "файлы моста не найдены") + ".\n")
    else:
        log_line(jid, "ПК: мост и Startup VBS оставлены по выбору пользователя.\n")
    time.sleep(1)
    refresh_state()
    log_line(jid, "Telegram-помощник удалён; остальные приложения роутера не затронуты.\n")
    return 0


def restore_bot_after_flash(jid):
    cmd = ("if [ -x /opt/station-bot/station-bot ] && [ -f /opt/station-bot/config.json ] && [ -x /etc/init.d/station-bot ]; then "
           "/etc/init.d/station-bot enable; /etc/init.d/station-bot start; echo BOT_RESTARTED; fi")
    rc, out = ssh_run(cmd, timeout=120)
    if "BOT_RESTARTED" in out:
        log_line(jid, "Telegram-помощник: сервис включён и запущен после прошивки.\n")
    return True


def parse_iso_ip(value):
    if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", value or ""):
        raise RuntimeError("некорректный IP-адрес")
    if any(int(x) > 255 for x in value.split(".")):
        raise RuntimeError("некорректный IP-адрес")
    return value


def dispatch(action, p):
    if not STATE.get("owner_mode"):
        owner_only = action.startswith("bot_")
        if action == "app_toggle" and str(p.get("app") or "") == "bot":
            owner_only = True
        if action == "apps_batch" and isinstance(p.get("apps"), list) and any(str(a) == "bot" for a in p["apps"]):
            owner_only = True
        if owner_only:
            raise RuntimeError("действие недоступно")
    if action == "apps_batch":
        op = str(p.get("op") or "")
        if op not in BATCH_TITLES:
            raise RuntimeError("неизвестная операция с приложениями")
        raw = p.get("apps")
        if not isinstance(raw, list) or not raw:
            raise RuntimeError("отметьте хотя бы одно приложение")
        apps = list(dict.fromkeys(str(a) for a in raw if str(a) in BATCH_APPS))
        if not apps:
            raise RuntimeError("неизвестные приложения")
        return start_job(f"Приложения: {BATCH_TITLES[op]} ({len(apps)})",
                         lambda jid: action_apps_batch(jid, op, apps))
    if action == "restore_apps":
        apps = p.get("apps")
        if apps is not None:
            if not isinstance(apps, list):
                raise RuntimeError("apps должен быть списком")
            apps = [str(a) for a in apps if str(a) in APP_SETS]
        return start_job("Восстановление приложений", lambda jid: action_restore_apps(jid, apps))
    if action == "remove_app":
        app = str(p.get("app") or "")
        if app not in APP_REMOVE:
            raise RuntimeError("неизвестное приложение")
        spec = APP_REMOVE[app]
        return start_job(f"Удаление: {spec['title']}", lambda jid: action_remove(jid, spec, app == "awg"))
    if action == "app_toggle":
        app = str(p.get("app") or "")
        if app not in APP_CTRL:
            raise RuntimeError("приложение не поддерживает включение/отключение")
        spec = APP_CTRL[app]
        on = p.get("on") in (True, 1, "1", "true", "True", "on")
        return start_job(f"{'Включение' if on else 'Отключение'}: {spec['title']}",
                         lambda jid: action_toggle(jid, spec, on))
    if action == "vpn_toggle":
        client = str(p.get("client") or STATE.get("vpn_client") or "")
        if client == "none" or client not in VPN_CTRL:
            raise RuntimeError("VPN-клиент не поддерживает включение/отключение")
        spec = VPN_CTRL[client]
        on = p.get("on") in (True, 1, "1", "true", "True", "on")
        return start_job(f"{'Включение' if on else 'Отключение'} VPN: {spec['title']}",
                         lambda jid: action_toggle(jid, spec, on))
    if action == "vpn_remove":
        client = str(p.get("client") or STATE.get("vpn_client") or "")
        if client not in VPN_REMOVE or client == "none":
            raise RuntimeError("неизвестный VPN-клиент")
        spec = VPN_REMOVE[client]
        return start_job(f"Удаление VPN: {spec['title']}", lambda jid: action_remove(jid, spec, True))
    if action == "vpn_check":
        client = str(p.get("client") or STATE.get("vpn_client") or "")
        if client not in VPN_BY_ID:
            raise RuntimeError("VPN-клиент не выбран")
        return start_job(f"Проверка совместимости VPN: {VPN_BY_ID[client]['name']}",
                         lambda jid: action_vpn_check(jid, client))
    if action == "vpn_install":
        client = str(p.get("client") or STATE.get("vpn_client") or "")
        if client not in VPN_BY_ID:
            raise RuntimeError("VPN-клиент не выбран")
        return start_job(f"Установка VPN: {VPN_BY_ID[client]['name']}",
                         lambda jid: action_vpn_install(jid, client))
    if action == "upload":
        return start_job("Загрузка набора на роутер", action_upload)
    if action == "fw_check":
        vpn = str(STATE.get("vpn_client") or "")
        if not vpn:
            raise RuntimeError("сначала выберите VPN-клиент на шаге 2 (можно «Без VPN»)")
        return job_cmd("Проверка обновлений прошивки",
                       f"VPN_CLIENT={shlex.quote(vpn)} sh /root/scripts/fw-update.sh check", timeout=180)
    if action == "fw_download":
        vpn = str(STATE.get("vpn_client") or "")
        if not vpn:
            raise RuntimeError("сначала выберите VPN-клиент на шаге 2 (можно «Без VPN»)")
        return job_cmd("Скачивание обновления прошивки",
                       f"VPN_CLIENT={shlex.quote(vpn)} sh /root/scripts/fw-update.sh", timeout=600)
    if action == "flash":
        return start_job("Прошивка роутера (sysupgrade -k)", lambda jid: action_flash(jid, p))
    if action == "setup_lan":
        ip = parse_iso_ip(str(p.get("ip") or ""))
        return job_cmd(f"Смена LAN на {ip}", f"sh /root/scripts/setup-lan.sh {shlex.quote(ip)}", timeout=120, disconnect_ok=True)
    if action == "setup_wifi":
        ssid2, pass2 = str(p.get("ssid2") or "").strip(), str(p.get("pass2") or "")
        ssid5, pass5 = str(p.get("ssid5") or "").strip(), str(p.get("pass5") or "")
        if not ssid2 or not ssid5:
            raise RuntimeError("укажите SSID обоих диапазонов")
        if len(pass2) < 8 or len(pass5) < 8:
            raise RuntimeError("пароль Wi-Fi должен быть не короче 8 символов")
        cmd = "sh /root/scripts/setup-wifi.sh " + cmd_quote([ssid2, pass2, ssid5, pass5])
        return job_cmd("Настройка Wi-Fi", cmd, timeout=120, disconnect_ok=True)
    if action == "bot_install":
        return start_job("Telegram-помощник: установка", action_bot_install)
    if action == "bot_check":
        return start_job("Telegram-помощник: проверка", action_bot_check)
    if action == "bot_config":
        return start_job("Telegram-помощник: настройка", lambda jid: action_bot_config(jid, p))
    if action == "bot_remove":
        remove_pc = p.get("remove_pc") in (True, 1, "1", "true", "True", "on")
        return start_job("Telegram-помощник: удаление", lambda jid: action_bot_remove(jid, remove_pc))
    if action == "install":
        s = str(p.get("set") or "")
        if s not in ("awg", "torrents", "dlna", "samba", "sftp", "vnstat", "tailscale", "adguard", "web", "all"):
            raise RuntimeError("неизвестный набор пакетов")
        return job_cmd(f"Установка пакетов: {s}", f"sh /root/scripts/install.sh {s}", timeout=1800)
    if action == "script":
        name = str(p.get("name") or "")
        args = p.get("args") or []
        allowed = {
            "transmission-setup.sh": {"config", "firewall", "mount", "all"},
            "minidlna-setup.sh": {""},
            "samba-setup.sh": {""},
            "vnstat-setup.sh": {""},
            "tailscale-setup.sh": {"up", "firewall", "check"},
            "dns-aguard.sh": {"on", "dhcp-option", "direct-route", "check"},
            "dns-survival.sh": {"on", "off", "check"},
            "webstack-setup.sh": {"all", "secure"},
            "ru-direct.sh": {"apply", "check"},
            "ru-update.sh": {""},
            "backup.sh": {""},
            "cron-setup.sh": {""},
            "status.sh": {""},
            "awg-mgr.sh": {"check", "single", "on", "off", "restart", "fail-open"},
            "amz-switch.sh": set(),  # профиль подставляется ниже
            "fw-update.sh": {"check"},
        }
        if name not in allowed:
            raise RuntimeError("скрипт не разрешён")
        if name == "ru-direct.sh":
            path = "/etc/ru-direct.sh"
        elif name == "ru-update.sh":
            path = "/etc/ru-update.sh"
        elif name == "backup.sh":
            path = "/etc/backup.sh"
        else:
            path = "/root/scripts/" + name
        if name == "amz-switch.sh":
            profile = str(p.get("profile") or "")
            if not re.fullmatch(r"[a-z0-9_-]{1,16}", profile):
                raise RuntimeError("некорректный профиль")
            cmd = f"sh {path} {shlex.quote(profile)}"
            return job_cmd(f"Переключение сервера: {profile}", cmd, timeout=180, disconnect_ok=True)
        if name == "minidlna-setup.sh":
            arg = str(p.get("arg") or "")
            if arg and not re.fullmatch(r"/[A-Za-z0-9_./-]+", arg):
                raise RuntimeError("некорректный путь")
        else:
            arg = str(args[0]) if args else ""
            if arg not in allowed[name]:
                raise RuntimeError(f"недопустимый аргумент для {name}")
        cmd = f"sh {path}" + (f" {shlex.quote(arg)}" if arg else "")
        return job_cmd(f"{name} {arg}".strip(), cmd, timeout=600)
    raise RuntimeError(f"неизвестное действие: {action}")


def state_dict():
    with LOCK:
        j = dict(JOB)
        if len(j["output"]) > 30000:
            j["output"] = j["output"][-30000:]
        d = {
            "connected": STATE["connected"], "host": STATE["host"], "user": STATE["user"],
            "saved_password": STATE["saved_password"],
            "info": STATE["info"], "installed": STATE["installed"], "running": STATE["running"],
            "profiles": STATE["profiles"], "active_profile": STATE["active_profile"],
            "vpn_client": STATE["vpn_client"], "vpn_check": STATE["vpn_check"],
            "post_flash_pending": bool(STATE.get("post_flash_pending")),
            "vpn_clients": [{"id": v["id"], "name": v["name"], "short": v["short"], "desc": v["desc"],
                             "packages": v["packages"], "flag": v["flag"], "manual": v["manual"]} for v in VPN_CLIENTS],
            "repo": STATE["repo"], "firmware": FIRMWARE_CACHE, "job": j,
            "owner_mode": bool(STATE.get("owner_mode")),
            "bot_pc": {}, "bot_assets": False,
        }
        if STATE.get("owner_mode"):
            d["bot_pc"] = bot_pc_status()
            d["bot_assets"] = not bot_assets_error()
        return d


class Handler(BaseHTTPRequestHandler):
    server_version = "OpenWrtWizard/1.0"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n > 1_000_000:
            raise RuntimeError("слишком большой запрос")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/state":
            return self.send_json(state_dict())
        if path in ("/", "/index.html"):
            f = WEB / "index.html"
        else:
            rel = path.lstrip("/")
            if not re.fullmatch(r"[A-Za-z0-9_./-]+", rel) or ".." in rel:
                self.send_error(404); return
            f = WEB / rel
        if not f.is_file():
            self.send_error(404); return
        ctype = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".js": "application/javascript; charset=utf-8", ".svg": "image/svg+xml"}.get(f.suffix, "application/octet-stream")
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self.read_json()
            if path == "/api/connect":
                host = str(body.get("host") or "").strip()
                user = str(body.get("user") or "root").strip()
                password = str(body.get("password") or "")
                if not password and STATE["saved_password"] and STATE["password"]:
                    password = STATE["password"]
                if not host or not user:
                    raise RuntimeError("укажите IP и пользователя")
                if not password:
                    raise RuntimeError("введите пароль root")
                old = {k: STATE[k] for k in ("host", "user", "password", "saved_password")}
                with LOCK:
                    STATE.update({"host": host, "user": user, "password": password})
                try:
                    refresh_state()
                except Exception:
                    with LOCK:
                        STATE.update(old)
                    raise
                with LOCK:
                    STATE["connected"] = True
                    STATE["saved_password"] = True
                save_saved()
                if STATE.get("post_flash_pending"):
                    try:
                        start_job("Завершение после прошивки: скрипты, VPN и приложения", action_post_flash)
                    except Exception:
                        pass
                return self.send_json({"ok": True, "state": state_dict()})
            if path == "/api/disconnect":
                with LOCK:
                    STATE.update({"connected": False, "info": {}, "installed": {}, "running": {}, "profiles": [], "active_profile": ""})
                return self.send_json({"ok": True, "state": state_dict()})
            if path == "/api/set_vpn":
                cid = str(body.get("client") or "")
                if cid not in VPN_BY_ID:
                    raise RuntimeError("неизвестный VPN-клиент")
                with LOCK:
                    if STATE["vpn_client"] != cid:
                        STATE["vpn_client"] = cid
                        STATE["vpn_check"] = {}
                save_saved()
                return self.send_json({"ok": True, "state": state_dict()})
            if path == "/api/owner_mode":
                want = bool(body.get("enabled", True))
                if want:
                    code = str(body.get("code") or "")
                    digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
                    if not secrets.compare_digest(digest, OWNER_HASH):
                        raise RuntimeError("код владельца неверный")
                with LOCK:
                    STATE["owner_mode"] = want
                save_saved()
                return self.send_json({"ok": True, "state": state_dict()})
            if path == "/api/action":
                if not STATE["connected"]:
                    raise RuntimeError("сначала подключитесь к роутеру")
                jid = dispatch(str(body.get("action") or ""), body.get("params") or {})
                return self.send_json({"ok": True, "job_id": jid, "state": state_dict()})
            self.send_error(404)
        except Exception as e:
            self.send_json({"ok": False, "error": str(e)}, code=400)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args()
    if not (REPO / "scripts").is_dir():
        print(f"ВНИМАНИЕ: репозиторий {REPO} не найден — загрузка набора будет недоступна", file=sys.stderr)
    try:
        FIRMWARE_CACHE.extend(local_firmware())
    except Exception as e:
        print(f"ВНИМАНИЕ: не удалось прочитать firmware/: {e}", file=sys.stderr)
    host, user, saved_pw, saved_vpn, saved_pending, saved_apps, saved_owner = load_saved()
    STATE["host"], STATE["user"] = host, user
    STATE["post_flash_pending"] = saved_pending
    STATE["pre_flash_apps"] = [a for a in saved_apps if a in APP_SETS]
    STATE["owner_mode"] = saved_owner
    if saved_vpn in VPN_BY_ID:
        STATE["vpn_client"] = saved_vpn
    if saved_pw:
        STATE["password"], STATE["saved_password"] = saved_pw, True
        threading.Thread(target=auto_connect, daemon=True).start()
    url = f"http://127.0.0.1:{a.port}/"
    print(f"Мастер роутера Flint 2: {url}")
    print(f"Каталог данных: {REPO} (frozen={FROZEN}, app={APP_DIR})", flush=True)
    print("Не закрывайте это окно во время операций. Ctrl+C — выход.")
    if not a.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
