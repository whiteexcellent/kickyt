"""Offline end-to-end checks with a four-second local clip."""
from pathlib import Path
import tempfile
import unittest
import shutil
from unittest.mock import patch, Mock

from googleapiclient.discovery import build
import durable
import kickyt
import transfer
import youtube_check
from test_release12 import ClipServer


class ClipResume(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / "queue"
        self.job = self.root / "clip_a"
        self.job.mkdir(parents=True)
        self.enterContext(patch.object(kickyt, "BASE", self.base))
        self.enterContext(patch.object(kickyt, "account_id", return_value="owner"))
        self.cfg = dict(kickyt.DEFAULTS, channel="demo", keep_files=True, original_names=False,
                        thumbnail="", privacy="private", adaptive_network=False)

    def test_playlist_owner_checked_before_start(self):
        api = Mock()
        api.channels().list().execute.return_value = {"items":[{"id":"owner"}]}
        lists = api.playlists().list().execute
        with patch.object(kickyt, "read_token", return_value={"scopes":[kickyt._PLAYLIST_SCOPE]}):
            for owner in ("other", "owner"):
                lists.return_value = {"items":[{"id":"PL123456789", "snippet":{"channelId":owner}}]}
                if owner == "other":
                    with self.assertRaisesRegex(kickyt.PreflightError, "Oynatma listesi"):
                        kickyt.youtube_health(yt=api, playlist="PL123456789")
                else:
                    kickyt.youtube_health(yt=api, playlist="PL123456789")
        api.videos.assert_not_called()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg")
    def test_clip_pause_restart_preserves_resumable_session(self):
        root = self.root
        class PauseAfterChunk(ClipServer):
            def request(self, *args, **kwargs):
                result = super().request(*args, **kwargs)
                if self.puts == 1 and result[0].status == 308 and not getattr(self, "paused", False):
                    transfer.set_upload_paused(root, True)
                    self.paused = True
                return result
        server = PauseAfterChunk()
        def client():
            return build("youtube","v3",http=server,static_discovery=True)
        path = youtube_check._sample(self.job).rename(self.job/"video_00.mp4")
        durable.write_meta(self.job, dict(kickyt.job_settings(self.cfg), state="merged",
            title="clip", date="today", uploaded={}))
        with patch.object(kickyt,"youtube_client",side_effect=client), \
                patch.object(transfer,"chunk_size",return_value=262144):
            kickyt.upload_cycle([self.cfg], root)
            self.assertTrue(transfer.upload_paused(root))
            self.assertEqual(server.got,262144)
            self.assertEqual(durable.read_meta(self.job)["sessions"][path.name]["offset"],server.got)
            durable.recover(root)
            kickyt.upload_cycle([self.cfg],root)
            self.assertEqual(server.puts,1)
            transfer.set_upload_paused(root,False)
            kickyt.upload_cycle([self.cfg],root)
            self.assertEqual(durable.read_meta(self.job)["state"],"done")
            self.assertEqual((server.sessions,server.got,server.privacy),(1,path.stat().st_size,"private"))
