#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit checks for the Telegram helper integration (no router/network/real home files)."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("wizard_server", HERE / "server.py")
srv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(srv)


class BotConfigTests(unittest.TestCase):
    def test_platform(self):
        self.assertEqual(srv.bot_platform_error({"model": "glinet,gl-mt6000", "arch": "aarch64_cortex-a53"}), "")
        self.assertIn("Flint 2", srv.bot_platform_error({"model": "xiaomi,ax3000t", "arch": "aarch64_cortex-a53"}))
        self.assertIn("aarch64", srv.bot_platform_error({"model": "glinet,gl-mt6000", "arch": "mipsel_24kc"}))

    def test_chats(self):
        self.assertEqual(srv.parse_allowed_chats("-5369800492, 123; 456"), [-5369800492, 123, 456])
        with self.assertRaises(RuntimeError):
            srv.parse_allowed_chats("-53698, abc")

    def test_fresh_requires_secrets(self):
        with self.assertRaises(RuntimeError):
            srv.build_bot_config({}, {})
        with self.assertRaises(RuntimeError):
            srv.build_bot_config({}, {"telegram_bot_token": "123456:abcdefghijklmnopqrstuvwxyzABCDE"})
        with self.assertRaises(RuntimeError):
            srv.build_bot_config({}, {"telegram_bot_token": "123456:abcdefghijklmnopqrstuvwxyzABCDE",
                                      "deepseek_api_key": "sk-test", "allowed_chats": ""})

    def test_fresh_and_preserve_secrets(self):
        token = "123456:abcdefghijklmnopqrstuvwxyzABCDE"
        key = "sk-test-secret"
        cfg = srv.build_bot_config({}, {"telegram_bot_token": token, "deepseek_api_key": key,
                                        "allowed_chats": "-100123, 42", "model": "deepseek-flash",
                                        "control_port": "18977", "bridge_secret": ""})
        self.assertEqual(cfg["telegram_bot_token"], token)
        self.assertEqual(cfg["deepseek_api_key"], key)
        self.assertEqual(cfg["allowed_chats"], [-100123, 42])
        self.assertEqual(cfg["control_port"], 18977)
        self.assertEqual(cfg["knowledge_path"], "/opt/station-bot/knowledge.json")
        self.assertGreaterEqual(len(cfg["bridge_secret"]), 32)
        old_secret = cfg["bridge_secret"]

        # blank secret fields keep existing values, unknown keys survive; non-secret fields update
        merged = srv.build_bot_config({**cfg, "custom_key": "keep-me", "web_search": False},
                                      {"telegram_bot_token": "", "deepseek_api_key": "",
                                       "allowed_chats": "", "model": "deepseek-chat",
                                       "control_port": "19000", "bridge_secret": ""})
        self.assertEqual(merged["telegram_bot_token"], token)
        self.assertEqual(merged["deepseek_api_key"], key)
        self.assertEqual(merged["bridge_secret"], old_secret)
        self.assertEqual(merged["custom_key"], "keep-me")
        self.assertFalse(merged["web_search"])
        self.assertEqual(merged["model"], "deepseek-chat")
        self.assertEqual(merged["control_port"], 19000)
        self.assertEqual(merged["allowed_chats"], [-100123, 42])

    def test_validation(self):
        base = {"telegram_bot_token": "1:a", "deepseek_api_key": "k", "allowed_chats": "1"}
        with self.assertRaises(RuntimeError):
            srv.build_bot_config({}, {**base, "control_port": "80"})
        with self.assertRaises(RuntimeError):
            srv.build_bot_config({}, {**base, "bridge_secret": "short"})
        with self.assertRaises(RuntimeError):
            srv.build_bot_config({}, {**base, "model": "bad model"})

    def test_scrub(self):
        text = srv.bot_scrub("err 123456:abcdefghijklmnopqrstuvwxyzABCDE secret-12345",
                             ["secret-12345"])
        self.assertNotIn("secret-12345", text)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", text)
        self.assertIn("[REDACTED]", text)


