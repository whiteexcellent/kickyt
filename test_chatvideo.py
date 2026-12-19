import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import automation
import chat_capture as chat
import extras
import overlay


class ChatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "vod_42"
        self.folder.mkdir()
        self.cfg = {"channel":"demo", "capture_chat":True, "min_free_gb":0}
        self.meta = dict(id="42", selected_channel="demo", channel_id=5, end_ts=1800000030,
                         duration=30, state="done", capture_chat=True)
        self.db = chat._connect(self.root)
        self.addCleanup(self.db.close)
        chat._register(self.db, self.folder, self.meta, self.cfg)

    def record(self):
        return self.db.execute("SELECT * FROM progress WHERE job='vod_42'").fetchone()

    def msg(self, mid, offset):
        return dict(id=mid, sender={"username":"Ada"}, content="Merhaba",
                    created_at=chat.datetime.fromtimestamp(1800000000+offset, chat.timezone.utc).isoformat())

    def page(self, rows, channel=5):
        with patch.object(chat, "_fetch", return_value={"data":{"messages":rows,"channel_id":channel}}):
            chat._page(self.db, self.record(), self.root, self.cfg)

    def test_channel_scope_resume_dedup_and_offsets(self):
        self.page([self.msg("before",-1), self.msg("a",2), self.msg("b",17)])
        self.assertEqual(self.record()["count"], 2)
        with chat.closing(chat._connect(self.root)) as other:
            self.assertEqual(other.execute("SELECT stamp FROM progress").fetchone()[0],1800000017000)
        self.page([self.msg("b",17), self.msg("after",31)])
        self.assertEqual(self.record()["count"], 2)
        self.assertEqual(self.record()["state"], "done")
        self.assertIn("2 mesaj", chat.status(self.folder))
        names = {"video_00.mp4":"first.mp4","video_01.mp4":"second.mp4"}
        (self.folder / "first.mp4").touch()
        with patch.object(extras, "_duration", return_value=15):
            body = chat.stored(self.folder/"second.mp4", dict(self.meta,retained_names=names), 15)
        self.assertEqual(json.loads(body)[0]["offset_ms"], 2000)
        with self.assertRaises(ValueError):
            chat.stored(self.folder/"video_00.mp4", dict(self.meta,selected_channel="other"), 15)
        with self.assertRaises(ValueError):
            chat._rows({"data":{"messages":[],"channel_id":20}}, "5", 0, 1000)

    def test_denial_rate_limit_quota_and_disable(self):
        with patch.object(chat,"_fetch") as get:
            profiles = [dict(self.cfg,capture_chat=False)]
            chat.start(self.root,profiles)
            chat.drain(self.root,profiles)
            get.assert_not_called()
            with patch.object(automation,"require_space", side_effect=automation.DiskFull("low")):
                chat._attempt(self.db, self.record(), self.root, self.cfg)
            get.assert_not_called()
            get.side_effect = chat.SlowDown(500)
            chat._attempt(self.db,self.record(),self.root,self.cfg)
            self.assertGreater(self.record()["due"],chat.time.time()+490)
            get.side_effect = chat.Denied()
            chat._attempt(self.db,self.record(),self.root,self.cfg)
            self.assertEqual(self.record()["state"],"blocked")

    def test_worker_collects_opted_in_job_without_replaying_disabled_job(self):
        import durable
        from threading import Event
        durable.write_meta(self.folder, self.meta)
        other = self.root / "vod_43"
        other.mkdir()
        durable.write_meta(other,dict(self.meta,id="43",capture_chat=False))
        ready = Event()
        def fetch(url):
            ready.set()
            return {"data":{"messages":[self.msg("a",1),self.msg("past",31)]}}
        with patch.object(chat,"_fetch",side_effect=fetch) as request:
            stop = chat.start(self.root,[self.cfg])
            try:
                self.assertTrue(ready.wait(3))
                chat.drain(self.root,[self.cfg],timeout=4)
            finally:
                stop.set()
            request.assert_called_once()
            self.assertIn("kick.com/api/v2/chat/5?",request.call_args.args[0])
            self.assertEqual(self.record()["state"],"done")
            self.assertEqual(self.db.execute("SELECT count(*) FROM progress").fetchone()[0],1)

    def test_stale_pages_stop_after_three(self):
        self.page([self.msg("a",2)])
        for _ in range(3):
            self.page([self.msg("a",2)])
        row = self.record()
        self.assertEqual(row["state"], "blocked")
        self.assertEqual(row["count"], 1)
        self.assertIn("kısmi", row["reason"])

    def test_cap_before_inserting_page(self):
        with patch.object(chat,"_MAX_MESSAGES",2):
            self.page([self.msg(str(i),i) for i in range(6)])
        self.assertEqual(self.record()["state"], "blocked")
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages").fetchone()[0],2)

    def test_empty_window_and_closed_live(self):
        self.page([])
        self.assertEqual(self.record()["stamp"],1800000008000)
        with self.db:
            self.db.execute("UPDATE progress SET stop=stamp")
        with patch.object(chat,"_fetch") as get:
            chat._page(self.db,self.record(),self.root,self.cfg)
            get.assert_not_called()
        self.assertEqual(self.record()["state"], "done")

    def test_old_sidecar_and_local_chat_fallback(self):
        source = self.folder/"name.mp4"
        source.touch()
        meta = dict(self.meta,retained_names={"video_00.mp4":"name.mp4"})
        self.page([self.msg("a",2)])
        with patch("kickyt.read_meta",return_value=meta):
            raw = overlay._content(source, {"sidecar":True}, 30)
            self.assertEqual(overlay.parse(raw, 30), [(200,"Ada","Merhaba")])
            (self.folder/"video_00.chat.json").write_bytes(b"legacy")
            self.assertEqual(overlay._content(source, {"sidecar":True}, 30),b"legacy")


class EncoderTests(unittest.TestCase):
    def test_all_gpu_options_remove_partial_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ["nvenc","qsv","amf"]:
                output = Path(tmp) / mode
                seen = []
                def run(codec):
                    seen.append(codec[1])
                    self.assertFalse(output.exists())
                    output.write_bytes(b"partial")
                    if len(seen) == 1:
                        raise subprocess.CalledProcessError(1,["ffmpeg"])
                self.assertEqual(extras.encode_video({"video_encoder":mode},output,run),"cpu")
                self.assertEqual(seen,["h264_"+mode,"libx264"])

    def test_hardware_success_does_not_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen = []
            encoder = extras.encode_video({"video_encoder":"qsv"},Path(tmp)/"x",seen.append)
            self.assertEqual(encoder, "qsv")
            self.assertEqual(len(seen),1)

    def test_quota_and_cancel_do_not_fallback(self):
        for exc in (automation.DiskFull("limit"), RuntimeError("cancelled")):
            with tempfile.TemporaryDirectory() as tmp:
                seen = []
                def run(codec):
                    seen.append(codec)
                    raise exc
                with self.assertRaises(type(exc)):
                    extras.encode_video({"video_encoder":"amf"},Path(tmp)/"x",run)
                self.assertEqual(len(seen),1)
