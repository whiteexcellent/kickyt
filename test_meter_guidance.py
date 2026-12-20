from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import metrics
import task_tools


class Diagnostics(unittest.TestCase):
    def test_resume_paused_and_remaining(self):
        with TemporaryDirectory() as base, patch.object(metrics, "_resources",return_value={}):
            root = Path(base).resolve()
            d = root/"example"
            d.mkdir()
            (d/"meta.json").write_text("{}")
            m = metrics.Meter(d,"upload",500)
            m.reset(100)
            m.update(250)
            m.last = None
            m.update(125)
            (root/".uploads-paused").touch()
            data = metrics.snapshot(root)
            self.assertEqual(data["days"][0][2],150)
            row = data["live"][0]
            self.assertEqual(row["remaining"],250)
            self.assertTrue(row["paused"])
            self.assertIsNone(row["eta"])
            self.assertIsNone(row["speed"])

    def test_long_video_and_quota_guidance(self):
        for msg, expected in (("15 dakikadan uzun video","youtube.com/verify"),
                              ("YouTube kotası","kotası")):
            task = dict(error=msg+" SECRET", state="download")
            advice = task_tools._advice(task)
            self.assertIn(expected,advice)
            self.assertNotIn("SECRET",advice)
