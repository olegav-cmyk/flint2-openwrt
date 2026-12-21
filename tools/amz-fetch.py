#!/usr/bin/env python3
# ============================================================
# amz-fetch.py — загрузка awg-профилей Amnezia Premium на роутер (Windows, Python 3.9+)
# v1.0, 21.12.2026. Каноническое место: tools/amz-fetch.py
#
# Работает через официальный gateway Amnezia (agw.dll из установленного
# приложения AmneziaVPN) и ключ подписки vpn://...; логин в приложение не нужен.
# Каждый профиль = одно устройство в подписке (лимит 7).
#
# Примеры:
#   python tools\\amz-fetch.py --key "vpn://..." --list
#   python tools\\amz-fetch.py --key "vpn://..." --ip 192.168.0.1 de nl se fr cz
#   python tools\\amz-fetch.py --key "vpn://..." --revoke old
#   python tools\\amz-fetch.py --key "vpn://..." --switch de   (после загрузки)
#
# После загрузки переключение на роутере:  sh /root/scripts/amz-switch.sh de
# Требования: установленный AmneziaVPN для Windows, доступ по ssh/scp к роутеру
# (спросит пароль root; можно передать --password вместе с paramiko).
# ============================================================
import argparse, base64, ctypes, json, os, re, subprocess, sys, tempfile, time, urllib.request, uuid, zlib

AMZ_DIR = r"C:\Program Files\AmneziaVPN"
APP_VERSION = "5.1.1.10"
APP_NAME = "AmneziaVPN"


def load_key(text):
    t = text.strip()
    if t.startswith("vpn://"):
        t = t[6:]
    b = base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))
    if b[:4] == b"\x00\x00\x00\xff":
        b = b[4:]
    try:
        b = zlib.decompress(b, 15)
    except Exception:
        b = zlib.decompress(b, -15)
    return json.loads(b.decode())


def decode_vpn(text):
    t = text.replace("vpn://", "")
    b = base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))
    if b[:4] == b"\x00\x00\x00\xff":
        b = b[4:]
    try:
        b = zlib.decompress(b, 15)
    except Exception:
        b = zlib.decompress(b, -15)
    return json.loads(b.decode())


