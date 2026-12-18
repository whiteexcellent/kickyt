from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import extras
import kickyt
import p2_ui


class PlanTests(unittest.TestCase):
    def test_daily_and_overnight(self):
        def permits(window, hour, minute=0):
            return extras.allowed({"schedule": window}, datetime(2026, 1, 1, hour, minute))
        self.assertTrue(permits("", 0))
        self.assertTrue(permits("08:15-19:45", 8, 15))
        self.assertFalse(permits("08:15-19:45", 19, 45))
        self.assertTrue(permits("23:15-04:00", 23, 15))
        self.assertTrue(permits("23:15-04:00", 3, 59))
        self.assertFalse(permits("23:15-04:00", 4))

    def test_invalid_input(self):
        for bad in [None, "26:00-07:00", "00:00-00:00", "09:00-", "0:00-19:00"]:
            with self.assertRaises(ValueError):
                extras.allowed({"schedule": bad})
        for bad in ["channel", [1], ["../secret"], ["a/b"]]:
            with self.assertRaises(ValueError):
                extras.channels({"channel": "a", "channels": bad})

    def test_no_profile_leaks(self):
        cfg = dict(channel="A", channels=["a", " B ", "b", "C"], privacy="private",
                   channel_settings={"a": {"privacy": "public"}, "b": {"schedule": "12:30-20:00"}})
        profiles = extras.channels(cfg)
        self.assertEqual([c["channel"] for c in profiles], ["a", "b", "c"])
        self.assertEqual([c["privacy"] for c in profiles], ["public", "private", "private"])
        self.assertEqual(profiles[1]["schedule"], "12:30-20:00")
        self.assertNotIn("schedule", profiles[2])
        self.assertEqual(cfg["channel"], "A")
        cfg["channel_settings"]["a"]["mode"] = "record"
        with self.assertRaisesRegex(ValueError, "tek kanallıdır"):
            extras.channels(cfg)
        cfg["channels"] = []
        self.assertEqual(extras.channels(cfg)[0]["mode"], "record")

    def test_mixed_recording_plans(self):
        cfg = dict(channel="main", channels=["side"], mode="record",
                   channel_settings={"main": {"mode": "vod"}})
        with self.assertRaisesRegex(ValueError, "Ek kanal side"):
            extras.channels(cfg)
        cfg["channel_settings"]["side"] = {"mode": "vod"}
        self.assertEqual([c["mode"] for c in extras.channels(cfg)], ["vod", "vod"])
        cfg["mode"] = "vod"
        cfg["channel_settings"]["side"]["mode"] = "record"
        with self.assertRaisesRegex(ValueError, "Ek kanal side"):
            extras.channels(cfg)

    def test_panel_atomic_settings(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(kickyt, "BASE", Path(folder)):
            path = Path(folder) / "config.json"
            cfg = {"channel": "primary", "privacy": "private", "title": "Yayın"}
            path.write_text(json.dumps(cfg))
            prefs = dict(channel="primary", channels=["second"], notifications=True, schedule="22:00-07:00")
            p2_ui.action("settings", prefs, cfg)
            self.assertEqual(json.loads(path.read_text()), {**cfg, **prefs})
            for bad in [dict(channel="other"), dict(schedule="22:00"), dict(notifications=1)]:
                with self.assertRaises(ValueError):
                    p2_ui.action("settings", {**prefs, **bad}, cfg)
                self.assertEqual(json.loads(path.read_text()), {**cfg, **prefs})


class ClipTests(unittest.TestCase):
    def test_reject_invalid_range_or_file(self):
        for a, b in [(-1, 2), (2, 2), (0, float("nan")), (True, 2), (1, float("inf"))]:
            with self.assertRaises(ValueError):
                extras.export_clip("video_00.mp4", a, b)
        for bad in ["../video_00.mp4", "vod_1/../../video_00.mp4", "vod_1/klip.mp4", None]:
            with self.assertRaises(ValueError):
                p2_ui._source({}, bad)

    def test_source_channel_quota_and_mid_encode_cleanup(self):
        from automation import DiskFull
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder) / "vod_1"
            job.mkdir()
            source = job / "video_00.mp4"
            source.write_bytes(b"original")
            cfg = dict(data_dir=folder, channel="main", channel_settings={
                "main": {"min_free_gb": 999999}, "side": {"max_storage_gb": 0.04, "min_free_gb": 0}})
            data = dict(key="vod_1/video_00.mp4", start=0, end=5)
            meta = {"state": "done", "selected_channel": "side"}
            with patch.object(kickyt, "read_meta", return_value=meta), \
                    patch.object(extras, "_duration", return_value=6), \
                    patch.object(subprocess, "Popen") as launch:
                process = launch.return_value
                process.poll.return_value = None

                def grow(timeout=None):
                    if timeout is None:
                        return -9
                    stage = Path(launch.call_args.args[0][-1])
                    with stage.open("wb") as file:
                        file.truncate(12_000_000)
                    raise subprocess.TimeoutExpired("ffmpeg", timeout)

                process.wait.side_effect = grow
                with self.assertRaisesRegex(DiskFull, "kota"):
                    p2_ui.action("clip", data, cfg)
                process.kill.assert_called_once()
                process.wait.assert_called_with()
                self.assertEqual(list(job.iterdir()), [source])
                self.assertEqual(source.read_bytes(), b"original")
                cfg["channel_settings"]["side"]["max_storage_gb"] = .001
                with self.assertRaisesRegex(DiskFull, "kota"):
                    p2_ui.action("clip", data, cfg)
                launch.assert_called_once()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_real_export_and_mute(self):
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder) / "vod_1"
            job.mkdir()
            source = job / "video_00.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "color=c=blue:s=64x64:r=60", "-f", "lavfi", "-i", "sine",
                            "-t", "1", "-c:v", "libx264", "-c:a", "aac", str(source)], check=True)
            original = source.read_bytes()
            cfg = {"data_dir": folder}
            data = dict(key="vod_1/video_00.mp4", start=0.1, end=0.6)
            with patch.object(kickyt, "read_meta", return_value={"state": "merged"}):
                with self.assertRaises(ValueError):
                    p2_ui.action("clip", data, cfg)
            with patch.object(kickyt, "read_meta", return_value={"state": "done"}):
                for mute in [True, False]:
                    result = p2_ui.action("clip", dict(data, mute=mute), cfg)
                    clip = job / result["file"]
                    self.assertAlmostEqual(extras._duration(clip), .5, places=2)
                    info = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                                    "stream=codec_type", str(clip)])
                    self.assertEqual(b"audio" in info, not mute)
                with self.assertRaises(ValueError):
                    p2_ui.action("clip", dict(data, end=20), cfg)
            self.assertEqual(list(job.glob("video_*.mp4")), [source])
            self.assertEqual(len(list(job.glob("klip_*.mp4"))), 2)
            self.assertEqual(source.read_bytes(), original)


