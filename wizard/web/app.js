(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));
  let state = null;
  let lastJob = 0;
  let vpnSig = "";
  let jobRunningPrev = false;
  const selectedApps = new Set();

  const APPS = [
    {
      id: "awg", flag: "awg", title: "AmneziaWG (VPN)", toggle: false,
      desc: "Туннель AmneziaWG: kmod, утилиты awg, протокол для LuCI. Пакеты берутся из /tmp (шаг 3).",
      buttons: [
        { label: "Проверить туннель", action: "script", params: { name: "awg-mgr.sh", args: ["check"] } },
      ],
      manual: [
        "После установки перезагрузите роутер (<code>reboot</code> или LuCI → Система → Перезагрузка).",
        "Импорт .conf: LuCI → Сеть → Интерфейсы → awg → Импорт. У пира проверьте галочку <b>Route Allowed IPs</b>.",
      ],
    },
    {
      id: "transmission", flag: "transmission", title: "Transmission (торренты)",
      desc: "Торрент-клиент, веб-морда :9091, USB-драйверы и LuCI-приложение.",
      buttons: [
        { label: "Настроить конфиг", action: "script", params: { name: "transmission-setup.sh", args: ["config"] } },
        { label: "Открыть порт 51413", action: "script", params: { name: "transmission-setup.sh", args: ["firewall"] } },
      ],
      manual: [
        "Если USB-диск не смонтирован: в SSH <code>sh /root/scripts/transmission-setup.sh mount</code> (форматирует /dev/sda1 в ext4 — все данные на нём сотрутся!).",
        "Веб-морда: <code>http://192.168.0.1:9091/transmission/web/</code>",
      ],
    },
    {
      id: "minidlna", flag: "minidlna", title: "DLNA-сервер (miniDLNA)",
      desc: "Раздача видео на ТВ: /mnt/sda1/torrents/downloads и /mnt/sda1/media.",
      buttons: [
        { label: "Настроить", action: "script", params: { name: "minidlna-setup.sh", args: [] } },
      ],
      manual: [
        "Если ТВ не видит список или показывает старые имена — перезапустите miniDLNA и перезагрузите телевизор / зайдите в папку заново.",
        "Русские имена файлов должны быть в UTF-8 (SFTP-клиент с UTF-8 On или Samba).",
      ],
    },
    {
      id: "samba", flag: "samba", title: "Сетевая папка (Samba)",
      desc: "SMB-шара storage для всей LAN: \\\\192.168.0.1\\storage, гость без пароля.",
      buttons: [
        { label: "Настроить", action: "script", params: { name: "samba-setup.sh", args: [] } },
      ],
      manual: ["Открывать в Проводнике: <code>\\\\192.168.0.1\\storage</code>. Требуется смонтированный USB (/mnt/sda1)."],
    },
    {
      id: "sftp", flag: "sftp", title: "SFTP-сервер", toggle: false,
      desc: "openssh-sftp-server для Dropbear: передача файлов по SSH (WinSCP, FileZilla, Total Commander).",
      buttons: [],
      manual: ["В SFTP-клиенте включите UTF-8 для имён файлов (WinSCP: Advanced → Environment → UTF-8 encoding = On), иначе кириллица сохранится в CP1251."],
    },
    {
      id: "vnstat", flag: "vnstat", title: "Учёт трафика (vnStat)",
      desc: "Статистика по интерфейсам eth1, awg и br-lan + LuCI-страница.",
      buttons: [
        { label: "Настроить", action: "script", params: { name: "vnstat-setup.sh", args: [] } },
      ],
    },
    {
      id: "tailscale", flag: "tailscale", title: "Tailscale",
      desc: "Домашняя сеть в кармане: роутер и LAN доступны извне без проброса портов.",
      buttons: [
        { label: "Настроить и войти", action: "script", params: { name: "tailscale-setup.sh", args: ["up"] } },
        { label: "Проверить", action: "script", params: { name: "tailscale-setup.sh", args: ["check"] } },
      ],
      manual: ["После «Настроить и войти» откройте ссылку входа из вывода операции и подтвердите устройство в браузере; одобрите маршрут 192.168.0.0/24 в админке Tailscale."],
    },
    {
      id: "adguard", flag: "adguard", title: "AdGuard Home (DNS)",
      desc: "DNS-фильтр с DoH-апстримом: порт 53, веб-интерфейс :3000.",
      buttons: [
        { label: "Включить на 53", action: "script", params: { name: "dns-aguard.sh", args: ["on"] } },
        { label: "DHCP опция 6", action: "script", params: { name: "dns-aguard.sh", args: ["dhcp-option"] } },
        { label: "Прямой DoH-маршрут", action: "script", params: { name: "dns-aguard.sh", args: ["direct-route"] } },
        { label: "Проверить", action: "script", params: { name: "dns-aguard.sh", args: ["check"] } },
      ],
      manual: [
        "После «Включить на 53» откройте мастер <code>http://192.168.0.1:3000</code> и задайте логин/пароль и апстрим DoH <code>https://9.9.9.9/dns-query</code>.",
        "Затем нажмите кнопки «DHCP опция 6» и «Прямой DoH-маршрут» выше. После смены DNS на ПК: <code>ipconfig /flushdns</code>.",
      ],
    },
    {
      id: "web", flag: "web", title: "Веб-стек: nginx + PHP + MariaDB",
      desc: "Локальный хостинг на порту 8080 (80/443 заняты LuCI).",
      buttons: [
        { label: "Настроить конфиги", action: "script", params: { name: "webstack-setup.sh", args: ["all"] } },
        { label: "Безопасность MariaDB", action: "script", params: { name: "webstack-setup.sh", args: ["secure"] } },
      ],
      manual: ["База web и пользователь создаются интерактивно в SSH: <code>sh /root/scripts/webstack-setup.sh db</code>. Наружу 8080 и 3306 не пробрасывать."],
    },
    {
      id: "bot", flag: "bot", title: "Telegram-помощник (бот)", ownerOnly: true,
      desc: "Лёгкий Rust-помощник для Flint 2 (aarch64): устанавливается, включается, отключается и удаляется как приложение; настройки и PC-мост — кнопкой «Настроить».",
      buttons: [
        { label: "Настроить", action: "bot_settings", params: {} },
      ],
    },
  ];

  function esc(s) {
    return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  async function api(path, body) {
    const r = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}),
    });
    const data = await r.json().catch(() => ({ ok: false, error: "некорректный ответ сервера" }));
    if (!r.ok || !data.ok) throw new Error(data.error || ("HTTP " + r.status));
    return data;
  }

  function setStatus(text, cls) {
    const el = $("#status");
    el.textContent = text || "";
    el.className = cls || "";
  }

  function buildApps() {
    const root = $("#apps");
    root.innerHTML = `
      <div class="app-list-head" aria-hidden="true"><span></span><span>Приложение / особенные действия</span><span>Статус</span></div>` +
      APPS.map((app) => `
      <article class="app" data-app="${app.id}"${app.ownerOnly ? " hidden" : ""}>
        <label class="app-check"><input type="checkbox" data-app-check="${app.id}" aria-label="Выбрать ${esc(app.title)}"></label>
        <div class="app-body">
          <div class="app-head">
            <h3>${esc(app.title)}</h3>
            ${(app.buttons || []).length ? `<div class="app-special">${app.buttons.map((b) => {
              const attrs = [`data-action="${b.action}"`];
              if (b.params.set) attrs.push(`data-set="${b.params.set}"`);
              if (b.params.name) attrs.push(`data-name="${b.params.name}"`);
              if (Array.isArray(b.params.args)) attrs.push(`data-args="${esc(JSON.stringify(b.params.args))}"`);
              return `<button type="button" class="secondary" ${attrs.join(" ")}>${esc(b.label)}</button>`;
            }).join("")}</div>` : ""}
          </div>
          <p>${app.desc}</p>
          ${(app.manual || []).length ? `<details><summary>Если делаете вручную</summary><ol class="setup-instructions">${app.manual.map((m) => `<li>${m}</li>`).join("")}</ol></details>` : ""}
        </div>
        <div class="app-status">
          <span class="pill" data-status="${app.id}">проверка…</span>
          <span class="pill" data-enabled="${app.id}" ${app.id === "sftp" ? "hidden" : ""}></span>
        </div>
      </article>`).join("");
  }

  function renderVpn(s) {
    const list = s.vpn_clients || [];
    if (!list.length) return;
    const box = $("#vpn-choices");
    const sig = JSON.stringify([s.vpn_client, list.map(v => v.id + ":" + (s.installed && v.flag && s.installed[v.flag] ? 1 : 0))]);
    if (sig !== vpnSig) {
      vpnSig = sig;
      box.innerHTML = list.map((v) => `
        <button type="button" class="vpn-card ${s.vpn_client === v.id ? "selected" : ""}" data-vpn="${esc(v.id)}">
          <strong>${esc(v.name)}</strong>
          <span>${esc(v.short)}</span>
          ${s.connected && v.flag && s.installed && s.installed[v.flag] ? '<em class="pill ok">установлен</em>' : ""}
        </button>`).join("");
    }
    const cur = list.find((v) => v.id === s.vpn_client);
    const pill = $("#vpn-pill");
    pill.textContent = cur ? cur.name : "не выбран";
    pill.className = "pill " + (!cur ? "warn" : (cur.id === "none" ? "" : "ok"));
    const panel = $("#vpn-panel");
    if (!cur) { panel.hidden = true; return; }
    panel.hidden = false;
    $("#vpn-name").textContent = cur.name;
    $("#vpn-desc").textContent = cur.desc;
    $("#vpn-packages").textContent = cur.packages.length ? "Пакеты: " + cur.packages.join(", ") : "";
    $("#vpn-manual").innerHTML = cur.manual.map((x) => `<li>${x}</li>`).join("");
    const inst = $("#vpn-installed");
    if (cur.flag && s.connected) {
      const ok = !!(s.installed && s.installed[cur.flag]);
      inst.textContent = ok ? "установлен" : "не установлен";
      inst.className = "pill " + (ok ? "ok" : "");
    } else {
      inst.textContent = "";
      inst.className = "pill";
    }
    const chk = s.vpn_check && s.vpn_check.client === cur.id ? s.vpn_check : null;
    const res = $("#vpn-check-result");
    const isNone = cur.id === "none";
    $("#vpn-check-btn").hidden = isNone;
    $("#vpn-install-btn").hidden = isNone;
    const instOk = !!(cur.flag && s.connected && s.installed && s.installed[cur.flag]);
    const curRun = !!(cur.flag && s.running && s.running[cur.flag]);
    const vpnToggle = $("#vpn-toggle-btn");
    if (vpnToggle) {
      vpnToggle.hidden = !instOk;
      vpnToggle.textContent = curRun ? "Отключить VPN" : "Включить VPN";
    }
    $("#vpn-remove-btn").hidden = !instOk;
    if (isNone) {
      res.innerHTML = `<p class="notice">VPN не выбран — скачивать и устанавливать VPN-клиент не нужно. Переходите к шагу 6.</p>`;
    } else if (!chk) {
      res.innerHTML = `<p class="muted small">Совместимость ещё не проверена${s.connected ? " — нажмите «Проверить совместимость»." : " — подключитесь к роутеру на шаге 1."}</p>`;
    } else {
      const icon = { ok: "✓", warn: "!", fail: "✕" };
      const hasWarn = chk.checks && chk.checks.some((c) => c.status === "warn");
      res.innerHTML = `<p class="notice ${chk.ok ? (hasWarn ? "" : "success") : "error"}">${chk.ok ? "Проверка пройдена" : "Проверка не пройдена"} · ${esc(chk.checked_at)} — ${esc(chk.summary)}</p>
        <ul class="vpn-checks">${(chk.checks || []).map((c) => `<li class="${esc(c.status)}"><b>${icon[c.status] || "?"}</b><span>${esc(c.name)}: ${esc(c.detail)}</span></li>`).join("")}</ul>`;
    }
  }

  function renderFacts() {
    const box = $("#router-facts");
    if (!state || !state.connected) {
      box.innerHTML = `<p class="muted">Подключитесь, чтобы увидеть модель, версию OpenWrt, адреса и состояние туннеля.</p>`;
      return;
    }
    const i = state.info || {};
    const rows = [
      ["Модель", i.model || "—"],
      ["Прошивка", i.distrib || "—"],
      ["Ядро", i.kernel || "—"],
      ["Uptime", i.uptime_h || "—"],
      ["LAN", i.lan || "—"],
      ["WAN", i.wan || "—"],
      ["Маршрут по умолчанию", i.route || "—"],
      ["Свободно RAM", i.memfree || "—"],
      ["AWG хендшейк", i.awg_handshake === "1" ? "есть" : (state.installed.awg ? "нет" : "пакет не установлен")],
    ];
    box.innerHTML = rows.map(([k, v]) =>
      `<div class="fact"><span class="label">${esc(k)}</span><span><code>${esc(v)}</code></span></div>`).join("");
  }

  function renderProfiles() {
    const box = $("#profiles");
    if (!state || !state.connected) {
      box.innerHTML = `<span class="muted">Подключитесь, чтобы увидеть профили.</span>`;
      return;
    }
    if (!state.profiles.length) {
      box.innerHTML = `<span class="muted">Профилей нет — загрузите с ПК через tools/amz-fetch.py.</span>`;
      return;
    }
    box.innerHTML = state.profiles.map((cc) => `
      <span class="profile ${cc === state.active_profile ? "active" : ""}">
        <b>${esc(cc)}</b>${cc === state.active_profile ? "<span class=\"pill ok\">активен</span>" : ""}
        <button type="button" class="secondary" data-action="script" data-profile="${esc(cc)}"
          data-name="amz-switch.sh" ${cc === state.active_profile ? "disabled" : ""}>Переключить</button>
      </span>`).join("");
  }

  function renderFirmware() {
    const el = $("#firmware-local");
    const tmp = state && state.info && state.info.tmpfw;
    if (tmp) {
      el.innerHTML = `На роутере в <code>/tmp</code>: <code>${esc(tmp.split("/").pop())}</code> — <b>будет прошита</b> (скачана через «Скачать обновление», SHA-256 проверен).`;
      return;
    }
    if (!state || !state.firmware.length) {
      el.innerHTML = `Прошивка: <span class="muted">нет ни в /tmp на роутере, ни в B:\\AI\\OpenWrt\\firmware</span>`;
      return;
    }
    const f = state.firmware[0];
    el.innerHTML = `Локальная прошивка (будет залита в /tmp): <code>${esc(f.name)}</code> · ${(f.size / 1048576).toFixed(1)} МБ · SHA-256 <code title="${f.sha256}">${f.sha256.slice(0, 16)}…</code>`;
  }

  function renderJob() {
    const j = state && state.job;
    const box = $("#activity");
    if (!j || !j.id) { box.hidden = true; return; }
    box.hidden = false;
    $("#act-title").textContent = j.title || "Операция";
    const st = $("#act-state");
    if (j.running) { st.textContent = "выполняется…"; st.className = "pill warn"; }
    else if (j.ok) { st.textContent = "готово"; st.className = "pill ok"; }
    else { st.textContent = "ошибка" + (j.exit != null && j.exit !== -1 ? ` (код ${j.exit})` : ""); st.className = "pill bad"; }
    box.className = "activity" + (j.running ? "" : (j.ok ? " success" : " error"));
    const pre = $("#act-log");
    pre.textContent = j.output || "";
    if (j.running) pre.scrollTop = pre.scrollHeight;
    if (lastJob && j.id !== lastJob) { lastJob = j.id; }
  }

  function visibleApps() {
    return APPS.filter((a) => (!a.ownerOnly || !!(state && state.owner_mode)) &&
      (a.id !== "awg" || (state && state.vpn_client === "awg")));
  }

  function updateDisabled() {
    const busy = !!(state && state.job && state.job.running);
    document.body.classList.toggle("busy", busy);
    const allBox = $("#apps-all");
    const visApps = visibleApps();
    if (allBox) {
      allBox.checked = visApps.length > 0 && visApps.every((a) => selectedApps.has(a.id));
      allBox.disabled = busy || !state?.connected || !visApps.length;
    }
    $$("button[data-action]").forEach((b) => {
      if (b.dataset.action === "disconnect") return;
      if (b.dataset.action === "apps_batch") {
        const op = b.dataset.op;
        const sel = [...selectedApps];
        const appOf = (a) => APPS.find((x) => x.id === a);
        const installed = (a) => { const app = appOf(a); return !!(app && state?.connected && state?.installed && state.installed[app.flag]); };
        const running = (a) => { const app = appOf(a); return !!(app && state?.connected && state?.running && state.running[app.flag]); };
        let dis = busy || !state?.connected || !sel.length;
        if (!dis) {
          if (op === "install") dis = !sel.some((a) => !installed(a));
          else if (op === "on") dis = !sel.some((a) => installed(a) && a !== "sftp" && !running(a));
          else if (op === "off") dis = !sel.some((a) => installed(a) && a !== "sftp" && running(a));
          else if (op === "remove") dis = !sel.some((a) => installed(a));
          else if (op === "check") dis = !sel.some((a) => installed(a));
          else if (op === "update") dis = !sel.some((a) => installed(a) && a !== "awg");
        }
        b.disabled = dis;
        return;
      }
      if (b.dataset.action === "vpn_check") {
        b.disabled = busy || !state?.connected || !state?.vpn_client || state.vpn_client === "none";
        return;
      }
      if (b.dataset.action === "vpn_install") {
        const chk = state?.vpn_check;
        b.disabled = busy || !state?.connected || !state?.vpn_client || state.vpn_client === "none" ||
          !(chk && chk.client === state.vpn_client && chk.ok);
        return;
      }
      if (b.dataset.action === "remove_app") {
        const ok = !!(state?.connected && state?.installed && state.installed[b.dataset.flag]);
        b.hidden = !ok;
        b.disabled = busy || !ok;
        return;
      }
      if (b.dataset.action === "app_toggle") {
        const app = APPS.find((a) => a.id === b.dataset.app);
        const ok = !!(state?.connected && state?.installed && state.installed[b.dataset.flag] && app && app.toggle !== false);
        b.hidden = !ok;
        b.disabled = busy || !ok;
        if (ok) b.textContent = (state?.running && state.running[b.dataset.flag]) ? "Отключить" : "Включить";
        return;
      }
      if (b.dataset.action === "vpn_toggle") {
        const cur = (state?.vpn_clients || []).find((v) => v.id === state?.vpn_client);
        const ok = !!(cur && cur.flag && state?.connected && state?.installed && state.installed[cur.flag]);
        b.hidden = !ok;
        b.disabled = busy || !ok;
        return;
      }
      if (b.dataset.action === "vpn_remove") {
        const cur = (state?.vpn_clients || []).find((v) => v.id === state?.vpn_client);
        const ok = !!(cur && cur.flag && state?.connected && state?.installed && state.installed[cur.flag]);
        b.hidden = !ok;
        b.disabled = busy || !ok;
        return;
      }
      if (b.dataset.action === "bot_settings") {
        b.disabled = busy || !(state && state.owner_mode);
        return;
      }
      if (b.dataset.action === "bot_install") {
        b.disabled = busy || !state?.connected;
        return;
      }
      if (b.dataset.action === "bot_check" || b.dataset.action === "bot_config") {
        b.disabled = busy || !state?.connected || !(state?.installed && state.installed.bot);
        return;
      }
      if (b.dataset.action === "bot_remove") {
        const ok = !!(state?.connected && state?.installed && state.installed.bot);
        b.hidden = !ok;
        b.disabled = busy || !ok;
        return;
      }
      if (b.dataset.action === "flash") {
        b.disabled = busy || !$("#flash-confirm").checked || !state?.connected || !state?.vpn_client ||
          !(state?.info?.tmpfw || state?.firmware?.length);
        return;
      }
      let dis = busy;
      if (["upload", "fw_check", "fw_download", "install", "script"].includes(b.dataset.action) && !state?.connected) dis = true;
      if (["fw_check", "fw_download"].includes(b.dataset.action) && !state?.vpn_client) dis = true;
      if (b.dataset.action === "script" && b.dataset.name === "amz-switch.sh" && b.dataset.profile === state?.active_profile) dis = true;
      b.disabled = dis;
    });
  }

  function render(s) {
    state = s;
    const pill = $("#conn-pill");
    if (s.connected) {
      pill.textContent = `подключён · ${s.host}`;
      pill.className = "pill ok";
    } else {
      pill.textContent = "не подключён";
      pill.className = "pill";
    }
    const cp = $("#conn-step-pill");
    cp.textContent = s.connected ? "подключено" : "шаг 1";
    cp.className = "pill " + (s.connected ? "ok" : "");
    const hint = $("#pass-hint");
    if (hint) hint.textContent = s.saved_password
      ? "Пароль сохранён — оставьте поле пустым, чтобы использовать его."
      : "Пароль запомнится после первого успешного входа.";
    const up = $("#upload-pill");
    up.textContent = s.installed && s.installed.scripts ? "набор загружен" : "не загружен";
    up.className = "pill " + (s.installed && s.installed.scripts ? "ok" : "");
    renderVpn(s);
    const fvn = $("#flash-vpn-note");
    if (fvn) {
      const cur = (s.vpn_clients || []).find((v) => v.id === s.vpn_client);
      if (!cur) fvn.innerHTML = 'Сначала выберите VPN-клиент на шаге 2 — от этого зависит проверка совместимости обновлений.';
      else if (cur.id === "awg") fvn.innerHTML = `Выбран VPN: <b>${esc(cur.name)}</b> — проверка обновлений контролирует совместимость пакетов AmneziaWG с новым релизом.`;
      else if (cur.id === "none") fvn.innerHTML = 'VPN не выбран — проверка обновлений не требует VPN-пакетов.';
      else fvn.innerHTML = `Выбран VPN: <b>${esc(cur.name)}</b> — проверка обновлений проверяет наличие пакетов клиента в официальном фиде нового релиза OpenWrt (AmneziaWG не проверяется).`;
    }
    const awgCard = document.querySelector('.app[data-app="awg"]');
    if (awgCard) awgCard.hidden = s.vpn_client !== "awg";
    const owner = !!s.owner_mode;
    const botCard = document.querySelector('.app[data-app="bot"]');
    if (botCard) botCard.hidden = !owner;
    const botSettings = $("#bot-settings-card");
    if (botSettings) botSettings.hidden = !owner;
    if (!owner) {
      selectedApps.delete("bot");
      const botCb = $('[data-app-check="bot"]');
      if (botCb) botCb.checked = false;
    }
    if (s.vpn_client !== "awg") {
      selectedApps.delete("awg");
      const cb = $('[data-app-check="awg"]');
      if (cb) cb.checked = false;
    }
    const showServers = s.vpn_client === "awg" && !!(s.installed && s.installed.awg);
    const serversStep = $("#step-servers"), serversNav = $("#nav-servers");
    if (serversStep) serversStep.hidden = !showServers;
    if (serversNav) serversNav.hidden = !showServers;
    const fp = $("#flash-pill");
    if (s.info && s.info.distrib) fp.textContent = s.info.distrib;
    APPS.forEach((app) => {
      const el = document.querySelector(`[data-status="${app.id}"]`);
      if (!el) return;
      const enEl = document.querySelector(`[data-enabled="${app.id}"]`);
      if (!s.connected) {
        el.textContent = "—"; el.className = "pill";
        if (enEl) { enEl.textContent = ""; enEl.hidden = true; }
        return;
      }
      const ok = !!(s.installed && s.installed[app.flag]);
      const run = !!(s.running && s.running[app.flag]);
      el.textContent = ok ? "установлено" : "не установлено";
      el.className = "pill " + (ok ? "ok" : "");
      if (enEl) {
        enEl.hidden = app.id === "sftp" || !ok;
        if (!enEl.hidden) {
          enEl.textContent = run ? "включено" : "выключено";
          enEl.className = "pill " + (run ? "ok" : "warn");
        }
      }
    });
    renderFacts();
    renderProfiles();
    renderFirmware();
    const bpc = $("#bot-pc-status");
    if (bpc) {
      const p = s.bot_pc || {};
      bpc.textContent = s.connected && owner
        ? "PC-мост: " + (p.installed ? "установлен" : "не установлен") + " · автозапуск: " + (p.startup ? "есть" : "нет")
        : "";
    }
    renderJob();
    updateDisabled();
  }

  async function loadState() {
    try {
      const r = await fetch("/api/state", { cache: "no-store" });
      const s = await r.json();
      render(s);
      if (jobRunningPrev && !(s.job && s.job.running)) {
        jobRunningPrev = false;
      }
      jobRunningPrev = !!(s.job && s.job.running);
    } catch (e) {
      setStatus("Нет связи с локальным сервером мастера: " + e.message, "error");
    }
  }

  async function postAction(action, params, btn) {
    setStatus("");
    const data = await api("/api/action", { action, params: params || {} });
    lastJob = data.job_id;
    await loadState();
  }

  function collectParams(btn) {
    const action = btn.dataset.action;
    if (action === "install") return { set: btn.dataset.set };
    if (action === "apps_batch") return { op: btn.dataset.op, apps: [...selectedApps] };
    if (action === "app_toggle") {
      const run = !!(state?.running && state.running[btn.dataset.flag]);
      return { app: btn.dataset.app, on: !run };
    }
    if (action === "vpn_toggle") {
      const client = state?.vpn_client || "";
      const run = !!(state?.running && state.running[client]);
      return { client, on: !run };
    }
    if (action === "script") {
      let args = [];
      if (btn.dataset.args !== undefined) {
        try { args = JSON.parse(btn.dataset.args); } catch (_) { args = []; }
      } else if (btn.dataset.arg) {
        args = [btn.dataset.arg];
      }
      if (btn.dataset.name === "amz-switch.sh") return { name: "amz-switch.sh", profile: btn.dataset.profile };
      return { name: btn.dataset.name, args };
    }
    if (action === "vpn_check" || action === "vpn_install" || action === "vpn_remove") return { client: state?.vpn_client || "" };
    if (action === "remove_app") return { app: btn.dataset.app };
    if (action === "setup_lan") return { ip: $("#lan-ip").value.trim() };
    if (action === "setup_wifi") return {
      ssid2: $("#w-ssid2").value.trim(), pass2: $("#w-pass2").value,
      ssid5: $("#w-ssid5").value.trim(), pass5: $("#w-pass5").value,
    };
    if (action === "flash") return {
      confirm: $("#flash-confirm").checked,
      firmware: (state?.info?.tmpfw ? state.info.tmpfw.split("/").pop() : (state?.firmware?.[0]?.name || "")),
    };
    if (action === "bot_config") return {
      telegram_bot_token: $("#bot-token").value.trim(),
      deepseek_api_key: $("#bot-key").value.trim(),
      allowed_chats: $("#bot-chats").value.trim(),
      model: $("#bot-model").value.trim(),
      control_port: $("#bot-port").value.trim(),
      bridge_secret: $("#bot-secret").value.trim(),
    };
    return {};
  }

  document.addEventListener("click", async (ev) => {
    const vpnCard = ev.target.closest("button[data-vpn]");
    if (vpnCard && !document.body.classList.contains("busy")) {
      try {
        const data = await api("/api/set_vpn", { client: vpnCard.dataset.vpn });
        render(data.state);
        const cur = (data.state.vpn_clients || []).find((v) => v.id === data.state.vpn_client);
        setStatus("VPN выбран: " + (cur ? cur.name : ""));
        if (data.state.vpn_client && data.state.vpn_client !== "none" && data.state.connected) {
          await postAction("vpn_check", { client: data.state.vpn_client });
        }
      } catch (e) {
        setStatus(e.message, "error");
      }
      return;
    }
    const btn = ev.target.closest("button[data-action]");
    if (!btn || btn.disabled) return;
    const action = btn.dataset.action;
    if (action === "bot_settings") {
      const card = $("#bot-settings-card");
      if (card) {
        card.hidden = false;
        card.scrollIntoView({ behavior: "smooth", block: "start" });
        const chats = $("#bot-chats");
        if (chats) chats.focus();
      }
      return;
    }
    let botRemovePc = false;
    try {
      if (action === "disconnect") {
        const data = await api("/api/disconnect", {});
        render(data.state);
        setStatus("Отключено");
        return;
      }
      if (action === "setup_lan") {
        if (!confirm("Сменить LAN-адрес? SSH-сессия оборвётся, роутер будет доступен по новому адресу.")) return;
      }
      if (action === "setup_wifi") {
        if (!confirm("Применить настройки Wi-Fi? Сеть может перезапуститься на несколько секунд.")) return;
      }
      if (action === "flash") {
        if (!$("#flash-confirm").checked) return;
        if (!confirm("Прошить роутер через sysupgrade -k? Он перезагрузится, связь прервётся на 2–3 минуты. Мастер сам переподключится, загрузит набор скриптов и установит выбранный VPN. Питание не выключать!")) return;
      }
      if (action === "install" && btn.dataset.set === "awg" && !confirm("Установить AmneziaWG? После установки понадобится перезагрузка роутера.")) return;
      if (action === "remove_app") {
        const app = APPS.find((a) => a.id === btn.dataset.app);
        if (!confirm(`Удалить пакеты «${app ? app.title : btn.dataset.app}»? Настройки и данные на диске/USB останутся; сервис перестанет работать.`)) return;
      }
      if (action === "app_toggle") {
        const app = APPS.find((a) => a.id === btn.dataset.app);
        if ((state?.running && state.running[btn.dataset.flag]) &&
            !confirm(`Отключить «${app ? app.title : btn.dataset.app}»? Пакеты останутся, сервис остановится и не будет запускаться после перезагрузки.`)) return;
      }
      if (action === "vpn_toggle") {
        const cur = (state?.vpn_clients || []).find((v) => v.id === state?.vpn_client);
        if ((state?.running && state.running[state?.vpn_client]) &&
            !confirm(`Отключить VPN «${cur ? cur.name : state?.vpn_client}»? Туннель остановится, пакеты и конфиги останутся; автозапуск после перезагрузки будет снят.`)) return;
      }
      if (action === "vpn_remove") {
        const cur = (state?.vpn_clients || []).find((v) => v.id === state?.vpn_client);
        if (!confirm(`Удалить пакеты VPN «${cur ? cur.name : state?.vpn_client}»? Конфиги и профили останутся на диске, но туннель перестанет работать.`)) return;
      }
      if (action === "bot_install" && state?.installed?.bot &&
          !confirm("Обновить файлы Telegram-помощника? Сервис будет перезапущен, существующий config.json сохранится.")) return;
      if (action === "bot_config") {
        if (!confirm("Сохранить настройки и перезапустить Telegram-помощника? Токены не показываются; пустые поля останутся прежними. PC-мост будет обновлён и перезапущен.")) return;
      }
      if (action === "bot_remove") {
        if (!confirm("Удалить Telegram-помощника с роутера? Будут удалены /opt/station-bot, /etc/init.d/station-bot и их строки в sysupgrade.conf; остальные приложения не тронуты.")) return;
        botRemovePc = confirm("Удалить также PC-мост и Startup VBS на этом ПК? ОК — удалить, Отмена — оставить.");
      }
      if (action === "apps_batch") {
        const op = btn.dataset.op;
        const sel = [...selectedApps].map((id) => APPS.find((a) => a.id === id)).filter(Boolean);
        const names = sel.map((a) => a.title).join(", ");
        if (op === "install" && selectedApps.has("awg") &&
            !confirm("Установить AmneziaWG? Пакеты берутся из /tmp (шаг 3).")) return;
        if (op === "remove") {
          let msg = `Удалить пакеты выбранных приложений (${sel.length}): ${names}? Настройки и данные останутся.`;
          if (selectedApps.has("bot")) msg += " Telegram-помощник удаляется с роутера; PC-мост и Startup VBS — отдельно кнопкой в настройках помощника.";
          if (!confirm(msg)) return;
        }
        if (op === "off" && !confirm(`Отключить выбранные приложения (${sel.length}): ${names}? Пакеты останутся, автозапуск будет снят.`)) return;
        if (op === "update" && !confirm(`Обновить пакеты выбранных приложений (${sel.length})?`)) return;
      }
      const params = collectParams(btn);
      if (action === "bot_remove") params.remove_pc = botRemovePc;
      await postAction(action, params, btn);
      if (action === "bot_config") {
        ["#bot-token", "#bot-key", "#bot-secret"].forEach((sel) => { const el = $(sel); if (el) el.value = ""; });
      }
      setStatus("Операция запущена: " + (btn.textContent || action).trim());
    } catch (e) {
      setStatus(e.message, "error");
      const ce = $("#connect-error");
      if (action === "disconnect" || $("#connect-form").contains(btn)) {
        ce.hidden = false; ce.className = "notice error"; ce.textContent = e.message;
      }
    }
  });

  $("#connect-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const ce = $("#connect-error");
    ce.hidden = true;
    setStatus("Подключаюсь к роутеру…");
    try {
      const data = await api("/api/connect", {
        host: $("#f-host").value.trim(), user: $("#f-user").value.trim(), password: $("#f-pass").value,
      });
      $("#f-pass").value = "";
      render(data.state);
      setStatus("Подключено к " + data.state.host, "");
    } catch (e) {
      ce.hidden = false; ce.className = "notice error"; ce.textContent = e.message;
      setStatus("Не удалось подключиться", "error");
    }
  });

  $("#flash-confirm").addEventListener("change", updateDisabled);
  $("#f-pass").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#connect-form").requestSubmit(); });
  $("#apps").addEventListener("change", (ev) => {
    const cb = ev.target.closest("[data-app-check]");
    if (!cb) return;
    if (cb.checked) selectedApps.add(cb.dataset.appCheck); else selectedApps.delete(cb.dataset.appCheck);
    updateDisabled();
  });
  $("#apps-all").addEventListener("change", (ev) => {
    const apps = visibleApps();
    if (ev.target.checked) apps.forEach((a) => selectedApps.add(a.id)); else selectedApps.clear();
    $$("[data-app-check]").forEach((cb) => { cb.checked = selectedApps.has(cb.dataset.appCheck); });
    updateDisabled();
  });

  document.addEventListener("keydown", async (ev) => {
    if (!(ev.ctrlKey && ev.altKey && ev.shiftKey && (ev.code === "KeyT" || (ev.key || "").toLowerCase() === "t"))) return;
    ev.preventDefault();
    if (window.__ownerPromptOpen) return;
    window.__ownerPromptOpen = true;
    try {
      if (state && state.owner_mode) {
        if (!confirm("Скрыть режим владельца?")) return;
        const data = await api("/api/owner_mode", { enabled: false });
        render(data.state);
        setStatus("Режим владельца скрыт");
        return;
      }
      const code = prompt("Код владельца");
      if (!code) return;
      const data = await api("/api/owner_mode", { enabled: true, code });
      render(data.state);
      setStatus("Режим владельца включён");
    } catch (e) {
      setStatus(e.message, "error");
    } finally {
      window.__ownerPromptOpen = false;
    }
  });

  buildApps();
  updateDisabled();
  loadState();
  setInterval(loadState, 1200);
})();
