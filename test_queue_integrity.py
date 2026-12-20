import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import durable
import kickyt
import local_vault
import queue_backup


class ReceiptGuards(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("media.quality", return_value={"duration":4}))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.d = self.root / "vod_1"
        self.d.mkdir()
        self.p = self.d / "video_00.mp4"
        self.p.write_bytes(b"clip")
        self.meta = dict(state="merged", selected_channel="demo", youtube_account="owner",
                         selected_privacy="private", uploaded={}, episode=1, title="clip", date="today")
        self.cfg = dict(kickyt.DEFAULTS, channel="demo", thumbnail="", title="{title}")
        self.server = Mock()
        self.reply = self.server().videos().list().execute
        self.vid = "ABCDEFGHIJK"
        self.good = dict(id=self.vid, snippet=dict(channelId="owner", title="clip"),
                         status=dict(uploadStatus="processed", privacyStatus="private"),
                         contentDetails=dict(duration="PT4S"),processingDetails=dict(processingStatus="succeeded"), fileDetails=dict(fileSize="4"))
        self.reply.return_value = {"items": [self.good]}
        sender = patch.object(kickyt, "upload_file", return_value=self.vid)
        self.send = sender.start()
        self.addCleanup(sender.stop)

    def run_job(self):
        durable.process(self.d, self.cfg, self.server)
        return durable.read_meta(self.d)

    def test_wrong_owner_before_cleanup(self):
        durable.write_meta(self.d, self.meta)
        self.reply.side_effect = [{"items": [self.good]}, {"items": [dict(self.good, snippet={"channelId": "other"})]}]
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertTrue(self.p.exists())
        self.assertEqual(self.reply.call_count, 2)

    def test_replacement_during_remote_check_preserved(self):
        durable.write_meta(self.d, self.meta)
        def respond():
            if self.reply.call_count == 2:
                self.p.write_bytes(b"new file")
            return {"items": [self.good]}
        self.reply.side_effect = respond
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertEqual(self.p.read_bytes(), b"new file")

    def test_wrong_visibility_preserves_video(self):
        self.good["status"]["privacyStatus"] = "public"
        durable.write_meta(self.d, self.meta)
        self.assertEqual(self.run_job()["state"], "needs_review")
        self.assertTrue(self.p.exists())

    def test_missing_video_after_crash(self):
        durable.write_meta(self.d, self.meta)
        with patch.object(durable, "_cleanup", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_job()
        self.reply.return_value = {"items": []}
        self.assertEqual(self.run_job()["state"], "cleanup")
        self.assertTrue(self.p.exists())
        self.send.assert_called_once()

    @patch.object(kickyt, "account_id", return_value="owner")
    def test_reconcile_requires_matching_file_accepts_once_preserves_media(self, owner):
        durable.write_meta(self.d, self.meta)
        self.send.side_effect = TimeoutError
        m = self.run_job()
        self.assertEqual(m["state"], "needs_review")
        def link():
            return durable.reconcile(self.root, self.d.name, self.vid, m["_revision"], self.server)
        for bad in [dict(snippet=dict(title="different", channelId="owner")), dict(fileDetails=dict(fileSize="25")),
                    dict(status=dict(uploadStatus="processed", privacyStatus="unlisted"))]:
            self.reply.return_value = {"items": [dict(self.good, **bad)]}
            with self.assertRaises(ValueError):
                link()
        self.reply.return_value = {"items": [self.good]}
        self.assertTrue(link()["ok"])
        with self.assertRaises(ValueError):
            link()
        self.assertEqual(self.run_job()["state"], "done")
        self.assertTrue(self.p.exists())
        self.send.assert_called_once()

    def test_playlist_interruption_is_not_duplicate(self):
        playlist = "PL123456789012"
        durable.write_meta(self.d, dict(self.meta, settings=dict(playlist_id=playlist)))
        self.server().playlists().list().execute.return_value = {
            "items": [dict(id=playlist, snippet=dict(channelId="owner"))]}
        items = self.server().playlistItems()
        items.list().execute.side_effect = [{"items": []}, {"items": [{"id": "result"}]}]
        items.insert().execute.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.run_job()
        self.assertEqual(self.run_job()["state"], "done")
        self.send.assert_called_once()
        self.assertEqual(items.insert().execute.call_count, 1)

    def test_numeric_order_for_three_digit_parts(self):
        for i in (20, 100, 11):
            (self.d / f"video_{i}.mp4").write_bytes(b"clip")
        self.send.side_effect = ["one", "two", "three", "four"]
        self.reply.return_value = {"items":[dict(self.good,id=vid) for vid in ("one","two","three","four")]}
        durable.write_meta(self.d, self.meta)
        self.run_job()
        self.assertEqual([c.args[1].name for c in self.send.call_args_list],
                         ["video_00.mp4", "video_11.mp4", "video_20.mp4", "video_100.mp4"])

    def test_corruption_restore_quarantines_active_missing_and_newer_mirror(self):
        other = self.root / "vod_2"
        other.mkdir()
        durable.write_meta(self.d, self.meta)
        durable.write_meta(other, dict(state="done"))
        durable.backup_queue(self.root)
        (self.d / "meta.json").unlink()
        (other / "meta.json").write_text('{"state":"download"}')
        new = self.root / "new"
        new.mkdir()
        (new / "meta.json").write_text('{"state":"queued"}')
        (self.root / durable.DATABASE).write_bytes(b"broken")
        durable.recover(self.root)
        self.assertEqual(len(durable.snapshot(self.root, ("needs_review",))), 3)
        self.assertTrue(list(self.root.glob("damaged-*.sqlite3")))
        self.assertTrue(list(other.glob("meta.before-restore-*.json")))
        self.run_job()
        self.send.assert_not_called()

    def test_reject_corrupt_snapshot_without_overwriting_original(self):
        durable.write_meta(self.d, self.meta)
        for p in self.root.glob("queue-*.sqlite3"):
            p.write_bytes(b"bad")
        source = self.root / durable.DATABASE
        source.write_bytes(b"damaged")
        with self.assertRaises(RuntimeError):
            durable.recover(self.root)
        self.assertEqual(source.read_bytes(), b"damaged")

    def test_noncritical_writes_do_not_scan_backups(self):
        durable.write_meta(self.d, self.meta)
        with patch.object(queue_backup, "_copies", side_effect=AssertionError):
            for pct in range(5):
                self.meta.update(progress=pct)
                durable.write_meta(self.d, self.meta)

    def test_plain_session_migrates_before_resume(self):
        durable.write_meta(self.d, self.meta)
        plain = dict(self.meta, sessions={self.p.name: {"uri": "secret-url", "size": 4}}, in_flight=self.p.name)
        with durable._db(self.root) as db:
            db.execute("UPDATE jobs SET payload=?", (json.dumps(plain),))
        with patch.object(local_vault, "protect", side_effect=lambda x: "dpapi:v1:encoded"), \
                patch.object(local_vault, "reveal", return_value="secret-url"):
            self.assertNotIn(b"secret-url", durable.backup_queue(self.root).read_bytes())
            durable.recover(self.root)
            self.assertNotIn("secret-url", (self.d / "meta.json").read_text())
            self.assertNotIn("secret-url", json.dumps(durable.read_meta(self.d)))
            self.assertEqual(self.run_job()["state"], "done")
            self.assertEqual(self.send.call_args.kwargs["session"]["uri"], "secret-url")
