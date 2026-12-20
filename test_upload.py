import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httplib2
from googleapiclient.discovery import build

import kickyt
import ui


class Server(httplib2.Http):
    """YouTube'un devam ettirilebilir yükleme protokolünü taklit eder."""

    def __init__(self, fail=None, expired=()):
        super().__init__()
        self.got, self.sessions, self.puts, self.fail, self.expired = 0, 0, 0, fail, set(expired)

    def request(self, uri, method="GET", body=None, headers=None, **kw):
        if method == "POST":
            self.sessions += 1
            self.got = 0
            return httplib2.Response({"status": "200", "location": f"https://up/{self.sessions}"}), b""
        if uri in self.expired:
            return httplib2.Response({"status": "404"}), b"{}"
        total = int(headers["Content-Range"].split("/")[1])
        if not headers["Content-Range"].startswith("bytes */"):
            self.puts += 1
            if self.fail and self.fail[0] == self.puts:
                raise self.fail[1]
            self.got += len(body.read() if hasattr(body, "read") else body)
        if self.got == total:
            return httplib2.Response({"status": "200"}), json.dumps({"id": "VID"}).encode()
        head = {"status": "308"}
        if self.got:
            head["range"] = f"bytes=0-{self.got - 1}"
        return httplib2.Response(head), b""


class UploadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name) / "task"
        self.dir.mkdir()
        self.video = self.dir / "video_00.mp4"
        self.video.write_bytes(b"x" * (20 * 1024 * 1024))
        sleep = patch.object(kickyt.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def upload(self, server, **kw):
        yt = build("youtube", "v3", http=server)
        return kickyt.upload_file(yt, self.video, "t", kickyt.DEFAULTS, "d", **kw)

    def test_dns_error_is_retried_in_same_session(self):
        server = Server(fail=(2, httplib2.ServerNotFoundError("dns")))
        self.assertEqual(self.upload(server), "VID")
        self.assertEqual((server.sessions, server.puts), (1, 4))

    def test_interrupted_upload_releases_file(self):
        server = Server(fail=(2, KeyboardInterrupt()))
        try:
            self.upload(server)
        except KeyboardInterrupt:
            # Windows must allow deletion even while the traceback holds the request.
            self.video.unlink()
        else:
            self.fail("Expected an interrupted upload")

    def test_resume_after_restart(self):
        server = Server(fail=(2, KeyboardInterrupt()))
        saved = []
        with self.assertRaises(KeyboardInterrupt):
            self.upload(server, on_update=lambda s, p: saved.append(s))
        self.assertEqual(self.upload(server, session=saved[-1]), "VID")
        self.assertEqual((server.sessions, server.puts), (1, 4))

    def test_expired_session_starts_again(self):
        server = Server(expired=["https://up/old"])
        session = {"uri": "https://up/old", "size": self.video.stat().st_size}
        self.assertEqual(self.upload(server, session=session), "VID")
        self.assertEqual(server.sessions, 1)

    def test_bad_download_does_not_block(self):
        cfg = dict(kickyt.DEFAULTS, channel="x")
        for i in "12":
            (self.dir / i).mkdir()
            kickyt.write_meta(self.dir / i, {"state": "download", "id": i})
        with patch.object(kickyt, "download", side_effect=RuntimeError("bozuk")) as download:
            for _ in range(2):
                kickyt.try_download(self.dir / "1", cfg)
                kickyt.try_download(self.dir / "2", cfg)
        self.assertEqual(download.call_count, 2)
        self.assertEqual(kickyt.read_meta(self.dir / "1")["error"], "bozuk")

    def test_episode_only_written_when_changed(self):
        data = dict(channel="x", title="t", description="d", privacy="private", mode="vod",
                    keep_files=False, backup_dir="", next="3", next_was="3")
        with patch.object(ui, "BASE", self.dir):
            (self.dir / "bolum.txt").write_text("5")
            ui.save(data)
            self.assertEqual((self.dir / "bolum.txt").read_text(), "5")
            ui.save({**data, "next": "9"})
            self.assertEqual((self.dir / "bolum.txt").read_text(), "9")

    @patch.object(kickyt, "account_id", return_value="owner")
    def test_backup_failure_keeps_file(self, account):
        kickyt.write_meta(self.dir, {"state": "merged", "youtube_account": "owner", "selected_privacy": "private", "title": "t", "date": "d", "episode": 1,
                                     "uploaded": {"video_00.mp4": "VID"}})
        cfg = dict(kickyt.DEFAULTS, channel="x", backup_dir=str(self.dir / "yok"))
        with self.assertRaises(RuntimeError):
            kickyt.process(self.dir, cfg)
        self.assertEqual(kickyt.read_meta(self.dir)["state"], "backup")
        self.assertTrue(self.video.exists())
        from unittest.mock import Mock
        client = Mock()
        client().videos().list().execute.return_value = {"items": [{"id": "VID",
            "snippet": {"channelId": "owner"}, "status": {"privacyStatus": "private", "uploadStatus": "processed"}, "processingDetails": {"processingStatus": "succeeded"}}]}
        kickyt.process(self.dir, dict(cfg, backup_dir=""), client)
        self.assertEqual(kickyt.read_meta(self.dir)["state"], "done")


if __name__ == "__main__":
    unittest.main()
