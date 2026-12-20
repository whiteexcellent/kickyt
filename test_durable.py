import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import durable as q
import kickyt


class DurableTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("media.quality", return_value={"duration":4}))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.d = self.root / "vod_1"
        self.d.mkdir()
        self.video = self.d / "video_00.mp4"
        self.video.write_bytes(b"file")
        self.raw = self.d / "ham_1.ts"
        self.raw.write_bytes(b"raw")
        self.meta = dict(state="merged", title="test", episode=1, date="01.01.2026",
                         channel_id=10, id="1", uploaded={}, youtube_account="owner", selected_privacy="private")
        self.cfg = dict(kickyt.DEFAULTS, channel="demo", thumbnail="", keep_files=False)
        self.client = Mock()
        self.response("processed", "succeeded")
        upload = patch.object(kickyt, "upload_file", return_value="VID")
        self.upload = upload.start()
        self.addCleanup(upload.stop)

    def response(self, status, processing):
        self.client().videos().list().execute.return_value = {"items": [
            {"id": "VID", "snippet": {"channelId": "owner"}, "status": {"privacyStatus": "private", "uploadStatus": status},
             "contentDetails":{"duration":"PT4S"}, "fileDetails":{"fileSize":"4"}, "processingDetails": {"processingStatus": processing}}]}

    def run_job(self):
        q.process(self.d, self.cfg, self.client)
        return q.read_meta(self.d)

    def test_legacy_import_mirror_recovery_and_stale_write(self):
        path = self.d / "meta.json"
        path.write_text(json.dumps(self.meta))
        q.recover(self.root)
        stale = q.read_meta(self.d)
        with patch.object(q, "_mirror", side_effect=OSError):
            with self.assertRaises(OSError):
                q.write_meta(self.d, dict(stale, state="done"))
        path.unlink()
        q.recover(self.root)
        self.assertEqual(json.loads(path.read_text())["state"], "done")
        with self.assertRaises(RuntimeError):
            q.write_meta(self.d, stale)

    def test_source_unique(self):
        q.write_meta(self.d, self.meta)
        other = self.root / "other"
        other.mkdir()
        with self.assertRaises(sqlite3.IntegrityError):
            q.write_meta(other, self.meta.copy())

    def test_lock(self):
        with q.worker_lock(self.root):
            with self.assertRaises(RuntimeError), q.worker_lock(self.root):
                self.fail("second worker")
        with q.worker_lock(self.root):
            pass

    def test_processing_waits_then_deletes(self):
        q.write_meta(self.d, self.meta)
        self.response("uploaded", "processing")
        meta = self.run_job()
        self.assertEqual(meta["state"], "verifying")
        self.assertTrue(self.video.exists() and self.raw.exists())
        self.response("processed", "succeeded")
        q.write_meta(self.d, dict(meta, verify_after=0))
        self.assertEqual(self.run_job()["state"], "done")
        self.assertFalse(self.video.exists() or self.raw.exists())
        self.run_job()
        self.upload.assert_called_once()

    def test_failed_processing_retains_inputs(self):
        q.write_meta(self.d, self.meta)
        self.response("rejected", "failed")
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertTrue(self.video.exists() and self.raw.exists())
        self.run_job()
        self.upload.assert_called_once()

    def test_uncertain_upload_not_repeated(self):
        q.write_meta(self.d, self.meta)
        self.upload.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_job()
        q.recover(self.root)
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.upload.assert_called_once()
        self.assertTrue(self.video.exists())

    def test_resume_with_session(self):
        q.write_meta(self.d, self.meta)
        def interrupt(*args, **kwargs):
            kwargs["on_update"]({"uri": "https://session", "size": 4}, 50)
            raise KeyboardInterrupt
        self.upload.side_effect = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_job()
        self.upload.side_effect = None
        self.assertEqual(self.run_job()["state"], "done")
        self.assertEqual(self.upload.call_args.kwargs["session"]["uri"], "https://session")

    def test_cleanup_crash_resumes_without_upload(self):
        q.write_meta(self.d, self.meta)
        with patch.object(q, "_cleanup", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_job()
        self.video.unlink()
        q.recover(self.root)
        self.assertEqual(self.run_job()["state"], "done")
        self.assertFalse(self.raw.exists())
        self.upload.assert_called_once()

    def test_changed_file_not_deleted(self):
        q.write_meta(self.d, self.meta)
        self.response("uploaded", "processing")
        meta = self.run_job()
        self.video.write_bytes(b"diff")
        self.response("processed", "succeeded")
        q.write_meta(self.d, dict(meta, verify_after=0))
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertTrue(self.raw.exists() and self.video.exists())

    def test_backup_collision_preserves_both(self):
        q.write_meta(self.d, self.meta)
        self.cfg.update(backup_dir=str(self.root))
        existing = self.root / "Bolum_1_01.01.2026_1.mp4"
        existing.write_bytes(b"diff")
        with self.assertRaises(RuntimeError):
            self.run_job()
        self.assertEqual(existing.read_bytes(), b"diff")
        self.assertTrue(self.raw.exists() and self.video.exists())

    def test_expired_session_requires_review(self):
        q.write_meta(self.d, self.meta)
        error = RuntimeError("expired")
        error.resp = Mock(status=410)
        def expired(*args, **kwargs):
            self.assertTrue(args[3]["_durable_upload"])
            kwargs["on_update"]({"uri": "https://session", "size": 4}, 50)
            raise error
        self.upload.side_effect = expired
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.run_job()
        self.upload.assert_called_once()
        self.assertTrue(self.video.exists())

    def test_keep_files_and_verified_backup(self):
        q.write_meta(self.d, self.meta)
        self.cfg.update(keep_files=True, backup_dir=str(self.root))
        (self.d / ".hls.jsonl").write_text("test")
        self.assertEqual(self.run_job()["state"], "done")
        self.assertEqual((self.root / "Bolum_1_01.01.2026_1.mp4").read_bytes(), b"file")
        self.assertEqual(self.video.read_bytes(), b"file")
        self.assertFalse(self.raw.exists() or (self.d / ".hls.jsonl").exists())

    def test_multifile_requires_all_confirmations(self):
        second = self.d / "video_01.mp4"
        second.write_bytes(b"file two")
        self.upload.side_effect = ["VID", "VID2"]
        q.write_meta(self.d, self.meta)
        # The fake API only acknowledges VID, never VID2.
        meta = self.run_job()
        self.assertEqual(meta["state"], "verifying")
        self.assertEqual(meta["verified"], {"video_00.mp4": "VID"})
        self.assertTrue(self.video.exists() and second.exists() and self.raw.exists())
        q.write_meta(self.d, dict(meta, verify_after=0))
        self.run_job()
        self.assertEqual(self.upload.call_count, 2)

    def test_changed_receipt_quarantines_before_upload(self):
        q.write_meta(self.d, self.meta)
        (self.d / ".merge.json").write_text('{"video_00.mp4":"broken"}')
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.upload.assert_not_called()

    def test_unconfirmed_cleanup_never_deletes(self):
        q.write_meta(self.d, dict(self.meta, state="cleanup", uploaded={self.video.name: "VID"},
                                  manifest={self.video.name: q._hash(self.video)},
                                  cleanup_plan={self.video.name: q._hash(self.video)}))
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertTrue(self.video.exists())

    def test_backup_disappears_during_processing(self):
        q.write_meta(self.d, self.meta)
        self.cfg.update(backup_dir=str(self.root))
        self.response("uploaded", "processing")
        meta = self.run_job()
        (self.root / "Bolum_1_01.01.2026_1.mp4").unlink()
        self.cfg.update(backup_dir="")
        self.response("processed", "succeeded")
        q.write_meta(self.d, dict(meta, verify_after=0))
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertTrue(self.raw.exists() and self.video.exists())

    def test_racing_backup_does_not_overwrite(self):
        q.write_meta(self.d, self.meta)
        self.cfg.update(backup_dir=str(self.root))
        publish = q._publish_backup
        def race(tmp, dest):
            dest.write_bytes(b"race")
            publish(tmp, dest)
        with patch.object(q, "_publish_backup", side_effect=race), self.assertRaises(RuntimeError):
            self.run_job()
        self.assertEqual((self.root / "Bolum_1_01.01.2026_1.mp4").read_bytes(), b"race")
        self.assertTrue(self.raw.exists() and self.video.exists())

    def _paused_cleanup(self):
        q.write_meta(self.d, self.meta)
        with patch.object(q, "_cleanup", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_job()
        return q.read_meta(self.d)

    def test_cleanup_plan_unrelated_filename(self):
        meta = self._paused_cleanup()
        other = self.d / "ham_2.ts"
        other.write_bytes(b"unknown")
        meta["cleanup_plan"][other.name] = q._hash(other)
        q.write_meta(self.d, meta)
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertTrue(other.exists() and self.raw.exists() and self.video.exists())

    def test_cleanup_plan_tampered_hash(self):
        meta = self._paused_cleanup()
        self.video.write_bytes(b"replaced")
        meta["cleanup_plan"][self.video.name] = q._hash(self.video)
        q.write_meta(self.d, meta)
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertTrue(self.raw.exists() and self.video.exists())

    def test_stale_incomplete_verifying_ledger(self):
        meta = self._paused_cleanup()
        meta.update(state="verifying", verified={}, uploaded={})
        q.write_meta(self.d, meta)
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertTrue(self.raw.exists() and self.video.exists())
        self.upload.assert_called_once()

    def test_legacy_receipt_without_hash_retains_media(self):
        q.write_meta(self.d, dict(self.meta, uploaded={self.video.name: "VID"}))
        self.assertEqual(self.run_job()["state"], "done")
        self.assertTrue(self.raw.exists() and self.video.exists())
        self.upload.assert_not_called()
