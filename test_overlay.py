import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock

import automation
import extras
import kickyt
import overlay


class OverlayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.cfg = dict(kickyt.DEFAULTS, data_dir=str(self.root), channel="chan", min_free_gb=0)
        self.job = self.root / "vod_12"
        self.job.mkdir()
        self.video = self.job / "video_00.mp4"
        self.video.write_bytes(b"test")
        self.chat = self.video.with_suffix(".chat.json")
        self.data = dict(key="vod_12/video_00.mp4", sidecar=True, side="left")
        self.row = dict(offset_seconds=0.5, username="Bora", content="Türkçe mesaj")
        self.chat.write_text(json.dumps([self.row]), encoding="utf-8")
        kickyt.write_meta(self.job, dict(state="done", selected_channel="chan", uploaded={}))

    def test_kick_timestamp_and_sync(self):
        msg = dict(id="x", created_at="2026-05-01T12:01:00.555Z",
                   sender=dict(username="Ada"), content="[emote:1:Hey] Selam")
        raw = json.dumps(dict(started_at="2026-05-01T15:00:00+03:00",
                              data=dict(messages=[msg, msg, dict(msg, id=2, is_deleted=True)])))
        self.assertEqual(overlay.parse(raw, 10, -60), [(55, "Ada", "Hey Selam")])
        with self.assertRaises(ValueError):
            overlay.parse(raw, 10)
        with self.assertRaises(ValueError):
            overlay.parse(json.dumps([msg]), 100)
        with self.assertRaises(ValueError):
            overlay.parse(json.dumps([msg]), 100, start="2026-05-01T12:00:00")

    def test_dense_and_unsafe_text(self):
        row = dict(offset_ms=400, username="x", content="{\\pos(1,1)}\\N\nDialogue: x")
        rows = overlay.parse(json.dumps([row] * 9), 2)
        path = self.root / "overlay.ass"
        self.assertEqual(overlay._write_ass(path, rows, "right", 2), 5)
        script = path.read_text(encoding="utf-8")
        self.assertNotIn("\\pos", script)
        self.assertNotIn("\\N", script)
        self.assertEqual(script.count("\nDialogue:"), 5)
        for invalid in [[], [None], [{}], [dict(self.row, offset_seconds=float("inf"))]]:
            with self.assertRaises(ValueError):
                overlay.parse(json.dumps(invalid), 5)

    def test_paths_state_and_lock(self):
        with self.assertRaises(ValueError):
            overlay.action(dict(self.data, key="../video_00.mp4"), self.cfg)
        with extras._export_lock, self.assertRaises(RuntimeError):
            overlay.action(self.data, self.cfg)
        meta = kickyt.read_meta(self.job)
        kickyt.write_meta(self.job, dict(meta, state="merged"))
        with self.assertRaises(ValueError):
            overlay.action(self.data, self.cfg)

    def test_cancel_and_quota_cleanup(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch.object(extras, "_duration", return_value=2.0), \
                patch.object(overlay.subprocess, "Popen", return_value=proc), \
                patch.object(automation, "require_space", side_effect=[None, automation.DiskFull("kota")]):
            with self.assertRaises(automation.DiskFull):
                overlay.action(self.data, self.cfg)
            proc.kill.assert_called_once()
            proc.wait.assert_called_once()
        with patch.object(extras, "_duration", return_value=2.0), \
                patch.object(overlay, "_encode", side_effect=lambda *_: overlay._cancel.set()):
            with self.assertRaisesRegex(RuntimeError, "iptal"):
                overlay.action(self.data, self.cfg)
        self.assertFalse(extras._export_lock.locked())
        self.assertEqual(self.video.read_bytes(), b"test")
        self.assertFalse(list(self.job.glob(".overlay-*")))

    def test_reject_large_sidecar(self):
        with patch.object(overlay, "MAX_FILE", 3), self.assertRaises(ValueError):
            overlay._content(self.video, self.data)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg gerekli")
    def test_real_overlay_pixels_audio_and_fps(self):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=640x360:r=60",
                        "-f", "lavfi", "-i", "sine", "-t", "2", "-c:v", "libx264", "-threads", "1",
                        "-c:a", "aac", str(self.video)], check=True)
        original = self.video.read_bytes()
        result = overlay.action(self.data, self.cfg)
        output = self.job / result["file"]
        self.assertTrue(output.name.startswith("sohbet_"))
        self.assertEqual(result["count"], 1)
        self.assertEqual(self.video.read_bytes(), original)
        self.assertEqual(kickyt.read_meta(self.job)["uploaded"], {})
        streams = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                                     "-of", "json", str(output)]))["streams"]
        self.assertEqual([s["codec_type"] for s in streams], ["video", "audio"])
        self.assertEqual(streams[0]["avg_frame_rate"], "60/1")
        def frame(t):
            return subprocess.check_output(["ffmpeg", "-v", "error", "-ss", t, "-i", str(output),
                                            "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"])
        self.assertLess(max(frame("0.2")), 20)
        shown = frame("1")
        self.assertGreater(max(shown), 130)
        self.assertFalse(any(p > 80 for i, p in enumerate(shown) if i % 640 > 320 or i // 640 < 180))
