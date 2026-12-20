import json
import base64
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import desktop
import ui


class DesktopTests(unittest.TestCase):
    def test_frozen_worker_and_login_commands(self):
        exe = r"C:\Program Files\KickYT\KickYT.exe"
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", exe):
            self.assertEqual(desktop.launch_command(True), [exe, "--worker"])
            self.assertEqual(desktop.login_command("panel"), f'"{exe}" --background')
            self.assertEqual(desktop.login_command("monitor"), f'"{exe}" --background --monitor')
            with self.assertRaises(ValueError):
                desktop.login_command("arbitrary")

    def test_registry_opt_in_and_remove(self):
        registry = MagicMock()
        with patch.dict(sys.modules, winreg=registry), patch.object(desktop, "login_mode", return_value="off"):
            desktop.set_login("off")
            registry.CreateKeyEx.assert_not_called()
            desktop.set_login("panel")
            self.assertEqual(registry.SetValueEx.call_args.args[-1], desktop.login_command("panel"))
            self.assertIs(registry.CreateKeyEx.call_args.args[0], registry.HKEY_CURRENT_USER)
        with patch.dict(sys.modules, winreg=registry), patch.object(desktop, "login_mode", return_value="panel"):
            desktop.set_login("off")
            registry.DeleteValue.assert_called_once()
        with patch.object(desktop, "login_mode", return_value="other"), self.assertRaises(ValueError):
            desktop.set_login("off")

    def test_worker_dispatch(self):
        with patch.object(sys, "argv", ["kickyt.exe", "--worker", "son"]), patch.object(ui.kickyt, "main") as worker:
            ui.main()
            worker.assert_called_once()
            self.assertEqual(sys.argv, ["kickyt.exe", "son"])

    def test_panel_assembly(self):
        page = ui.panel_bytes()
        for marker in (b'p2mount', b'onP2State', b'manual_vods', b'needs_review', b'loginHint'):
            self.assertIn(marker, page)
        self.assertNotIn(b"<!-- P2 -->", page)

    def test_profile_and_atomic_settings(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ui, "BASE", Path(folder)):
            data = dict(channel="Demo", title="t", description="d", privacy="public", mode="vod",
                        keep_files=True, backup_dir="", next="3", next_was="3", min_free_gb="2.5",
                        max_storage_gb="10", archive_pages="5", manual_vods="123\n456",
                        channel_settings='{"demo":{"privacy":"private"}}')
            ui.save(data)
            state = ui.state()
            self.assertEqual(state["config"]["manual_vods"], ["123", "456"])
            self.assertEqual(state["active"]["privacy"], "private")
            self.assertEqual(state["active"]["min_free_gb"], 2.5)
            for invalid in (dict(channel_settings='{"demo":{"thumbnail":"token.json"}}'),
                            dict(archive_pages="0"), dict(min_free_gb="-2")):
                with self.assertRaises(ValueError):
                    ui.save({**data, **invalid})
                self.assertEqual(ui.config(), state["config"])

    def test_enqueue_effective_visibility(self):
        cfg = dict(ui.kickyt.DEFAULTS, channel="Demo", privacy="public",
                   channel_settings={"demo": {"privacy": "private"}})
        with patch.object(ui, "config", return_value=cfg), patch.object(ui, "token_problem", return_value=""), \
                patch.object(ui.kickyt, "select_vods") as select:
            with self.assertRaises(ValueError):
                ui.enqueue(dict(channel="demo", privacy="public", ids=["1"]))
            ui.enqueue(dict(channel="demo", privacy="private", ids=["1"]))
            self.assertEqual(select.call_args.args[0]["privacy"], "private")

    def test_old_scopes_and_malformed_token_block_monitoring(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ui, "BASE", Path(folder)), \
                patch.object(ui.kickyt, "TOKEN", Path(folder) / "token.json"), \
                patch.object(ui.kickyt, "SECRETS", Path(folder) / "client_secret.json"), \
                patch.object(ui.desktop, "set_login") as login, patch.object(ui.subprocess, "Popen") as spawn:
            (ui.BASE / "config.json").write_text('{"channel":"test"}')
            for raw in ("bad", "[]", json.dumps(dict(scopes=ui.kickyt.SCOPES[:1]))):
                ui.kickyt.TOKEN.write_text(raw)
                self.assertFalse(ui.state()["token"])
                self.assertIn("giriş", ui.state()["token_issue"])
                for name in ("start", "latest", "queue", "login"):
                    with self.assertRaises(ValueError):
                        ui.action(name, {"mode": "monitor"})
            login.assert_not_called()
            spawn.assert_not_called()
            token = dict(scopes=ui.kickyt.SCOPES, refresh_token="mock", client_id="first", client_secret="x")
            ui.kickyt.TOKEN.write_text(json.dumps(token))
            self.assertFalse(ui.state()["token"])
            self.assertIn("kanal kimliği", ui.state()["token_issue"])
            with self.assertRaisesRegex(ValueError, "kanal kimliği"):
                ui.action("start", {})
            token["kickyt_account"] = "UC-demo"
            ui.kickyt.TOKEN.write_text(json.dumps(token))
            self.assertTrue(ui.state()["token"])
            ui.kickyt.SECRETS.write_text('{"installed":{"client_id":"second"}}')
            self.assertFalse(ui.state()["token"])

    def test_auth_and_worker_exclude_each_other(self):
        with patch.object(ui, "config", return_value=dict(ui.kickyt.DEFAULTS, channel="demo")), \
                patch.object(ui.subprocess, "Popen") as spawn, patch.object(ui, "running") as running:
            for active in ("worker", "auth"):
                running.side_effect = lambda name: name == active
                for name in ("auth", "secret"):
                    with self.assertRaisesRegex(ValueError, "Hesap"):
                        ui.action(name, {})
            for name in ("start", "latest", "queue"):
                with self.assertRaisesRegex(ValueError, "giriş"):
                    ui.action(name, {})
            spawn.assert_not_called()

    def test_cli_worker_prevents_secret_replacement(self):
        secret = dict(installed=dict(client_id="a", client_secret="b", auth_uri="c", token_uri="d"))
        data = {"data": base64.b64encode(json.dumps(secret).encode()).decode()}
        with tempfile.TemporaryDirectory() as folder, patch.object(ui, "BASE", Path(folder)), \
                patch.object(ui.kickyt, "SECRETS", Path(folder) / "client_secret.json"):
            with ui.durable.worker_lock(ui.BASE / ui.config()["data_dir"]):
                with self.assertRaises(RuntimeError):
                    ui.action("secret", data)
                self.assertFalse(ui.kickyt.SECRETS.exists())
            ui.action("secret", data)
            self.assertEqual(ui.kickyt.read_client(), secret)
            if __import__("sys").platform == "win32":
                self.assertTrue(ui.kickyt.SECRETS.read_text().startswith("dpapi:v1:"))
            with ui.durable.worker_lock(ui.BASE / ui.config()["data_dir"]), patch.object(ui.subprocess, "Popen") as spawn:
                with self.assertRaises(RuntimeError):
                    ui.action("auth", {})
                spawn.assert_not_called()

    def test_cover_problem_shown_per_video(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ui, "BASE", Path(folder)), \
                patch.object(ui.automation, "thumbnail_errors", return_value={"vid": "bekliyor"}):
            job = ui.BASE / ui.config()["data_dir"] / "vod_1"
            job.mkdir(parents=True)
            ui.kickyt.write_meta(job, {"state": "done", "uploaded": {"video.mp4": "vid"}})
            self.assertEqual(ui.state()["videos"][0]["thumbnail_error"], "bekliyor")


    def test_live_preserves_other_channels(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ui, "BASE", Path(folder)):
            config = ui.BASE / "config.json"
            original = json.dumps({"channel":"demo","channels":["other"],"mode":"vod"})
            config.write_text(original)
            data = dict(channel="demo", title="t", description="d", privacy="private", mode="record",
                        keep_files=True, backup_dir="", next="3", next_was="3")
            ui.save(data)
            cfg = ui.config()
            self.assertEqual(cfg["channels"], ["other"])
            self.assertEqual([c["mode"] for c in ui.extras.channels(cfg)], ["record","vod"])
