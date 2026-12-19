import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import automation
import durable
import kickyt
import transfer
import ui
import updater


class ReleaseIntegration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "kayitlar"
        for ctx in (patch.object(ui, "BASE", self.base),patch.object(kickyt,"BASE",self.base),
                    patch.object(kickyt, "TOKEN", self.base/"token.json"),patch.dict(ui.jobs,clear=True)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.cfg = dict(kickyt.DEFAULTS, channel="demo")

    def test_panel_and_profiles(self):
        payload = dict(self.cfg, next="1", next_was="1", manual_vods="", download_mbps="2.5",
                       upload_mbps="1", channel_settings='{"demo":{"capture_chat":true,"video_encoder":"cpu"}}')
        ui.save(payload)
        state = ui.state()
        self.assertEqual(state["active"]["download_mbps"], 2.5)
        self.assertTrue(kickyt.job_settings(state["active"])["capture_chat"])
        self.assertEqual(state["active"]["video_encoder"], "cpu")
        self.assertTrue(state["active"]["original_names"])
        for k,v in (("download_mbps", "-1"),("upload_mbps","nan"),("video_encoder","bad"),("capture_chat","false")):
            with self.assertRaises(ValueError):
                ui.save({**payload,k:v})
        self.assertEqual(ui.config(),state["config"])
        for item in ("pauseVods","resumeAfterUpdate","pruneBackups","recordsPanel","ovPanel"):
            self.assertIn(f'id="{item}"'.encode(),ui.panel_bytes())

    def test_pause_blocks_new_transfers_but_not_discovery(self):
        ui.action("pause-downloads", {"enabled":True})
        self.assertTrue(ui.state()["paused"])
        with patch.object(kickyt,"discover") as discover, patch.object(kickyt,"advance_queue") as advance:
            kickyt.vod_cycle([self.cfg], self.root)
            discover.assert_called_once()
            advance.assert_not_called()
            ui.action("pause-downloads", {"enabled":False})
            kickyt.vod_cycle([self.cfg], self.root)
            advance.assert_called_once()
        self.assertFalse(transfer.paused(self.root))

    def test_disk_pressure_returns_to_queue(self):
        d = self.root / "vod_1"
        d.mkdir(parents=True)
        durable.write_meta(d,dict(state="download",id="1",channel_id=8,duration=120,title="test"))
        with patch.object(kickyt,"kick_json",return_value={"data":{"recording_url":"https://example.invalid/1"}}), \
             patch.object(kickyt,"download_size",return_value=90_000_000), \
             patch.object(automation,"require_space",side_effect=automation.DiskFull("disk")), \
             patch("media.download") as download, self.assertLogs("kickyt"):
            kickyt.try_download(d,self.cfg)
        download.assert_not_called()
        row=durable.read_meta(d)
        self.assertEqual(row["state"],"queued")
        self.assertEqual(row["admission_estimate"],90_000_000)
        self.assertTrue(ui.action("task-history",{})["tasks"])

    def test_prune_and_retry_require_idle(self):
        with patch.object(updater,"status",return_value=dict(supported=True,busy=False,ready=False)), \
             patch.object(updater,"prune_backups",return_value=1) as prune:
            with self.assertRaises(ValueError):
                ui.action("prune-backups",{})
            ui.jobs["worker"]=Mock()
            ui.jobs["worker"].poll.return_value=None
            for name in ("task-retry","prune-backups"):
                with self.assertRaises(ValueError):
                    ui.action(name,{"confirm":True})
            prune.assert_not_called()
            ui.jobs.clear()
            self.assertEqual(ui.action("prune-backups",{"confirm":True})["removed"],1)
