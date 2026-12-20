"""Offline, tiny clips only. No provider or credentials."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import media


class AudioChecks(unittest.TestCase):
    def test_no_silent_acceptance_of_missing_audio_timing(self):
        video = dict(codec_type="video", codec_name="h264", width=1280, height=720,
                     avg_frame_rate="60/1", duration=3, start_time=0)
        audio = dict(codec_type="audio", codec_name="aac", sample_rate="48000", channels=2, start_time=0)
        for sample in [audio, dict(audio, duration=3, channels=0), dict(audio, duration=3, sample_rate="N/A")]:
            data = dict(format=dict(duration=3, bit_rate=500000), streams=[video, sample])
            with patch.object(subprocess, "check_output", return_value=json.dumps(data)), self.assertRaises(RuntimeError):
                media.quality(Path("clip.mp4"))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg")
    def test_reconnect_audio_change_stops_before_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            raws = [folder / "ham_100.ts", folder / "ham_102.ts"]
            for src, rate in zip(raws, (48000, 44100)):
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                                "color=s=80x60:r=60", "-f", "lavfi", "-i", f"sine=sample_rate={rate}",
                                "-t", "2", "-c:v", "libx264", "-c:a", "aac", str(src)], check=True)
                info = media.quality(src)
                self.assertEqual(info["sample_rate"], rate)
                self.assertEqual(info["audio_codec"], "aac")
                self.assertLess(abs(info["av_end_offset"]), .5)
            hashes = [media._digest(p) for p in raws]
            with self.assertRaises(media.LiveGapError):
                media.merge(folder, 1)
            self.assertEqual(hashes, [media._digest(p) for p in raws])
            self.assertFalse(list(folder.glob("video_*.mp4")))

    def test_parallel_reservation_checked_before_writing_a_clip_segment(self):
        import automation
        import disk_leases
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            playlist = (0, [(2, "https://example.invalid/clip.ts")])
            with patch.object(media, "_playlist", return_value=playlist), \
                    patch.object(media, "_fetch", return_value=(b"\x47"+bytes(187), "")), \
                    patch.object(disk_leases, "check", side_effect=automation.DiskFull("reserved")) as check, \
                    self.assertRaises(automation.DiskFull):
                media._download(folder, {"quality":"best"}, {"id":"clip"}, "https://example.invalid/clip")
            check.assert_called_once()
            self.assertGreater(check.call_args.args[1], 188)
            self.assertEqual((folder / "indiriliyor.part").stat().st_size, 0)
