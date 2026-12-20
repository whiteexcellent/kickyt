import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import automation
import durable
import kickyt
import task_tools as tools


class TaskTools(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("media.quality", return_value={"duration":4}))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.d = self.root / "vod_1"
        self.d.mkdir()
        self.cfg = dict(kickyt.DEFAULTS, channel="demo", min_free_gb=0, thumbnail="", keep_files=True)
        self.meta = dict(state="merged", selected_channel="demo", selected_privacy="private", youtube_account="owner",
                         title="Gece Yayını / 2:00?", date="12.12.2026", episode=4, uploaded={},
                         settings={"original_names": True}, duration=70)
        self.client = Mock()
        self.client().videos().list().execute.return_value = {
            "items": [{"id": vid, "snippet": {"channelId": "owner"}, "status": {"privacyStatus": "private", "uploadStatus": "processed"},
                       "contentDetails":{"duration":"PT4S"}, "fileDetails":{"fileSize":"6"}, "processingDetails": {"processingStatus": "succeeded"}} for vid in ("A", "B")]
        }

    def attempt(self, meta):
        return tools.action("task-retry", dict(key=self.d.name, revision=meta["_revision"]), self.root)

    def test_original_name_references_and_editor(self):
        source = self.d / "video_00.mp4"
        source.write_bytes(b"source")
        durable.write_meta(self.d, self.meta)
        with patch.object(kickyt, "upload_file", return_value="A") as send:
            durable.process(self.d, self.cfg, self.client)
            durable.process(self.d, self.cfg, self.client)
            send.assert_called_once()
        self.assertFalse(source.exists())
        name = "Gece Yayını 2 00.mp4"
        path, m = tools.source_path(self.root, self.d.name + "/" + name)
        self.assertEqual(m["state"], "done")
        self.assertEqual(path.read_bytes(), b"source")
        self.assertEqual(m["uploaded"], {source.name: "A"})
        self.assertEqual(m["retained_names"], {source.name: name})
        for bad in ("../video_00.mp4", "vod_1/../../token.json", "vod_1/x:malicious.mp4", "vod_1/x.mp4"):
            with self.assertRaises(ValueError):
                tools.source_path(self.root, bad)
        other = self.d / "fake.mp4"
        other.write_bytes(b"x")
        with self.assertRaises(ValueError):
            tools.source_path(self.root, "vod_1/fake.mp4")

    def test_title_retention_editor_and_chat_sidecar(self):
        import overlay
        import p2_ui
        import ui
        source = self.d / "video_00.mp4"
        source.write_bytes(b"source")
        source.with_suffix(".chat.json").write_bytes(b'[{"offset_seconds":5}]')
        self.meta["title"] = "İkinci Yayın ⚽"
        durable.write_meta(self.d, self.meta)
        with patch.object(kickyt, "upload_file", return_value="A"):
            durable.process(self.d, self.cfg, self.client)
        cfg = dict(self.cfg, data_dir=str(self.root))
        with patch.object(ui, "config", return_value=cfg):
            [file] = ui.local_files()
        self.assertTrue(file["editable"])
        path, profile = p2_ui._source(cfg, file["key"])
        self.assertEqual(path.name, "İkinci Yayın ⚽.mp4")
        self.assertEqual(profile["channel"], "demo")
        self.assertEqual(overlay._content(path, {"sidecar":True}), b'[{"offset_seconds":5}]')

    def test_unicode_collision_and_multifile(self):
        for title in ("COM1", "LPT2.abc", " CON ", " . ", "Video_05", "ı😍"*150, '\\<>/:?"|*'):
            m = dict(self.meta, title=title, manifest={"video_01.mp4": "", "video_00.mp4": ""})
            plan = tools.retained_plan(self.d, m)
            self.assertEqual(len(set(plan.values())), 2)
            for name in plan.values():
                self.assertTrue(tools._valid_filename(name))
                self.assertLessEqual(len(name.encode()), 155)
        for i in range(2):
            (self.d / f"video_{i:02d}.mp4").write_bytes(b"source")
        self.meta["title"] = "Yayın"
        old = self.d / "Yayın - Kısım 01.mp4"
        old.write_bytes(b"old")
        durable.write_meta(self.d, self.meta)
        with patch.object(kickyt, "upload_file", side_effect=["A","B"]):
            durable.process(self.d, self.cfg, self.client)
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual((self.d / "Yayın - Kısım 01 (2).mp4").read_bytes(), b"source")
        self.assertEqual((self.d / "Yayın - Kısım 02.mp4").read_bytes(), b"source")

    def test_shutdown_after_rename_does_not_upload_again(self):
        (self.d / "video_00.mp4").write_bytes(b"source")
        durable.write_meta(self.d, self.meta)
        publish = tools.publish_retained
        def interrupted(folder, meta):
            publish(folder, meta)
            raise KeyboardInterrupt
        with patch.object(kickyt, "upload_file", return_value="A") as send:
            with patch.object(tools,"publish_retained", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
                durable.process(self.d, self.cfg, self.client)
            self.assertEqual(durable.read_meta(self.d)["state"], "cleanup")
            durable.recover(self.root)
            durable.process(self.d, self.cfg, self.client)
            self.assertEqual(durable.read_meta(self.d)["state"], "done")
            send.assert_called_once()

    def test_rename_race_and_repair_no_clobber(self):
        (self.d / "video_00.mp4").write_bytes(b"source")
        durable.write_meta(self.d, self.meta)
        with patch.object(kickyt, "upload_file", return_value="A") as send:
            with patch.object(tools, "publish_retained", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                durable.process(self.d, self.cfg, self.client)
            target = self.d / "Gece Yayını 2 00.mp4"
            target.write_bytes(b"racing")
            durable.process(self.d, self.cfg, self.client)
            m = durable.read_meta(self.d)
            self.assertEqual(m["state"], "needs_review")
            self.assertEqual(target.read_bytes(), b"racing")
            target.rename(self.d / "user.mp4")
            self.attempt(m)
            durable.process(self.d, self.cfg, self.client)
            self.assertEqual(target.read_bytes(), b"source")
            send.assert_called_once()

    def test_retry_rejects_ambiguous_and_stale(self):
        m = dict(self.meta, state="download", retry_at=300, error="timeout")
        durable.write_meta(self.d, m)
        with durable.worker_lock(self.root), self.assertRaises(RuntimeError):
            self.attempt(m)
        self.attempt(m)
        self.assertNotIn("retry_at", durable.read_meta(self.d))
        with self.assertRaises(ValueError):
            self.attempt(m)
        uncertain = dict(durable.read_meta(self.d), state="needs_review", in_flight="video_00.mp4", error="ambiguous")
        durable.write_meta(self.d, uncertain)
        with self.assertRaises(ValueError):
            self.attempt(uncertain)
        self.assertEqual(durable.read_meta(self.d)["state"], "needs_review")

    def test_verification_retry_only_rechecks_receipt(self):
        source = self.d / "video_00.mp4"
        source.write_bytes(b"source")
        durable.write_meta(self.d, self.meta)
        with patch.object(kickyt, "upload_file", return_value="A") as upload:
            result = self.client().videos().list().execute
            good = result.return_value
            result.return_value = {"items":[{"id":"A","status":{"uploadStatus":"rejected"}}]}
            durable.process(self.d, self.cfg, self.client)
            m = durable.read_meta(self.d)
            self.assertEqual(m["state"], "needs_review")
            self.attempt(m)
            self.assertEqual(durable.read_meta(self.d)["state"], "verifying")
            result.return_value = good
            durable.process(self.d, self.cfg, self.client)
            self.assertEqual(durable.read_meta(self.d)["state"], "done")
            upload.assert_called_once()

    def test_perf_history_omits_sessions_and_cas(self):
        m = dict(self.meta, state="download", sessions={"x":{"uri":"SENSITIVE"}})
        with patch.object(tools.time, "time", return_value=1000):
            durable.write_meta(self.d, m)
        (self.d / "ham_1.ts").write_bytes(b"1234")
        with patch.object(tools.time, "time", return_value=1004):
            m["state"] = "ended"
            durable.write_meta(self.d, m)
            with self.assertRaises(RuntimeError):
                durable.write_meta(self.d, dict(m, _revision=0, state="failed"))
        (self.d / "video_00.mp4").write_bytes(b"123")
        m["state"] = "merged"
        durable.write_meta(self.d, m)
        result = tools.action("task-history", {}, self.root)
        self.assertNotIn("SENSITIVE", json.dumps(result))
        task = result["tasks"][0]
        self.assertEqual(task["count"], 3)
        self.assertEqual(task["raw_bytes"], 4)
        self.assertEqual(task["output_bytes"], 3)
        self.assertEqual(task["seconds"]["download"], 4)

    def make_waiting(self):
        small = self.root / "vod_2"
        small.mkdir()
        rows = [(self.d, dict(self.meta,state="queued",duration=9000,end_ts=1)),
                (small, dict(self.meta,state="queued",duration=60,end_ts=2))]
        for d,m in rows:
            m.update(channel_id=12, id=d.name[-1])
            durable.write_meta(d,m)
        return rows

    def test_large_waiter_cannot_block_smaller(self):
        waiting = self.make_waiting()
        with patch.object(kickyt, "kick_json", side_effect=AssertionError), \
                patch.object(tools.shutil, "disk_usage", return_value=SimpleNamespace(free=2_000_000_000)):
            tools.admit(self.cfg, waiting)
        self.assertEqual(durable.read_meta(waiting[1][0])["state"], "download")
        self.assertGreater(durable.read_meta(self.d)["waiting_bytes"], 2_000_000_000)

    def test_one_unknown_preflight_and_actual_estimate(self):
        waiting = self.make_waiting()
        with patch.object(tools.shutil, "disk_usage", return_value=SimpleNamespace(free=1_050_000_000)):
            tools.admit(self.cfg, waiting)
        self.assertEqual([m["state"] for _,m in waiting], ["queued","download"])
        with patch.object(kickyt, "kick_json", return_value={"data":{"recording_url":"https://example.invalid/a"}}), \
                patch.object(kickyt, "download_size", return_value=3_000_000_000), \
                patch.object(tools.shutil, "disk_usage", return_value=SimpleNamespace(free=1_050_000_000)), \
                patch.object(kickyt.log, "exception"), patch("media.download") as get:
            kickyt.try_download(waiting[1][0], self.cfg)
            get.assert_not_called()
            m = durable.read_meta(waiting[1][0])
            self.assertEqual(m["admission_estimate"], 3_000_000_000)
            self.assertEqual(m["state"], "queued")
            m["retry_at"] = 0
            durable.write_meta(waiting[1][0], m)
            tools.admit(self.cfg, [(waiting[1][0],m)])
            self.assertEqual(m["state"], "queued")

    def test_backoff_and_cross_channel_quota(self):
        waiting = self.make_waiting()
        waiting[0][1]["retry_at"] = time.time()+100
        with patch.object(automation, "_usage", return_value=2_000_000_000):
            tools.admit(dict(self.cfg,max_storage_gb=2.1),waiting)
            self.assertEqual([m["state"] for _,m in waiting], ["queued","queued"])
            tools.admit(dict(self.cfg,max_storage_gb=5),waiting)
            self.assertEqual([m["state"] for _,m in waiting], ["queued","download"])


if __name__ == "__main__":
    unittest.main()
