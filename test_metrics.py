"""Only local fixtures and a one-second generated clip."""
import datetime
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import durable
import metrics
import task_tools


class ResourceTests(unittest.TestCase):
    def test_resource_counters_or_unavailable(self):
        # Second sample allows Windows rate counters to produce a delta.
        metrics._resources()
        result = metrics._resources()
        self.assertEqual(set(result), {"cpu", "gpu", "ram"})
        for value in result.values():
            self.assertTrue(value is None or 0 <= value <= 100)


class MetricsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.d = self.root / "vod_demo"
        self.d.mkdir()
        (self.d/"meta.json").write_text("{}")
        self.enterContext(patch.object(metrics,"_resources", return_value={}))

    def test_download_eta_resumed_and_traffic(self):
        with patch.object(metrics.time,"monotonic",side_effect=[10,10,15,20]):
            m = metrics.Meter(self.d,"download",10)
            m.reset(2,200)
            m.update(4,400)
            m.update(6,600)
        s = metrics.snapshot(self.root)
        self.assertEqual(s["days"][0][1:], [400,0])
        item = s["live"][0]
        self.assertEqual((item["speed"],item["eta"],item["total"],item["percent"]),(40,10,1000,60))
        n = metrics.Meter(self.d,"upload",1000)
        n.reset(600)
        n.update(1000)
        s = metrics.snapshot(self.root)
        self.assertEqual(s["months"], [[datetime.date.today().strftime("%Y-%m"),400,400]])
        self.assertFalse(s["live"])

    def test_corrupt_telemetry_does_not_interrupt(self):
        (self.root/metrics._DB).write_bytes(b"invalid")
        metrics.Meter(self.d,"download",10).update(1,10)
        self.assertTrue(metrics.snapshot(self.root)["unavailable"])

    def test_priority_precedes_age_and_cas(self):
        def new(d, stamp):
            job = dict(state="queued",selected_channel="demo",selected_privacy="private",
                       end_ts=stamp, duration=10)
            durable.write_meta(d, job)
            return job
        other = self.root / "vod_other"
        other.mkdir()
        old = new(self.d,1)
        recent = new(other,2)
        data = dict(key=other.name,revision=recent["_revision"],enabled=True)
        with durable.worker_lock(self.root):
            task_tools.action("task-priority",data,self.root)
        with self.assertRaises(ValueError):
            task_tools.action("task-priority",data,self.root)
        cfg = dict(channel="demo",privacy="private")
        with patch.object(shutil,"disk_usage",return_value=type("Disk",(),dict(free=8_000_000_000))):
            task_tools.admit(cfg,[(self.d,old),(other,durable.read_meta(other))])
        self.assertEqual(durable.read_meta(other)["state"],"download")
        self.assertEqual(durable.read_meta(self.d)["state"],"queued")
        with self.assertRaises(ValueError):
            data.update(revision=durable.read_meta(other)["_revision"])
            task_tools.action("task-priority",data,self.root)

    def test_eco_and_no_sensitive_history(self):
        with self.assertRaises(ValueError):
            task_tools.action("task-eco",{"enabled":1},self.root)
        task_tools.action("task-eco",{"enabled":True},self.root)
        self.assertTrue(task_tools.action("task-metrics",{},self.root)["eco"])
        task_tools.action("task-eco",{"enabled":False},self.root)
        self.assertFalse(metrics.eco(self.root))
        durable.write_meta(self.d,dict(state="needs_review",in_flight="video_00.mp4",error="SECRET"))
        result = task_tools.action("task-history",{},self.root)
        self.assertNotIn("SECRET",json.dumps(result))
        self.assertIn("Studio",result["tasks"][0]["advice"])

    @unittest.skipUnless(shutil.which("ffmpeg"),"FFmpeg gerekli")
    def test_short_local_ffmpeg(self):
        args=["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=s=160x90:r=30","-t","1","-f","null","-"]
        with patch.object(metrics,"_store",wraps=metrics._store) as store:
            metrics.run_ffmpeg(self.d,"decode",1,args)
            self.assertEqual(store.call_args.args[2],100)
        self.assertFalse(metrics.snapshot(self.root)["live"])
        with self.assertRaises(subprocess.CalledProcessError):
            metrics.run_ffmpeg(self.d,"decode",1,["ffmpeg","-v","quiet","-bad_test_option"])
