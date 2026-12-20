from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import httplib2
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError
import durable
import kickyt
import youtube_policy


class Policy131(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.d=self.root/"vod_1"
        self.d.mkdir()
        self.cfg=dict(kickyt.DEFAULTS,channel="demo")
        self.enterContext(patch.object(kickyt,"BASE",self.root))
        self.enterContext(patch.object(kickyt,"TOKEN",self.root/"token.json"))
        self.enterContext(patch.object(kickyt,"account_id",return_value="owner"))
        self.enterContext(patch("automation.retry_thumbnails"))
        durable.write_meta(self.d,dict(state="merged",selected_channel="demo",youtube_account="owner"))

    def test_no_retry_until_manual_or_token_change(self):
        for error in (RefreshError("secret"), HttpError(httplib2.Response({"status":"400"}),b"secret")):
            with patch.object(kickyt,"process",side_effect=error) as send,self.assertLogs("kickyt"):
                kickyt.upload_cycle([self.cfg],self.root)
                kickyt.upload_cycle([self.cfg],self.root)
                self.assertEqual(send.call_count,1)
                m=durable.read_meta(self.d)
                self.assertNotIn("secret",m["error"])
                if isinstance(error,RefreshError):
                    kickyt.TOKEN.write_text("changed")
                    self.assertFalse(kickyt._blocked(m))
                else:
                    self.assertTrue(kickyt._blocked(m))
                    self.assertFalse(kickyt._blocked(dict(m,manual_retry=1)))

    def test_transient(self):
        for e in (RefreshError("temporary",retryable=True),HttpError(httplib2.Response({"status":"503"}),b"secret")):
            self.assertIsNone(youtube_policy.rejection(e))

    def test_single_waits_until_done(self):
        def step(d,cfg):
            m=durable.read_meta(d)
            m.update(state=next(states),verify_after=121)
            durable.write_meta(d,m)
        states=iter(["merged","verifying","cleanup","done"])
        with patch.object(kickyt,"finished_vods",return_value=[{}]), patch.object(kickyt,"queue_vod",return_value=self.d), \
                patch.object(kickyt,"process",side_effect=step) as p, patch("time.sleep"):
            kickyt.upload_latest(self.cfg,self.root)
            self.assertEqual(p.call_count,4)

    def test_expired_restart_only_with_revision_and_same_content(self):
        m=durable.read_meta(self.d)
        name="video_00.mp4"
        src=self.d/name
        src.write_bytes(b"clip")
        m.update(state="needs_review",review_phase="merged",expired_upload=name,in_flight=name,
                 uploaded={},manifest={name:durable._hash(src)},raw_inputs={},sessions={name:{"uri":"old"}})
        durable.write_meta(self.d,m)
        rev=m["_revision"]
        with self.assertRaises(ValueError):
            kickyt.restart_expired(self.root,self.d.name,rev-1)
        src.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            kickyt.restart_expired(self.root,self.d.name,rev)
        src.write_bytes(b"clip")
        kickyt.restart_expired(self.root,self.d.name,rev)
        self.assertEqual(durable.read_meta(self.d)["sessions"],{})
        with self.assertRaises(ValueError):
            kickyt.restart_expired(self.root,self.d.name,rev)
