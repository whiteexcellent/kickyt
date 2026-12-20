"""Short generated clips and mock metadata only, no provider access."""
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import durable
import kickyt
import media
import p2_ui


class SafeMedia(unittest.TestCase):
    def test_limits_and_keyframe_margin(self):
        media.upload_limits(43200, 256_000_000_000)
        for duration, size in ((0, 4), (43200.1, 4), (17, 256_000_000_001), (float("nan"), 2)):
            with self.assertRaises(ValueError):
                media.upload_limits(duration, size)
        self.assertLess(media._segment_seconds(12, 43201, 12_000_000), 43200)
        self.assertLess(media._segment_seconds(12, 43201, 512_000_000_000), 21600)

    def test_packet_discontinuity(self):
        media._packet_gaps([b"1.4,", b"1.5", b"1.6,"])
        for packets in ([b"1.4", b"4.5"], [b"3.1", b"0.1"], [b"N/A"], [b"nan"]):
            with self.assertRaises(media.LiveGapError):
                media._packet_gaps(packets)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_retry_keyframe_overshoot_on_synthetic_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            raw = folder / "ham_1234567890.ts"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=s=80x60:r=60",
                            "-f", "lavfi", "-i", "sine=sample_rate=48000", "-t", "4", "-g", "60",
                            "-c:v", "libx264", "-c:a", "aac", str(raw)], check=True)
            original = media._digest(raw)
            check = media.upload_limits
            def fake_limit(seconds, size):
                if seconds > 2.25:
                    raise ValueError("simulated output overshoot")
                check(seconds, size)
            with patch.object(media, "upload_limits", side_effect=fake_limit):
                self.assertTrue(media.merge(folder, 4/3600))
            self.assertEqual(len(list(folder.glob("video_*.mp4"))), 2)
            self.assertEqual(media._digest(raw), original)

    def test_live_boundary_gaps_and_overlap(self):
        first = Path("ham_100.ts")
        for stamp in [110, 180]:
            with self.assertRaises(media.LiveGapError):
                media._live_gaps([first, Path(f"ham_{stamp}.ts")], [{"duration": 30}])
        media._live_gaps([first, Path("ham_131.ts")], [{"duration": 30}])

    def test_quality_rejects_drift_and_unknown_fps(self):
        video = dict(codec_type="video", width=1280, height=720, avg_frame_rate="60/1",
                     duration=10, start_time=0)
        audio = dict(codec_type="audio", duration=10, start_time=0)
        for v, a in [(video, dict(audio, start_time=.4)), (video, dict(audio, duration=9.3)),
                     (dict(video, avg_frame_rate="0/0"), audio)]:
            probe = dict(format=dict(duration=10, bit_rate=5000000), streams=[v, a])
            with patch.object(subprocess, "check_output", return_value=json.dumps(probe)), self.assertRaises(RuntimeError):
                media.quality(Path("input.mp4"))

    def test_opt_in_live_primaries_and_secondaries(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(kickyt, "BASE", Path(tmp)):
            cfg = dict(channel="primary", channels=["side"], mode="record",
                       channel_settings={"Side": {"privacy": "private"}})
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps(cfg))
            data = dict(channel="primary", channels=["side"], live_channels=["side"], schedule="", notifications=False)
            p2_ui.action("settings", data, cfg)
            self.assertEqual(json.loads(config.read_text())["channel_settings"]["Side"],
                             {"privacy": "private", "mode": "record"})
            with self.assertRaises(ValueError):
                p2_ui.action("settings", dict(data, live_channels=["oops"]), cfg)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_trim_normalize_and_queue_private_once(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(kickyt, "account_id", return_value="account"):
            folder = Path(tmp) / "source"
            folder.mkdir()
            source = folder / "video_00.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=s=80x60:r=60",
                            "-f", "lavfi", "-i", "sine=sample_rate=48000", "-t", "2",
                            "-c:v", "libx264", "-c:a", "aac", str(source)], check=True)
            original = media._digest(source)
            cfg = dict(kickyt.DEFAULTS, data_dir=tmp, channel="primary", privacy="public", video_encoder="cpu",
                       playlist_id="PLabcdefghij", min_free_gb=0)
            durable.write_meta(folder, {"state":"done", "selected_channel":"primary"})
            data = dict(key="source/video_00.mp4", private_upload=True, normalize=True, start=.25, end=1.75)
            with self.assertRaises(ValueError):
                p2_ui.action("clip", data, cfg)
            data["confirm"] = True
            result = p2_ui.action("clip", data, cfg)
            target = Path(tmp) / result["file"]
            info = media.quality(target)
            self.assertEqual((info["width"], info["height"], info["fps"], info["audio"]), (80, 60, 60, True))
            self.assertAlmostEqual(info["duration"], 1.5, delta=.1)
            self.assertEqual(media._digest(source), original)
            meta = durable.read_meta(target.parent)
            self.assertEqual(meta["selected_privacy"], "private")
            self.assertEqual(meta["youtube_account"], "account")
            self.assertTrue(meta["settings"]["keep_files"])
            self.assertFalse(meta["settings"]["playlist_id"])
            with self.assertRaises(ValueError):
                p2_ui.action("clip", data, cfg)
            self.assertEqual(len(durable.snapshot(Path(tmp), ("merged",))), 1)
