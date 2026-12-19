import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import httplib2
from googleapiclient.discovery import build

import kickyt
import youtube_check as check


class OfflineYouTube(httplib2.Http):
    """Uses the same discovery, media upload and JSON parsing as production."""
    def __init__(self):
        super().__init__()
        self.posts = []
        self.channel = "channelA"
        self.video = {"id": "vid", "snippet": {"channelId": self.channel},
                      "status": {"privacyStatus": "private", "uploadStatus": "processed"},
                      "processingDetails": {"processingStatus": "succeeded"}}
        self.interrupt = False

    def request(self, uri, method="GET", body=None, **kwargs):
        path = urlsplit(uri).path
        headers = {"status": "200"}
        if method == "GET" and path.endswith("/channels"):
            data = {"items": [{"id": self.channel}]}
        elif method == "POST" and path.endswith("/videos"):
            self.posts.append(json.loads(body))
            headers["location"] = "https://test.invalid/upload_here"
            data = {}
        elif method == "PUT" and path == "/upload_here":
            if self.interrupt:
                raise KeyboardInterrupt
            data = {"id": "vid"}
        elif method == "GET" and path.endswith("/videos"):
            data = {"items": [self.video]}
        else:
            raise AssertionError("Unexpected transport")
        return httplib2.Response(headers), json.dumps(data).encode()


class PrivateCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.server = OfflineYouTube()
        self.client = build("youtube", "v3", http=self.server, static_discovery=True)
        for key, value in (("BASE", self.folder), ("TOKEN", self.folder / "token.json"),
                           ("SECRETS", self.folder / "client_secret.json")):
            self.enterContext(patch.object(kickyt, key, value))
        kickyt.TOKEN.write_text(json.dumps(dict(kickyt_account="channelA", refresh_token="mock",
                                               client_id="mock", client_secret="mock", scopes=kickyt.SCOPES)))
        (self.folder / "config.json").write_text('{"privacy":"public"}')
        self.connection = self.enterContext(patch.object(kickyt, "youtube_client", return_value=self.client))
        sample = self.folder / "local.mp4"
        sample.write_bytes(b"mock")
        self.enterContext(patch.object(check, "_sample", return_value=sample))
        self.enterContext(patch.object(check.time, "sleep"))
        self.console = self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_no_upload_without_explicit_action(self):
        self.assertEqual(check.main([]), 0)
        self.assertEqual(check.main(["--verify"]), 1)
        self.connection.assert_not_called()
        self.assertFalse((self.folder / "youtube-check.sqlite3").exists())

    def test_private_upload_and_repeat_uses_production_api_once(self):
        for arg in ["--upload-private", "--upload-private", "--verify"]:
            self.assertEqual(check.main([arg]), 0, self.console.getvalue())
        self.assertEqual(len(self.server.posts), 1)
        self.assertEqual(self.server.posts[0]["status"]["privacyStatus"], "private")

    def test_revalidate_public_or_changed_owner(self):
        self.server.video["status"]["privacyStatus"] = "public"
        self.assertEqual(check.main(["--upload-private"]), 1)
        self.assertIn("Gizlilik", self.console.getvalue())
        self.server.video["status"]["privacyStatus"] = "private"
        self.server.video["snippet"]["channelId"] = "channelB"
        self.assertEqual(check.main(["--verify"]), 1)
        self.assertEqual(len(self.server.posts), 1)

    def test_processing_pending_then_verified(self):
        self.server.video["processingDetails"]["processingStatus"] = "processing"
        self.assertEqual(check.main(["--upload-private"]), 2)
        self.server.video["processingDetails"]["processingStatus"] = "succeeded"
        self.assertEqual(check.main(["--verify"]), 0)
        self.assertEqual(len(self.server.posts), 1)

    def test_no_duplicate_after_interrupted_upload(self):
        self.server.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            check.main(["--upload-private"])
        self.assertEqual(check.main(["--upload-private"]), 1)
        self.assertIn("belirsiz", self.console.getvalue())
        self.assertEqual(len(self.server.posts), 1)

    def test_guard_wrong_account_and_blocked_worker(self):
        self.server.channel = "channelB"
        self.assertEqual(check.main(["--upload-private"]), 1)
        self.server.channel = "channelA"
        with check.durable.worker_lock(self.folder / kickyt.DEFAULTS["data_dir"]):
            self.assertEqual(check.main(["--upload-private"]), 1)
        self.assertEqual(self.server.posts, [])

    def test_no_credential_in_error_output(self):
        self.connection.side_effect = ValueError("sensitive-token")
        self.assertEqual(check.main(["--upload-private"]), 1)
        self.assertNotIn("sensitive-token", self.console.getvalue())


    def test_evidence_reopen_and_revalidate_without_second_upload(self):
        self.assertEqual(check.main(["--upload-private"]), 0)
        self.assertEqual(check.main(["--verify"]), 0)
        self.assertEqual(len(self.server.posts), 1)
        self.server.video["status"]["privacyStatus"] = "public"
        self.assertEqual(check.main(["--verify"]), 1)
        self.connection.reset_mock()
        kickyt.TOKEN.unlink()
        self.assertEqual(check.main(["--evidence"]), 0)
        self.connection.assert_not_called()
        summary = json.loads(self.console.getvalue().splitlines()[-1])
        self.assertEqual(summary["counts"]["upload_intent"], 1)
        self.assertEqual(summary["counts"]["recheck"], 2)
        self.assertEqual(summary["counts"]["verified_private"], 2)
        self.assertNotEqual(summary["last_event"], "verified_private")
        self.assertNotIn("channelA", json.dumps(summary))

    def test_evidence_never_creates_database(self):
        self.assertEqual(check.main(["--evidence"]), 1)
        self.assertFalse((self.folder / "youtube-check.sqlite3").exists())
        self.connection.assert_not_called()


class SampleTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg gerekli")
    def test_actual_synthetic_fixture(self):
        with tempfile.TemporaryDirectory() as folder:
            path = check._sample(Path(folder))
            info = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)]))
            streams = {s["codec_type"]: s for s in info["streams"]}
            self.assertEqual(streams["video"]["avg_frame_rate"], "60/1")
            self.assertEqual(float(streams["video"]["duration"]), 4)
            self.assertEqual(streams["audio"]["codec_name"], "aac")
