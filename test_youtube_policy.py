"""Offline clips and mock API responses only, including very long video metadata."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import httplib2
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import automation
import disk_leases
import kickyt
import local_vault
import transfer
import youtube_policy as policy


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(kickyt, "BASE", self.root))
        self.enterContext(patch.object(kickyt, "TOKEN", self.root / "token.json"))
        kickyt.TOKEN.write_text('{"kickyt_account":"abc"}')
        self.d = self.root / "task"
        self.d.mkdir()
        self.clip = self.d / "video_00.mp4"
        self.clip.write_bytes(b"x" * (262144+1))
        self.cfg = dict(kickyt.DEFAULTS, channel="example", upload_mbps=.25,
                        _durable_upload=True, _expected_owner="abc")

    def test_dpapi_roundtrip_and_migration(self):
        raw = kickyt.TOKEN.read_text()
        self.assertEqual(local_vault.reveal(raw), raw)
        local_vault.replace(kickyt.TOKEN, raw)
        self.assertEqual(kickyt.account_id(), "abc")
        if local_vault.os.name == "nt":
            self.assertNotIn("abc", kickyt.TOKEN.read_text())
            self.assertTrue(kickyt.TOKEN.read_text().startswith("dpapi:v1:"))
        with patch.object(local_vault, "protect", side_effect=OSError), self.assertRaises(OSError):
            local_vault.replace(kickyt.TOKEN, "{}")
        self.assertEqual(kickyt.account_id(), "abc")

    def test_quota_cooldown_persists_and_obeys_retry_after(self):
        def error(code, reason, header):
            return HttpError(httplib2.Response({"status": str(code), "retry-after": header}),
                             json.dumps({"error":{"errors":[{"reason":reason}]}}).encode())
        with patch.object(policy.time, "time", return_value=1000000):
            self.assertIsNone(policy.defer(self.root, error(403,"forbidden","")))
            self.assertEqual(policy.defer(self.root, error(429, "", "300")).until, 1000300)
            self.assertEqual(policy._header({"retry-after":"Tue, 13 Jan 1970 00:00:00 GMT"}, 1000000),
                             1036800)
            later = policy.defer(self.root, error(403,"quotaExceeded", ""))
            self.assertGreater(later.until, 1000300)
            with self.assertRaises(policy.Deferred):
                policy.check(self.root)
        with patch.object(policy.time, "time", return_value=later.until+1):
            policy.check(self.root)

    def test_cooldown_stops_cleanup_and_leaves_receipts(self):
        (self.root/"youtube-wait.json").write_text('{"until":9999999999}')
        kickyt.write_meta(self.d, {"state":"cleanup","selected_channel":"example"})
        with patch.object(kickyt,"process") as process:
            kickyt.upload_cycle([self.cfg],self.root)
            process.assert_not_called()
        self.assertTrue(self.clip.exists())

    def test_channel_long_upload_policy(self):
        client = Mock()
        response = client.channels().list().execute
        for status in ["eligible", "disallowed", "longUploadsUnspecified", "allowed"]:
            response.return_value = {"items":[{"id":"abc","status":{"longUploadsStatus":status}}]}
            self.assertEqual(kickyt.youtube_health(900, "abc", yt=client)["account"], "abc")
            if status != "allowed":
                with self.assertRaises(kickyt.PreflightError):
                    kickyt.youtube_health(901, "abc", yt=client)
            else:
                self.assertEqual(kickyt.youtube_health(40000, yt=client)["longUploadsStatus"], status)
        with self.assertRaises(kickyt.PreflightError):
            kickyt.youtube_health(10, "other", yt=client)
        with self.assertRaises(kickyt.PreflightError):
            kickyt.youtube_health(10, "abc", yt=client, playlist="PL1")

    def test_invalid_long_duration_rejected_before_post(self):
        api = Mock()
        with patch("media.quality", return_value={"duration":43201}), self.assertRaises(kickyt.PreflightError):
            kickyt.upload_file(api, self.clip, "clip", self.cfg, "")
        api.videos.assert_not_called()

    def test_session_health_blocks_media_download(self):
        meta = dict(state="download", id="1", duration=999, title="clip", channel_id=2, youtube_account="abc")
        kickyt.write_meta(self.d, meta)
        with patch.object(kickyt,"kick_json",return_value={"data":{"recording_url":"https://test.invalid"}}), \
                patch.object(kickyt, "download_size",return_value=1), patch.object(kickyt,"youtube_health",
                side_effect=kickyt.PreflightError("x")) as health, patch("media.download") as fetch, \
                self.assertRaises(kickyt.PreflightError):
            kickyt.download(self.d, dict(self.cfg,min_free_gb=0))
        health.assert_called_once()
        fetch.assert_not_called()
        self.assertFalse(disk_leases._active)

    def test_parallel_disk_leases_and_release(self):
        cfg = dict(min_free_gb=0)
        other = self.root / "other"
        other.mkdir()
        with patch.object(automation.shutil, "disk_usage", return_value=SimpleNamespace(free=100)):
            with disk_leases.reserve(self.d,70,cfg):
                with self.assertRaises(automation.DiskFull):
                    with disk_leases.reserve(other,31,cfg):
                        self.fail("double reservation")
            with disk_leases.reserve(other,100,cfg):
                pass

    def test_live_mixed_modes_and_independent_pause(self):
        profiles = [dict(channel=c, mode=m) for c,m in [("x","record"),("y","record"),("z","vod")]]
        with patch.object(kickyt.threading, "Thread") as spawn, patch.object(kickyt,"vod_loop") as vod:
            kickyt.run_profiles(profiles,self.root)
            self.assertEqual(spawn.call_count,2)
            vod.assert_called_once_with([profiles[-1]],self.root)
        transfer.set_upload_paused(self.root,True)
        self.assertTrue(transfer.upload_paused(self.root))
        self.assertFalse(transfer.paused(self.root))

    def test_pause_then_final_chunk_503_does_not_create_second_upload(self):
        class Server(httplib2.Http):
            posts = chunks = probes = 0
            complete = False

            def request(self, uri, method="GET", body=None, headers=None, **kwargs):
                if method == "POST":
                    self.posts += 1
                    return httplib2.Response({"status":"200","location":"https://test.invalid/1"}), b""
                if headers["Content-Range"].startswith("bytes */"):
                    self.probes += 1
                    if self.complete:
                        return httplib2.Response({"status":"200"}), b'{"id":"clip"}'
                else:
                    self.chunks += 1
                    if self.chunks == 2:
                        self.complete = True
                        return httplib2.Response({"status":"503"}), b"{}"
                return httplib2.Response({"status":"308","range":"bytes=0-262143"}), b""

        server = Server()
        client = build("youtube","v3",http=server,static_discovery=True)
        sessions = []
        def save(record, percent):
            sessions.append(record)
            transfer.set_upload_paused(self.root, True)
        with patch.object(kickyt.time,"sleep"), patch("media.quality",return_value={"duration":3}), \
                patch.object(kickyt,"youtube_health"):
            with self.assertRaises(kickyt.PreflightError):
                kickyt.upload_file(client,self.clip,"clip",self.cfg,"",on_update=save)
            self.assertEqual(sessions[0]["offset"],262144)
            transfer.set_upload_paused(self.root, False)
            self.assertEqual(kickyt.upload_file(client,self.clip,"clip",self.cfg,"",session=sessions[0]),"clip")
            self.assertEqual((server.posts,server.chunks,server.probes),(1,2,2))
