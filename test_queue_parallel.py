"""No network, account or recording required."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import automation
import disk_leases
import durable
import kickyt

class ParallelTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.a, self.b = [self.root / name for name in ("a","b")]
        for d in (self.a,self.b):
            d.mkdir()
        self.cfg = dict(kickyt.DEFAULTS,min_free_gb=0)
        self.profiles = [dict(self.cfg,channel=name) for name in ("a","b")]

    def test_rolling_reserve_and_profile_floor(self):
        with patch.object(automation.shutil,"disk_usage",return_value=SimpleNamespace(free=100)):
            with disk_leases.reserve(self.a,20,dict(self.cfg,min_free_gb=1e-8)):
                (self.a/"ham_1.ts").write_bytes(bytes(30))
                disk_leases.check(self.a,20,self.cfg)
                with self.assertRaises(automation.DiskFull):
                    with disk_leases.reserve(self.b,71,self.cfg):
                        self.fail("must preserve 10 byte floor and 20 byte rolling buffer")
                with disk_leases.reserve(self.b,70,self.cfg):
                    pass
            self.assertFalse(disk_leases._active)

    def test_live_lookup_recovers_from_absent_mirror(self):
        for d in (self.a,self.b):
            durable.write_meta(d,dict(state="recording",selected_channel=d.name))
        (self.b/"meta.json").unlink()
        self.assertEqual(kickyt.open_session(self.root,"b"),self.b)

    def test_global_priority_round_robin_and_worker_cap(self):
        items = [(self.root/name,dict(state="download",selected_channel=name[0],priority=prio))
                 for name,prio in [("a1",0),("a2",0),("b1",0),("b2",5)]]
        invoked=[]
        with patch.object(kickyt,"discover"), patch.object(kickyt,"advance_queue"), \
             patch.object(durable,"snapshot",return_value=items), \
             patch.object(kickyt,"try_download",side_effect=lambda d,c:invoked.append(d.name)):
            kickyt.vod_cycle(self.profiles,self.root)
        self.assertEqual(invoked,["b2","a1","b1","a2"])
        gate=threading.Barrier(2,timeout=4)
        workers=set()
        def run(d,c):
            workers.add(threading.get_ident())
            gate.wait()
        with patch.object(kickyt,"discover"),patch.object(kickyt,"advance_queue"), \
             patch.object(durable,"snapshot",return_value=items),patch.object(kickyt,"try_download",side_effect=run):
            kickyt.vod_cycle([dict(c,max_downloads=2) for c in self.profiles],self.root)
        self.assertEqual(len(workers),2)