@unittest.skipUnless(shutil.which("node"), "requires Node.js")
class PanelEventTests(unittest.TestCase):
    def test_preferences_notifications_and_clip_commands(self):
        # No browser permission requests, provider calls or external side effects.
        script = Path(__file__).with_name("p2.html").read_text(encoding="utf-8")
        script = script.split("<script>")[1].split("</script>")[0]
        dom = """
        const assert=require("node:assert/strict"), requests=[], events=[];
        globalThis.window=globalThis;
        globalThis.Notification=class {
          static permission="granted";
          static async requestPermission(){return "granted"}
          constructor(title,body){events.push([title,body.tag])}
        };
        const controls={};
        globalThis.document={getElementById(id){
          return controls[id] ??= {style:{},content:{cloneNode(){}},append(){},replaceChildren(){}};
        }};
        globalThis.Option=class {};
        globalThis.fetch=async (path,options)=>{
          if(path==="/files")return {ok:true,json:async()=>[]};
          requests.push([path, JSON.parse(options.body)]);
          return {ok:true,json:async()=>({file:"klip.mp4"})};
        };
        """
        checks = """
        (async()=>{
          const state={config:{channel:"alpha",channels:["bravo"],notifications:true,
            schedule:"21:00-07:00"},videos:[{key:"vod_1",state:"done"}]};
          const submit={preventDefault(){}};
          onP2State(state);
          assert.equal(events.length,0);
          state.videos.push({key:"vod_2",state:"needs_review"});
          onP2State(state);
          onP2State(state);
          state.videos[1].state="done";
          onP2State(state);
          assert.deepEqual(events,[["KickYT · Kontrol gerekli","vod_2"],["KickYT · Tamamlandı","vod_2"]]);
          await controls.extraPrefs.onsubmit(submit);
          assert.deepEqual(requests[0],["/p2/settings",state.config]);
          controls.extraVideo.value="vod_1/video_00.mp4";
          document.getElementById("clipStart").value="1";document.getElementById("clipEnd").value="2";document.getElementById("extraMute").checked=true;
          await controls.extraClip.onsubmit(submit);
          assert.deepEqual(requests[1],["/p2/clip",{key:"vod_1/video_00.mp4",start:1,end:2,mute:true}]);
          assert.equal(controls.extraExport.disabled,false);
        })().catch(e=>{console.error(e);process.exitCode=1});
        """
        subprocess.run(["node", "-"], input=(dom + script + checks).encode(), check=True)
