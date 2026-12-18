"""Offline tests for Kick archive discovery, quotas, settings and cover recovery."""
import io
import json
import os
import sqlite3
import tempfile
from PIL import Image
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

import archive
import automation as auto
import kickyt


def picture(color="blue", fmt="JPEG"):
    buf = io.BytesIO()
    Image.new("RGB", (320, 180), color).save(buf, format=fmt)
    return buf.getvalue()


def video(key, **parts):
    return dict({"id": key, "channel_id": 42, "status": "public", "duration": 450,
                 "end_time": "2023-01-01T20:32:00Z"}, **parts)


class AutomationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.task = self.root / "vod_10"
        self.task.mkdir()
        self.cfg = dict(kickyt.DEFAULTS, channel="example", data_dir=tmp.name)

    def test_profile_boundaries(self):
        cfg = dict(self.cfg, manual_vods=["https://kick.com/example/videos/7"],
                   channel_settings={"Other": {"privacy": "unlisted", "title": "{channel}",
                                               "schedule": "23:00-10:00"}})
        auto.validate_settings(cfg)
        first, other = auto.channel_config(cfg), auto.channel_config(cfg, "other")
        self.assertEqual(first["privacy"], "private")
        self.assertEqual(other["privacy"], "unlisted")
        self.assertFalse(other["manual_vods"])
        self.assertEqual(cfg["channel"], "example")
        self.assertNotEqual(auto.watch_marker(self.root, first), auto.watch_marker(self.root, other))

    def test_profile_rejects_unsafe_values(self):
        for settings in ({"manual_vods": ["https://kick.com/unrelated/videos/7"]},
                         {"manual_vods": ["https://unrelated.com/example/videos/7"]},
                         {"manual_vods": ["../x"]}, {"min_free_gb": -1}, {"title": "{oops}"},
                         {"thumbnail": "../escape.jpg"}, {"privacy": "unknown"},
                         {"data_dir": "another-dir"}, {"archive_pages": 0}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                auto.validate_settings(dict(self.cfg, channel_settings={"example": settings}))

    def test_discovery_bounded_and_scoped(self):
        base = "https://web.kick.com/api/v1/channels/42/videos"
        cfg = dict(self.cfg, manual_vods=["https://kick.com/example/videos/abc?x=0", "10", "13"])
        pages = [{"id": 42},
                 {"data": [video(10), video(3, status="private"), video(4, is_live=True)],
                  "links": {"next": "https://offsite.invalid/path?page=2"}},
                 {"data": [video(10), video(11, channel_id=5), video(8, end_time="2022-01-01T00:00:00Z")],
                  "next_cursor": "ab&c"},
                 {"data": [video(12, end_time="invalid"), video(14, end_time="2099-01-01T00:00:00Z")],
                  "next_cursor": "ab&c"},
                 {"data": video("abc")}, {"data": video(99)}]
        with patch.object(kickyt, "kick_json", side_effect=pages) as request:
            result = auto.finished_vods(cfg)
        self.assertEqual([v["id"] for v in result], [8, 10, "abc"])
        self.assertEqual(request.call_args_list[1:], [call(base), call(base+"?page=2"),
                         call(base+"?cursor=ab%26c"), call(base+"/abc"), call(base+"/13")])

    def test_bad_response_does_not_seed_watch_marker(self):
        for payload in ({"error": "unexpected"}, {"data": None, "error": "denied"}, {"data": None},
                        {"data": [] , "error": "denied"}, {"data": [None]}, {"data": {}},
                        {"videos": "invalid"}, {"data": {"items": [], "success": False}}):
            with self.subTest(payload=payload), patch.object(kickyt, "kick_json", side_effect=[{"id": 42}, payload]):
                with self.assertRaises(ValueError):
                    kickyt.discover(self.cfg, self.root)
                self.assertFalse(auto.watch_marker(self.root, self.cfg).exists())
        with patch.object(kickyt, "kick_json", side_effect=[{"id": 42}, {"data": {"items": []}}]):
            kickyt.discover(self.cfg, self.root)
            self.assertTrue(auto.watch_marker(self.root, self.cfg).exists())

    def test_page_ceiling(self):
        with patch.object(kickyt, "kick_json", side_effect=[
                {"id": 42}, {"data": [video(1)], "meta": {"current_page": 1, "last_page": 5}},
                {"data": [video(2)], "meta": {"current_page": 2, "last_page": 5}}]) as get:
            self.assertEqual(len(auto.finished_vods(dict(self.cfg, archive_pages=2))), 2)
            self.assertEqual(get.call_count, 3)

    def test_archive_cache_varies_with_manual_ids(self):
        with patch.dict(archive.cache, {}, clear=True), patch.object(archive.threading, "Thread") as thread:
            archive.snapshot(self.cfg)
            archive.snapshot(dict(self.cfg, manual_vods=["10"]))
            self.assertEqual(thread.call_count, 2)

    def test_disk_reserve_and_directory_quota_leave_files(self):
        file = self.task / "sample.part"
        file.write_bytes(b"a" * 100)
        with patch.object(auto.shutil, "disk_usage", return_value=SimpleNamespace(free=1000)):
            with self.assertRaises(auto.DiskFull):
                auto.require_space(self.task, 1, self.cfg)
            cfg = dict(self.cfg, min_free_gb=0, max_storage_gb=2e-7)
            auto.require_space(self.task, 100, cfg)
            with self.assertRaises(auto.DiskFull):
                auto.require_space(self.task, 101, cfg)
        self.assertEqual(file.stat().st_size, 100)

    def test_cover_durable_retry_preserves_original_and_no_duplicate(self):
        cover = self.root / "kapak.jpg"
        original = picture()
        cover.write_bytes(original)
        failure = TimeoutError()
        failure.resp = {"retry-after": "120"}
        with patch.object(kickyt, "BASE", self.root), patch.object(auto.time, "time", return_value=10) as clock, \
                patch.object(auto, "_send_cover", side_effect=[failure, None]) as send:
            auto.queue_thumbnail(self.task, "vid", self.cfg)
            auto.retry_thumbnails(self.root, None)
            cover.write_bytes(picture("red"))
            auto.queue_thumbnail(self.task, "vid", self.cfg)
            self.assertIn("TimeoutError", auto.thumbnail_errors(self.root)["vid"])
            clock.return_value = 129
            auto.retry_thumbnails(self.root, None)
            self.assertEqual(send.call_count, 1)
            clock.return_value = 131
            auto.retry_thumbnails(self.root, None)
            auto.queue_thumbnail(self.task, "vid", self.cfg)
            auto.retry_thumbnails(self.root, None)
            self.assertEqual(auto.thumbnail_errors(self.root), {})
            self.assertEqual(send.call_args_list, [call(None, "vid", original, "image/jpeg")] * 2)

    def test_cover_interrupted_worker_lease_expires(self):
        (self.root / "kapak.jpg").write_bytes(picture())
        with patch.object(kickyt, "BASE", self.root), patch.object(auto.time, "time", return_value=10) as clock, \
                patch.object(auto, "_send_cover", side_effect=[KeyboardInterrupt, None]) as send:
            auto.queue_thumbnail(self.task, "vid", self.cfg)
            with self.assertRaises(KeyboardInterrupt):
                auto.retry_thumbnails(self.root, None)
            auto.retry_thumbnails(self.root, None)
            self.assertEqual(send.call_count, 1)
            clock.return_value = 911
            auto.retry_thumbnails(self.root, None)
            self.assertEqual(send.call_count, 2)

    def test_missing_or_corrupt_then_fixed_and_frozen(self):
        (self.root / "config.json").write_text(json.dumps(self.cfg))
        cover = self.root / "kapak.jpg"
        with patch.object(kickyt, "BASE", self.root), patch.object(auto.time, "time", return_value=0) as clock, \
                patch.object(auto, "_send_cover", side_effect=[TimeoutError(), None, None]) as send:
            auto.queue_thumbnail(self.task, "missing", self.cfg)
            cover.write_bytes(picture()[:256])
            auto.queue_thumbnail(self.task, "corrupt", self.cfg)
            self.assertEqual(set(auto.thumbnail_errors(self.root)), {"missing", "corrupt"})
            clock.return_value = 61
            auto.retry_thumbnails(self.root, None)
            send.assert_not_called()
            valid = picture("blue", "PNG")
            cover.write_bytes(valid)
            clock.return_value = 122
            auto.retry_thumbnails(self.root, None)
            self.assertEqual(send.call_count, 2)
            cover.write_bytes(picture("red"))
            clock.return_value = 183
            auto.retry_thumbnails(self.root, None)
            self.assertEqual(send.call_args, call(None, "missing", valid, "image/png"))
            self.assertEqual(auto.thumbnail_errors(self.root), {})

    def test_shared_or_reassigned_filename_requires_explicit_repair(self):
        config = self.root / "config.json"
        with patch.object(kickyt, "BASE", self.root), patch.object(auto.time, "time", return_value=0) as clock, \
                patch.object(auto, "_send_cover") as send:
            auto.queue_thumbnail(self.task, "abc", self.cfg)
            (self.root / "kapak.jpg").write_bytes(picture())
            config.write_text(json.dumps(dict(self.cfg, channels=["other"])))
            clock.return_value = 61
            auto.retry_thumbnails(self.root, None)
            config.write_text(json.dumps(dict(self.cfg, channel="other")))
            clock.return_value = 122
            auto.retry_thumbnails(self.root, None)
            send.assert_not_called()
            self.assertIn("cover_abc.jpg", auto.thumbnail_errors(self.root)["abc"])
            valid = picture("red")
            (self.root / "cover_abc.jpg").write_bytes(valid)
            clock.return_value = 243
            auto.retry_thumbnails(self.root, None)
            send.assert_called_once_with(None, "abc", valid, "image/jpeg")

    def test_disabled_cover_and_legacy_success_are_not_replayed(self):
        db = sqlite3.connect(self.root / "covers.sqlite3")
        try:
            with db:
                db.execute("""CREATE TABLE covers (video TEXT PRIMARY KEY, image BLOB, mime TEXT,
                              attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0,
                              lease TEXT, error TEXT)""")
                db.execute("INSERT INTO covers(video) VALUES ('legacy')")
        finally:
            db.close()
        with patch.object(kickyt, "BASE", self.root), patch.object(auto, "_send_cover") as send:
            auto.queue_thumbnail(self.task, "disabled", dict(self.cfg, thumbnail=""))
            (self.root / "kapak.jpg").write_bytes(picture())
            auto.queue_thumbnail(self.task, "disabled", self.cfg)
            auto.queue_thumbnail(self.task, "legacy", self.cfg)
            auto.retry_thumbnails(self.root, None)
            send.assert_not_called()
            self.assertEqual(auto.thumbnail_errors(self.root), {})

    def test_retry_ceiling_and_explicit_resume_preserve_bytes(self):
        original = picture()
        (self.root / "kapak.jpg").write_bytes(original)
        with patch.object(kickyt, "BASE", self.root), patch.object(auto.time, "time", return_value=0) as clock, \
                patch.object(auto, "_send_cover", side_effect=[TimeoutError()] * 8 + [None]) as send:
            auto.queue_thumbnail(self.task, "abc", self.cfg)
            for i in range(10):
                clock.return_value = i * 10000
                auto.retry_thumbnails(self.root, None)
            self.assertEqual(send.call_count, 8)
            self.assertIn("durduruldu", auto.thumbnail_errors(self.root)["abc"])
            repair = self.root / "cover_abc.jpg"
            repair.write_bytes(picture("red"))
            os.utime(repair, (99999, 99999))
            clock.return_value = 100000
            auto.retry_thumbnails(self.root, None)
            self.assertEqual(send.call_args_list, [call(None, "abc", original, "image/jpeg")] * 9)
            self.assertEqual(auto.thumbnail_errors(self.root), {})
