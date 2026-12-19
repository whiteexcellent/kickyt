import json
import subprocess
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import endurance


class EnduranceTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg gerekli")
    def test_offline_restart_and_frame_count(self):
        with tempfile.TemporaryDirectory() as parent:
            result = endurance.run(seconds=8, temp_dir=parent)
            self.assertEqual(list(Path(parent).iterdir()), [])
        self.assertEqual(result["kind"], "synthetic")
        self.assertEqual(result["before_exit"], 1)
        self.assertEqual(result["after_restart"], 1)
        self.assertEqual(result["frames"], 8)
        self.assertEqual(result["mp4_count"], 1)

    def test_short_source_remains_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.mp4"
            source.write_bytes(b"protected")
            with patch.object(endurance.media, "_probe", return_value=(700, True)), \
                    patch.object(endurance, "_fixture") as fixture, self.assertRaises(ValueError):
                endurance.run(source, temp_dir=tmp)
            fixture.assert_not_called()
            self.assertEqual(source.read_bytes(), b"protected")

    def test_insufficient_space_blocks_generation(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(shutil, "disk_usage") as usage, \
                patch.object(endurance.subprocess, "run") as command:
            usage.return_value.free = 0
            with self.assertRaises(RuntimeError):
                endurance.run(temp_dir=tmp)
            command.assert_not_called()

    def test_strict_source_required(self):
        with self.assertRaisesRegex(ValueError, "--source"):
            endurance.run(require_1080p60=True)

    def test_reject_mismatched_video_or_audio(self):
        video = dict(codec_type="video", codec_name="h264", width=1920, height=1080,
                     avg_frame_rate="60000/1001", nb_frames="1726274", duration=28800, start_time=0)
        audio = dict(codec_type="audio", codec_name="aac", start_time=0, duration=28800)
        with patch.object(subprocess, "check_output") as run:
            run.return_value = json.dumps(dict(streams=[video, audio]))
            self.assertAlmostEqual(endurance._av("local.mp4", True)["fps"], 59.94006, places=5)
            for v, a in ((dict(video, width=1280), audio), (dict(video, avg_frame_rate="30/1"), audio),
                         (video, dict(audio, start_time=.3)), (video, dict(audio, duration=28799)),
                         (video, dict(audio, duration="nan"))):
                run.return_value = json.dumps(dict(streams=[v, a]))
                with self.assertRaises(ValueError):
                    endurance._av("local.mp4", True)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg gerekli")
    def test_short_1080p60_restart_and_frame_preservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sample = folder / "sample.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=1920x1080:r=60",
                            "-f", "lavfi", "-i", "sine=sample_rate=48000", "-t", "6", "-c:v", "libx264",
                            "-preset", "ultrafast", "-threads", "2", "-g", "60", "-c:a", "aac", str(sample)],
                           timeout=120, check=True)
            original = endurance._av(sample, True)
            self.assertEqual(original["frames"], 360)
            # A short pipeline exercise cannot satisfy the long-source acceptance gate.
            with self.assertRaisesRegex(ValueError, "8–12"):
                endurance.run(sample, require_1080p60=True)
            endurance._fixture(folder, 6, sample)
            result = endurance._exercise(folder, 6, False, strict=True, original=original)
            self.assertEqual(result["frames"], 360)
            self.assertEqual(result["repeated_segments"], 0)
            self.assertEqual(result["output_streams"][0]["fps"], 60)
            self.assertLessEqual(result["output_streams"][0]["end_gap_ms"], 250)
