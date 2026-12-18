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
