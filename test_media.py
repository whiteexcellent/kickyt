import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import media


class MediaTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.d = Path(folder.name)
        self.url = "https://cdn.test/path/list.m3u8"
        self.master = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=10,RESOLUTION=640x360\nlow\n#EXT-X-STREAM-INF:BANDWIDTH=99,RESOLUTION=1920x1080\nhigh\n"
        self.playlist = b"#EXTM3U\n#EXTINF:6,\nfirst.ts\n#EXTINF:6,\nsecond.ts\n#EXT-X-ENDLIST\n"
        self.segment = b"\x47" + b"A"*187
        self.meta = {"id": "1", "channel_id": 2, "duration": 12}
        self.calls = []
        self.fail = False
        self.enterContext(patch.object(media, "_get", self.get))
        self.enterContext(patch("automation.shutil.disk_usage", return_value=type("Disk", (), {"free": 5_000_000_000})))
        self.enterContext(patch.object(media, "_space"))

    def get(self, url):
        name = url.split("/")[-1].split("?")[0]
        self.calls.append(name)
        if self.fail and name == "second.ts":
            raise ConnectionResetError
        return {"list.m3u8": self.master, "high": self.playlist,
                "first.ts": self.segment, "second.ts": self.segment}[name], url

    def download(self):
        with patch.object(media, "_probe", return_value=(12, True)):
            media.download(self.d, {"quality": "best"}, self.meta, self.url)

    def test_signed_url_rotation_and_partial_writes(self):
        self.fail = True
        with self.assertRaises(ConnectionResetError):
            self.download()
        with (self.d / "indiriliyor.part").open("ab") as f:
            f.write(b"uncommitted")
        with (self.d / ".hls.jsonl").open("ab") as f:
            f.write(b"[188,")
        self.playlist = self.playlist.replace(b".ts", b".ts?sig=new")
        self.fail = False
        self.download()
        self.download()  # Crash after raw rename, before state change
        self.assertEqual((self.d / "ham_1.ts").read_bytes(), self.segment * 2)
        self.assertEqual(self.calls.count("first.ts"), 1)
        self.assertEqual(self.calls.count("second.ts"), 2)
        self.assertNotIn("sig", (self.d / ".hls.jsonl").read_text())

    def test_corrupt_checkpoint_tail_is_redownloaded(self):
        self.fail = True
        with self.assertRaises(ConnectionResetError):
            self.download()
        (self.d / "indiriliyor.part").write_bytes(b"x")
        self.fail = False
        self.download()
        self.assertEqual(self.calls.count("first.ts"), 2)
        self.assertEqual((self.d / "ham_1.ts").read_bytes(), self.segment * 2)

    def test_changed_layout_preserves_previous_download(self):
        self.fail = True
        with self.assertRaises(ConnectionResetError):
            self.download()
        self.playlist = self.playlist.replace(b"first", b"other")
        with self.assertRaises(RuntimeError):
            self.download()
        self.assertEqual((self.d / "indiriliyor.part").read_bytes(), self.segment)

    def test_incomplete_or_unsupported_playlist(self):
        for tag in [b"", b"#EXT-X-GAP\n#EXT-X-ENDLIST", b"#EXT-X-KEY:METHOD=AES-128\n#EXT-X-ENDLIST"]:
            with self.subTest(tag=tag), patch.object(self, "playlist", self.playlist.replace(b"#EXT-X-ENDLIST", tag)):
                with self.assertRaises(ValueError):
                    self.download()

    def test_bad_segment(self):
        self.segment = b"<html>"
        with self.assertRaises(RuntimeError):
            self.download()
        self.assertFalse((self.d / "ham_1.ts").exists())

    def test_short_recording(self):
        with self.assertRaises(RuntimeError):
            media._duration(28600, 28800)
        self.meta["duration"] = 120
        with self.assertRaises(RuntimeError):
            self.download()
        self.assertNotIn("first.ts", self.calls)

    def test_truncated_audio(self):
        info = {"format": {"duration": "9"}, "streams": [
            {"codec_type": "video", "duration": "9"},
            {"codec_type": "audio", "duration": "3"}]}
        with patch.object(subprocess, "check_output", return_value=json.dumps(info)):
            with self.assertRaises(RuntimeError):
                media._probe(self.d / "video_00.mp4")

    def test_legacy_output_preserved(self):
        old = self.d / "video_00.mp4"
        old.write_bytes(b"old")
        with self.assertRaises(RuntimeError):
            media.merge(self.d, 11)
        self.assertEqual(old.read_bytes(), b"old")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg gerekli")
    def test_real_hls_and_crash_during_publish(self):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=60",
                        "-f", "lavfi", "-i", "sine", "-t", "4", "-c:v", "libx264", "-threads", "1",
                        "-g", "60", "-c:a", "aac", "-f", "hls", "-hls_time", "1",
                        str(self.d / "list.m3u8")], check=True)
        def local(url):
            return (self.d / url.rsplit("/", 1)[1]).read_bytes(), url
        with patch.object(media, "_get", local):
            media.download(self.d, {"quality": "best"}, dict(self.meta, duration=4), self.url)
        with patch.object(media, "_publish", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            media.merge(self.d, 2/3600)
        first = self.d / "video_00.mp4"
        (self.d / ".remux" / first.name).replace(first)
        self.assertTrue(media.merge(self.d, 2/3600))
        self.assertTrue((self.d / "ham_1.ts").exists())
        self.assertTrue((self.d / "video_01.mp4").exists())
        fps = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                       "-show_entries", "stream=avg_frame_rate",
                                       "-of", "csv=p=0", str(first)]).strip()
        self.assertEqual(fps, b"60/1")
        self.assertTrue(media.merge(self.d, 2/3600))
        first.write_bytes(b"corrupt")
        with self.assertRaises(RuntimeError):
            media.merge(self.d, 2/3600)

    def test_modified_segment_blocks_merge_before_ffmpeg(self):
        self.download()
        raw = self.d / "ham_1.ts"
        data = raw.read_bytes()
        raw.write_bytes(data[:-1] + b"Z")
        with patch.object(media, "_probe") as probe, self.assertRaisesRegex(RuntimeError, "özeti"):
            media.merge(self.d, 11)
        probe.assert_not_called()
        self.assertTrue(raw.exists())

    def test_new_duration_same_urls_blocks_resume(self):
        self.fail = True
        with self.assertRaises(ConnectionResetError):
            self.download()
        self.playlist = self.playlist.replace(b"EXTINF:6,", b"EXTINF:5.9,", 1)
        with self.assertRaisesRegex(RuntimeError, "değişti"):
            self.download()

    def test_incomplete_journal_blocks_merge(self):
        self.download()
        journal = self.d / ".hls.jsonl"
        rows = journal.read_bytes().splitlines(keepends=True)
        journal.write_bytes(b"".join(rows[:-1]))
        with self.assertRaisesRegex(RuntimeError, "eksik"):
            media.merge(self.d, 11)

    def test_unowned_stage_is_not_cleaned(self):
        stage = self.d / ".remux"
        stage.mkdir()
        old = stage / "video_00.mp4"
        old.write_bytes(b"keep")
        with self.assertRaises(RuntimeError):
            media.merge(self.d, 11)
        self.assertEqual(old.read_bytes(), b"keep")

    def test_linked_stage_and_source_cannot_be_published(self):
        stage = self.d / ".remux"
        outside = self.d / "elsewhere"
        outside.mkdir()
        target = outside / "video_00.mp4"
        target.write_bytes(b"keep")
        receipt = {target.name: media._digest(target)}
        (self.d / ".merge.json").write_text(json.dumps(receipt))
        try:
            stage.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation unavailable")
        with self.assertRaises(RuntimeError):
            media.merge(self.d, 11)
        stage.unlink()
        stage.mkdir()
        (stage / ".kickyt-remux").touch()
        (stage / target.name).symlink_to(target)
        with self.assertRaises(RuntimeError):
            media.merge(self.d, 11)
        self.assertEqual(target.read_bytes(), b"keep")
        self.assertFalse((self.d / target.name).exists())

    def test_hardlinked_partial_cannot_be_truncated(self):
        other = self.d / "other"
        other.write_bytes(b"keep")
        (self.d / "indiriliyor.part").hardlink_to(other)
        with self.assertRaises(RuntimeError):
            self.download()
        self.assertEqual(other.read_bytes(), b"keep")


class SinkTests(unittest.TestCase):
    def test_transfer_limits_abort_at_callback(self):
        import sys
        from types import SimpleNamespace
        for prefix, cap in ((b"#", 8), (b"\x47", 16)):
            def get(url, *, content_callback, **kw):
                self.assertEqual(content_callback(prefix * cap), cap)
                self.assertEqual(content_callback(b"x"), media.CURL_WRITEFUNC_ERROR)
                raise OSError("sensitive url")
            fake = SimpleNamespace(requests=SimpleNamespace(get=get))
            with self.subTest(prefix=prefix), patch.dict(sys.modules, {"curl_cffi": fake}), \
                    patch.object(media, "SEGMENT_LIMIT", 16), patch.object(media, "PLAYLIST_LIMIT", 8), \
                    self.assertRaisesRegex(RuntimeError, "boyut sınırını"):
                media._get("https://test/file")