class Gateway:
    def __init__(self, api_key, service_type="amnezia-premium", user_cc="ru"):
        dll_path = os.path.join(AMZ_DIR, "agw.dll")
        exe_path = os.path.join(AMZ_DIR, "AmneziaVPN.exe")
        if not os.path.exists(dll_path) or not os.path.exists(exe_path):
            sys.exit(f"Не найден {AMZ_DIR} — требуется установленный AmneziaVPN")
        # публичный ключ шлюза зашит в exe в base64 (два варианта: prod и sandbox)
        d = open(exe_path, "rb").read()
        pems = []
        for m in re.finditer(b"LS0tLS1CRUdJTiBQVUJMSUMgS0VZLS0tLS0K[A-Za-z0-9+/=]{100,}", d):
            s = m.group(0).decode()
            while len(s) % 4:
                s += "="
            try:
                pem = base64.b64decode(s)
                if pem.rstrip().endswith(b"-----END PUBLIC KEY-----") and pem not in pems:
                    pems.append(pem)
            except Exception:
                pass
        if not pems:
            sys.exit("Не удалось извлечь ключ шлюза из AmneziaVPN.exe")
        os.add_dll_directory(AMZ_DIR)
        self.dll = ctypes.CDLL(dll_path)
        dll = self.dll
        dll.agw_client_create.restype = ctypes.c_size_t
        dll.agw_client_create.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
        dll.agw_client_destroy.argtypes = [ctypes.c_size_t]

        class R(ctypes.Structure):
            _fields_ = [("code", ctypes.c_int32), ("body", ctypes.c_char_p), ("body_len", ctypes.c_size_t),
                        ("trace", ctypes.c_char_p), ("trace_len", ctypes.c_size_t)]
        self.R = R
        dll.agw_post.restype = R
        dll.agw_post.argtypes = [ctypes.c_size_t, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
        dll.agw_result_free.argtypes = [ctypes.POINTER(R)]

        self.h = 0
        for pem in pems:
            cfg = {"gateway_endpoint": "http://gw.amnezia.org:80/", "public_key_pem": pem.decode(),
                   "s3_primary_endpoints": ["https://s3.eu-north-1.amazonaws.com/amnezia/"],
                   "s3_fallback_endpoints": ["https://s3.cloudruserapi.net/lambda-list/"],
                   "is_dev_environment": False, "request_timeout_msecs": 6000,
                   "proxy_storage_timeout_msecs": 3000, "proxy_health_timeout_msecs": 1000}
            h = dll.agw_client_create(json.dumps(cfg).encode(), None)
            if not h:
                continue
            probe = {"os_version": "windows", "app_version": APP_VERSION, "cli_name": APP_NAME,
                     "distribution": "github", "app_language": "ru", "cli_version": APP_VERSION,
                     "user_country_code": user_cc, "service_type": service_type,
                     "auth_data": {"api_key": api_key}}
            code, body, _ = self._post(h, "v1/account_info", probe,
                                      {"service_type": service_type, "user_country_code": user_cc})
            if code == 0 and isinstance(body, dict) and body.get("http_status") == 200:
                self.h = h
                break
            dll.agw_client_destroy(h)
        if not self.h:
            sys.exit("Шлюз Amnezia не принял ключ (обновите приложение AmneziaVPN?)")

    def _post(self, h, path, payload, opts):
        r = self.dll.agw_post(h, path.encode(), json.dumps(payload, ensure_ascii=False).encode(),
                              json.dumps(opts).encode(), 0)
        body = r.body[:r.body_len].decode(errors="replace") if r.body else ""
        code = r.code
        self.dll.agw_result_free(ctypes.byref(r))
        try:
            body = json.loads(body)
        except Exception:
            pass
        return code, body, ""

    def post(self, path, payload, service_type, user_country_code):
        return self._post(self.h, path, payload, {"service_type": service_type, "user_country_code": user_country_code})


class Router:
    def __init__(self, ip, user, password):
        self.ip, self.user, self.password = ip, user, password
        self.pk = None
        if password:
            try:
                import paramiko
                self.pk = paramiko
            except ImportError:
                print("ВНИМАНИЕ: paramiko не установлен — ssh/scp спросят пароль", file=sys.stderr)

    def _conn(self):
        c = self.pk.SSHClient()
        c.set_missing_host_key_policy(self.pk.AutoAddPolicy())
        c.connect(self.ip, username=self.user, password=self.password, timeout=15, look_for_keys=False, allow_agent=False)
        return c

    def run(self, cmd):
        if self.pk:
            c = self._conn(); si, so, se = c.exec_command(cmd, timeout=120)
            out = so.read().decode(errors="replace") + se.read().decode(errors="replace")
            rc = so.channel.recv_exit_status(); c.close()
            return rc, out
        r = subprocess.run(["ssh", "-o", "ConnectTimeout=8", f"{self.user}@{self.ip}", cmd], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def upload(self, local, remote):
        if self.pk:
            c = self._conn(); s = c.open_sftp(); s.put(local, remote); s.chmod(remote, 0o600); s.close(); c.close()
        else:
            subprocess.run(["scp", "-O", local, f"{self.user}@{self.ip}:{remote}"], check=True)

    def mkdir(self, path):
        rc, out = self.run(f"mkdir -p {path} && chmod 700 {path}")
        if rc != 0:
            sys.exit("ssh не выполнился: " + out[:200])


def gen_wg_keys(router):
    rc, out = router.run('k=$(awg genkey); echo "PRIV=$k"; echo "PUB=$(echo "$k" | awg pubkey)"')
    priv = re.search(r"PRIV=(\S+)", out)
    pub = re.search(r"PUB=(\S+)", out)
    if rc != 0 or not priv or not pub:
        sys.exit("Не удалось сгенерировать ключ на роутере: " + out[:200])
    return priv.group(1), pub.group(1)


def inst_uuid(cc):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "flint2-amz-" + cc))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", help="ключ подписки vpn://... (или --key-file)")
    ap.add_argument("--key-file", help="файл с ключом vpn://...")
    ap.add_argument("--ip", default="192.168.0.1")
    ap.add_argument("--user", default="root")
    ap.add_argument("--password", help="пароль root (иначе ssh/scp спросят; с paramiko не спрашивают)")
    ap.add_argument("--dir", default="/etc/amz-servers")
    ap.add_argument("--list", action="store_true", help="показать доступные страны и занятые устройства")
    ap.add_argument("--revoke", action="append", default=[], help="отозвать конфиг страны (освободить устройство)")
    ap.add_argument("--switch", help="после загрузки переключить роутер на страну")
    ap.add_argument("countries", nargs="*", help="коды стран для загрузки (de nl se fr cz ...)")
    a = ap.parse_args()

    key_text = a.key or (open(a.key_file, encoding="utf-8").read() if a.key_file else None)
    if not key_text:
        sys.exit("Укажите --key 'vpn://...' или --key-file")
    cfg = load_key(key_text)
    api_key = cfg["auth_data"]["api_key"]
    api_cfg = cfg.get("api_config", {})
    service_type = api_cfg.get("service_type", "amnezia-premium")
    service_protocol = api_cfg.get("service_protocol", "awg")
    user_cc = api_cfg.get("user_country_code", "ru")

    gw = Gateway(api_key, service_type, user_cc)

    def base():
        return {"os_version": "windows", "app_version": APP_VERSION, "cli_name": APP_NAME,
                "distribution": "github", "app_language": "ru", "cli_version": APP_VERSION,
                "user_country_code": user_cc, "service_type": service_type,
                "auth_data": {"api_key": api_key}}

    if a.list:
        code, b, _ = gw.post("v1/account_info", base(), service_type, user_cc)
        if code != 0 or not isinstance(b, dict):
            sys.exit(f"Ошибка API: {b}")
        print(f"Устройства: {b.get('active_device_count')}/{b.get('max_device_count')}  "
              f"(подписка до {b.get('subscription_end_date')})")
        print("Страны:", ", ".join(f"{c['server_country_code']}={c['server_country_name']}" for c in b.get("available_countries", [])))
        return

    router = Router(a.ip, a.user, a.password)
    if a.revoke:
        for cc in a.revoke:
            p = base(); p["installation_uuid"] = inst_uuid(cc); p["server_country_code"] = cc
            code, b, _ = gw.post("v1/revoke_config", p, service_type, user_cc)
            print(f"revoke {cc}: code={code} {str(b)[:120]}")
        return

    if a.countries:
        router.mkdir(a.dir)
        tmp = tempfile.mkdtemp(prefix="amz-")
        for cc in a.countries:
            priv, pub = gen_wg_keys(router)
            p = base(); p["installation_uuid"] = inst_uuid(cc); p.update(
                {"server_country_code": cc, "service_protocol": service_protocol, "public_key": pub})
            code, b, _ = gw.post("v1/config", p, service_type, user_cc)
            if code != 0 or not isinstance(b, dict) or "config" not in b:
                print(f"{cc}: ОШИБКА API code={code} {str(b)[:160]}")
                continue
            obj = decode_vpn(b["config"])
            lc = json.loads(obj["containers"][0]["awg"]["last_config"])
            conf = lc["config"].replace("$WIREGUARD_CLIENT_PRIVATE_KEY", priv)
            if not re.search(r"^[ \t]*Endpoint[ \t]*=", conf, re.M | re.I):
                conf += f"\nEndpoint = {lc['hostName']}:{lc['port']}\n"
            path = os.path.join(tmp, f"{cc}.conf")
            open(path, "w", newline="\n").write(conf)
            router.upload(path, f"{a.dir}/{cc}.conf")
            print(f"{cc}: загружен ({lc['hostName']}:{lc['port']})")

    if a.switch:
        rc, out = router.run(f"sh /root/scripts/amz-switch.sh {a.switch}")
        print(out)
        sys.exit(rc)


if __name__ == "__main__":
    main()
