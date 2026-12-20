import os
import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import automation
import durable
import extras
import kickyt
import media


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(kickyt.DEFAULTS, channel="first", channels=["second"],
                        channel_settings={"second": {"privacy": "unlisted"}},
                        grace_minutes=0, thumbnail="", min_free_gb=0)
        self.profiles = extras.channels(self.cfg)
        self.source = dict(id="42", _channel_id=7, _end=datetime.now(timezone.utc),
                           duration=3, title="Test")

    def test_history_and_isolation(self):
        for cfg in self.profiles:
            with patch.object(kickyt, "finished_vods", return_value=[]):
                kickyt.discover(cfg, self.root)
            marker = automation.watch_marker(self.root, cfg)
            os.utime(marker, (time.time()-60,)*2)
        old = dict(self.source, id="3", _end=datetime.fromtimestamp(0, timezone.utc))
        with patch.object(kickyt, "finished_vods", return_value=[old, self.source]):
            kickyt.discover(self.profiles[1], self.root)
        self.assertEqual(kickyt.read_meta(self.root / "vod_3")["state"], "skipped")
        d = self.root / "vod_42"
        kickyt.advance_queue(self.profiles[0], self.root)
        self.assertEqual(kickyt.read_meta(d)["state"], "queued")
        kickyt.advance_queue(self.profiles[1], self.root)
        meta = kickyt.read_meta(d)
        self.assertEqual(meta["state"], "download")
        self.assertEqual(kickyt.bound_config(dict(self.cfg, privacy="public"), meta)["privacy"], "unlisted")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg gerekli")
    @patch.object(kickyt, "account_id", return_value="owner")
    def test_restart_to_verified_cleanup(self, account):
        cfg = self.profiles[0]
        d = kickyt.queue_vod(self.root, self.source, cfg=cfg)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=60",
                        "-f", "lavfi", "-i", "sine", "-t", "3", "-c:v", "libx264", "-threads", "1",
                        "-g", "60", "-c:a", "aac", "-f", "hls", "-hls_time", "1",
                        str(self.root / "list.m3u8")], check=True)
        def local(url):
            return (self.root / url.split("/")[-1]).read_bytes(), url
        client = Mock()
        client().channels().list().execute.return_value = {
            "items": [{"id": "owner", "status": {"longUploadsStatus": "allowed"}}]}
        with patch.object(kickyt, "youtube_client", client), \
                patch.object(media, "_get", local), patch.object(kickyt, "download_size", return_value=1), \
                patch.object(kickyt, "kick_json", return_value={"data": {"recording_url": "https://test/list.m3u8"}}):
            kickyt.download(d, cfg)
        response = client().videos().list().execute
        response.return_value = {"items": []}
        with patch.object(kickyt, "BASE", self.root), patch.object(kickyt, "youtube_client", client), \
                patch.object(kickyt, "upload_file", return_value="remote") as upload:
            kickyt.upload_cycle(self.profiles, self.root)
            self.assertEqual(kickyt.read_meta(d)["state"], "verifying")
            self.assertTrue((d / "ham_1.ts").exists())
            (d / "meta.json").unlink()
            durable.recover(self.root)
            meta = kickyt.read_meta(d)
            meta["verify_after"] = 0
            kickyt.write_meta(d, meta)
            response.return_value = {"items": [{"id": "remote", "snippet": {"channelId": "owner"}, "status": {"privacyStatus": "private", "uploadStatus": "processed"},
                                                 "contentDetails":{"duration":"PT3S"}, "fileDetails":{"fileSize":str((d/"video_00.mp4").stat().st_size)}, "processingDetails": {"processingStatus": "succeeded"}}]}
            kickyt.upload_cycle(self.profiles, self.root)
            self.assertEqual(kickyt.read_meta(d)["state"], "done")
            self.assertFalse(any(d.glob("*.mp4")))
            self.assertFalse(any(d.glob("*.ts")))
            upload.assert_called_once()

    def test_cli_login_cannot_interrupt_worker(self):
        with patch.object(kickyt, "BASE", self.root), patch.object(kickyt, "auth") as auth:
            with durable.worker_lock(self.root / kickyt.DEFAULTS["data_dir"]), self.assertRaises(RuntimeError):
                kickyt.locked_auth()
            auth.assert_not_called()
            kickyt.locked_auth()
            auth.assert_called_once()

    def test_wrong_youtube_identity_stops_before_transfer(self):
        with patch.object(kickyt, "TOKEN", self.root / "token.json"):
            kickyt.TOKEN.write_text('{"kickyt_account":"original"}')
            job = kickyt.queue_vod(self.root, self.source, "merged", self.cfg)
            kickyt.TOKEN.write_text('{"kickyt_account":"other"}')
            with patch.object(durable, "process") as send, self.assertRaisesRegex(RuntimeError, "hesabı"):
                kickyt.process(job, self.cfg)
            send.assert_not_called()

    def test_token_save_is_atomic_for_missing_grants(self):
        from google.oauth2.credentials import Credentials
        with patch.object(kickyt, "TOKEN", self.root / "token.json"):
            good = Credentials("mock", refresh_token="local", scopes=kickyt.SCOPES)
            kickyt.save_token(good, "first")
            for scopes, identity in [([], "second"), (kickyt.SCOPES, None)]:
                with self.assertRaises(RuntimeError):
                    kickyt.save_token(Credentials("mock", refresh_token="local", scopes=scopes), identity)
            self.assertEqual(kickyt.account_id(), "first")

    def test_real_process_exit_releases_lock_and_restores_mirror(self):
        import sys
        script = """
import os, sys, durable
from pathlib import Path
root = Path(sys.argv[1])
with durable.worker_lock(root):
    d = root / 'job'
    d.mkdir()
    durable.write_meta(d, dict(state='done', uploaded={'video_00.mp4':'VID'}))
    (d / 'meta.json').unlink()
    os._exit(71)
"""
        result = subprocess.run([sys.executable, "-c", script, str(self.root)],
                                cwd=Path(__file__).parent, timeout=15)
        self.assertEqual(result.returncode, 71)
        with durable.worker_lock(self.root):
            durable.recover(self.root)
            self.assertEqual(durable.read_meta(self.root / "job")["uploaded"], {"video_00.mp4": "VID"})
            self.assertTrue((self.root / "job/meta.json").exists())

    def test_local_panel_http(self):
        import http.client
        import json
        import threading
        import ui
        with ui.ThreadingHTTPServer(("127.0.0.1", 0), ui.Handler) as server, \
                patch.object(ui, "PORT", server.server_port), patch.object(ui, "BASE", self.root), \
                patch.object(kickyt, "TOKEN", self.root / "token.json"):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request("GET", "/")
                self.assertIn(b"p2mount", connection.getresponse().read())
                connection.request("GET", "/state")
                state = json.loads(connection.getresponse().read())
                self.assertFalse(state["running"])
                self.assertFalse(state["token"])
                connection.request("POST", "/start", body=b"{}", headers={"X-Kickyt": "1"})
                self.assertEqual(connection.getresponse().status, 400)
                self.assertFalse(ui.running("worker"))
            finally:
                connection.close()
                server.shutdown()
                thread.join(timeout=3)
