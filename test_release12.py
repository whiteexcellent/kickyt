"""Offline release gates. Actual short clip and Google client, local HTTP transport stub."""
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from googleapiclient.discovery import build
import httplib2
import durable, kickyt, safe_logs, ui, youtube_check
from test_upload import Server


class ClipServer(Server):
    def request(self, uri, method="GET", body=None, headers=None, **kwargs):
        if method == "GET":
            if "/channels?" in uri:
                item = {"id":"owner", "status":{"longUploadsStatus":"eligible"}}
            elif "/videos?" in uri:
                item = {"id":"VID", "snippet":{"channelId":"owner"},
                        "status":{"privacyStatus":"private","uploadStatus":"processed"},
                        "processingDetails":{"processingStatus":"succeeded"}}
            else:
                raise AssertionError(uri)
            return httplib2.Response({"status":"200"}), json.dumps({"items":[item]}).encode()
        if method == "POST":
            self.privacy = json.loads(body)["status"]["privacyStatus"]
        return super().request(uri, method, body, headers, **kwargs)


class Release12(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(temp).resolve()
        self.root = self.base / "kayitlar"
        self.root.mkdir()
        for obj in (ui,kickyt):
            self.enterContext(patch.object(obj,"BASE",self.base))
        self.enterContext(patch.object(kickyt,"TOKEN",self.base / "token.json"))
        self.enterContext(patch.dict(ui.jobs,clear=True))
        (self.base / "config.json").write_text(json.dumps(dict(channel="demo",privacy="public",
            min_free_gb=0,thumbnail="",video_encoder="cpu")))

    def test_pagination_and_private_diagnostics(self):
        for i in range(32):
            d=self.root/str(i)
            d.mkdir()
            durable.write_meta(d,dict(title="private-title",state="done",uploaded={}, error="Bearer hidden-value"))
        first,second=ui.state(),ui.state(99)
        self.assertEqual((len(first["videos"]),len(second["videos"]),second["page"]),(30,2,2))
        self.assertNotIn("hidden-value",json.dumps(first))
        self.assertNotIn("private-title",json.dumps(ui.action("diagnostics",{})))
        ui.action("upload-pause",{"paused":True})
        self.assertTrue(ui.state()["upload_paused"])
        ui.action("upload-pause",{"paused":False})
        self.assertFalse(ui.state()["upload_paused"])

    def test_restore_button(self):
        folder=self.root/"demo"
        folder.mkdir()
        durable.write_meta(folder,dict(state="queued",uploaded={}))
        ui.action("queue-backup",{})
        (self.root/durable.DATABASE).write_bytes(b"x"*8192)
        self.assertTrue(ui.state()["queue_error"])
        with self.assertRaises(ValueError):
            ui.action("queue-restore",{})
        ui.action("queue-restore",{"confirm":True})
        self.assertEqual(ui.state()["videos"][0]["state"],"needs_review")

    def test_log_rotation_and_redaction(self):
        path=self.base/"worker.out"
        secret=b'Bearer not-for-logs https://example.invalid/?upload_id=do-not-print\n'
        safe_logs.drain(io.BytesIO(secret),path)
        self.assertNotIn(b"not-for-logs",path.read_bytes())
        self.assertNotIn(b"do-not-print",path.read_bytes())
        from contextlib import closing
        with closing(safe_logs.handler(path)) as sink:
            self.assertGreater(sink.maxBytes,0)
            self.assertEqual(sink.backupCount,3)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg")
    def test_clip_to_private_verified_no_network(self):
        d=self.root/"vod_clip"
        d.mkdir()
        src=youtube_check._sample(d).rename(d/"video_00.mp4")
        durable.write_meta(d,dict(state="done",title="clip",selected_channel="demo",uploaded={}))
        server=ClipServer()
        client=build("youtube","v3",http=server,static_discovery=True)
        with patch.object(kickyt,"account_id",return_value="owner"), patch.object(kickyt,"youtube_client",return_value=client):
            result=ui.action("p2/clip",dict(key="vod_clip/video_00.mp4",start=0.5,end=3.5,
                normalize=True,private_upload=True,confirm=True))
            output=self.root/result["file"]
            cfg=ui.config()
            for _ in range(2):
                kickyt.upload_cycle([cfg],self.root)
            task=durable.read_meta(output.parent)
            self.assertEqual(task["state"],"done",task.get("error"))
            self.assertEqual(task["verified"],{"video_00.mp4":"VID"})
            self.assertEqual((server.sessions,server.privacy,server.got),(1,"private",output.stat().st_size))
            self.assertTrue(src.exists())