class BotPcTests(unittest.TestCase):
    def test_pc_config_vbs_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env = {"LOCALAPPDATA": str(root / "Local"), "APPDATA": str(root / "Roaming")}
            with mock.patch.dict(os.environ, env, clear=False):
                d, startup = srv.bot_pc_paths()
                d.mkdir(parents=True)
                legacy_cfg = root / "legacy-config.json"
                legacy_cfg.write_text(json.dumps({"queue_dir": "B:/AI/Yandex/release-queue",
                                                  "hermes_home": "C:/Users/user/AppData/Local/hermes",
                                                  "interval_seconds": 2, "secret": "old"}), encoding="utf-8")
                startup.parent.mkdir(parents=True)
                startup.write_text(srv.bot_vbs_text(root / "legacy.exe", legacy_cfg), encoding="mbcs")
                self.assertEqual(srv.bot_pc_existing_config()["queue_dir"], "B:/AI/Yandex/release-queue")

                cfg = srv.build_bot_config({}, {"telegram_bot_token": "1:a", "deepseek_api_key": "k",
                                                "allowed_chats": "42", "bridge_secret": "new-secret-123"})
                srv.STATE["host"] = "192.168.0.1"
                pc = srv.bot_pc_config(srv.bot_pc_existing_config(), cfg)
                self.assertEqual(pc["secret"], "new-secret-123")
                self.assertEqual(pc["router_url"], "http://192.168.0.1:18977")
                self.assertEqual(pc["queue_dir"], "B:/AI/Yandex/release-queue")
                self.assertEqual(pc["hermes_home"], "C:/Users/user/AppData/Local/hermes")

                (d / "station-router-bridge.exe").write_bytes(b"MZ")
                (d / "bridge_config.json").write_text(json.dumps(pc), encoding="utf-8")
                startup.write_text(srv.bot_vbs_text(d / "station-router-bridge.exe", d / "bridge_config.json"),
                                   encoding="mbcs")
                st = srv.bot_pc_status()
                self.assertTrue(st["installed"])
                self.assertTrue(st["startup"])

                other_startup = startup.parent / "OtherApp.vbs"
                other_startup.write_text("keep", encoding="utf-8")
                other_local = d.parent / "keep.txt"
                other_local.write_text("keep", encoding="utf-8")
                removed = srv.remove_pc_bridge_files(stop_process=False)
                self.assertFalse(startup.exists())
                self.assertFalse(d.exists())
                self.assertTrue(other_startup.exists())
                self.assertTrue(other_local.exists())
                self.assertTrue(any("StationRouterBridge.vbs" in x for x in removed))

    def test_assets(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old = srv.REPO
            try:
                srv.REPO = root
                self.assertIn("station-bot", srv.bot_assets_error())
                (root / "station-bot" / "init.d").mkdir(parents=True)
                for rel in ("station-bot/station-bot", "station-bot/knowledge.json",
                            "station-bot/init.d/station-bot", "station-bot/station-router-bridge.exe"):
                    (root / rel).write_bytes(b"x")
                self.assertEqual(srv.bot_assets_error(), "")
            finally:
                srv.REPO = old


class BotScopeTests(unittest.TestCase):
    def test_persist_paths_only_bot(self):
        self.assertEqual(srv.BOT_PERSIST, ["/opt/station-bot", "/etc/init.d/station-bot"])
        self.assertNotIn("/root/scripts", srv.BOT_PERSIST)
        self.assertNotIn("/etc/config", srv.BOT_PERSIST)

    def test_remove_cmd_scope(self):
        cmd = srv.bot_remove_cmd()
        self.assertIn("/opt/station-bot", cmd)
        self.assertIn("/etc/init.d/station-bot", cmd)
        self.assertIn("grep -vxF", cmd)
        for foreign in ("transmission", "adguard", "tailscale", "samba", "minidlna", "nginx", "/root/scripts"):
            self.assertNotIn(foreign, cmd)
        self.assertNotIn("rm -rf /etc", cmd)

    def test_owner_gate_and_hash(self):
        import hashlib
        self.assertEqual(hashlib.sha256(b"Flint2-Owner-7vK9").hexdigest(), srv.OWNER_HASH)
        old = srv.STATE.get("owner_mode")
        try:
            srv.STATE["owner_mode"] = False
            for action, params in (("bot_check", {}), ("bot_install", {}), ("bot_config", {}),
                                   ("bot_remove", {}), ("app_toggle", {"app": "bot"}),
                                   ("apps_batch", {"op": "install", "apps": ["bot"]})):
                with self.assertRaises(RuntimeError):
                    srv.dispatch(action, params)
        finally:
            srv.STATE["owner_mode"] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
