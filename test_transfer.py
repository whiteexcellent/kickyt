import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from googleapiclient.discovery import build

import media
import transfer


class _Clock:
    def __init__(self):
        self.t = 0

    def monotonic(self):
        return self.t

    def sleep(self, duration):
        self.t += duration


class TransferTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.d = self.root / "vod_x"
        self.d.mkdir()

    def test_reject_invalid_and_nonfinite_config(self):
        for x in [True, -1, 0.2, "5", float("inf"), float("nan"), 10001, None]:
            for field in ("upload_mbps", "download_mbps"):
                with self.subTest(x=x, field=field), self.assertRaises(ValueError):
                    transfer.validate({field:x})
        transfer.validate({"download_mbps":0, "upload_mbps":.25})
        with self.assertRaises(ValueError):
            transfer.validate({"adaptive_network":1})
        with self.assertRaises(ValueError):
            transfer.set_paused(self.root, "false")

    def test_checkpoint_pause_survives_new_receiver_without_wake_lock(self):
        # Pause on a completed segment and simulate a worker being stopped while paused.
        segment = b"G" + bytes(187)
        segments = [(1, "https://example/1"), (1, "https://example/2")]
        cfg = {"quality":"best"}
        requests = []
        wake = []
        def fetch(url):
            requests.append(url)
            if url.endswith("1"):
                transfer.set_paused(self.root, True)
            return segment, url
        def flag(value):
            wake.append(value)
            return transfer._ES_CONTINUOUS
        def wait(delay):
            self.assertEqual(wake[-1], transfer._ES_CONTINUOUS)
            raise KeyboardInterrupt
        with patch.object(media, "_playlist", return_value=(1,segments)), patch.object(media, "_get", fetch), \
                patch.object(transfer, "_execution_state", flag), patch.object(media,"_probe",return_value=(2,True)), \
                patch("automation.require_space"):
            with patch.object(transfer.time, "sleep", wait), self.assertRaises(KeyboardInterrupt):
                media.download(self.d, cfg, {"id":1}, "https://example/list")
            self.assertTrue(transfer.paused(self.root))
            self.assertFalse((self.d / "ham_1.ts").exists())
            self.assertEqual((self.d/"indiriliyor.part").read_bytes(), segment)
            def resume(delay):
                self.assertEqual(len(requests), 1)
                self.assertEqual(wake[-1], transfer._ES_CONTINUOUS)
                transfer.set_paused(self.root, False)
            with patch.object(transfer.time, "sleep", resume):
                media.download(self.d, cfg, {"id":1}, "https://example/list")
        self.assertEqual(requests, [url for _, url in segments])
        self.assertEqual((self.d/"ham_1.ts").read_bytes(),segment * 2)
        self.assertFalse(transfer.paused(self.root))

    def test_paused_partial_http_response_is_discarded(self):
        session = Mock()
        url = "https://example/segment"
        calls = []
        def attempt(requested, content_callback, **kw):
            calls.append(requested)
            if len(calls) == 1:
                transfer.set_paused(self.root, True)
                self.assertEqual(content_callback(b"partial"), media.CURL_WRITEFUNC_ERROR)
                raise OSError("private signed URL")
            self.assertEqual(content_callback(b"second response"), 15)
            return SimpleNamespace(status_code=200, url=requested)
        session.get.side_effect = attempt
        fake = SimpleNamespace(requests=SimpleNamespace(Session=lambda:session))
        with patch.dict(sys.modules, {"curl_cffi":fake}), \
                patch.object(transfer.time, "sleep", lambda delay: transfer.set_paused(self.root,False)), \
                transfer.receiving(self.root,{}):
            block, _ = media._fetch(url)
        self.assertEqual(block,b"second response")
        self.assertEqual(calls,[url,url])
        session.close.assert_called_once()

    def test_receive_adapts_and_limits_every_byte(self):
        timer = _Clock()
        session = Mock()
        def request(url, content_callback, **kw):
            for i in range(8):
                timer.t += .005
                content_callback(b"G"*15625)
            return SimpleNamespace(status_code=200, url=url)
        session.get.side_effect = request
        fake = SimpleNamespace(requests=SimpleNamespace(Session=lambda:session))
        with patch.dict(sys.modules, {"curl_cffi": fake}), patch.object(transfer,"time",timer), \
                transfer.receiving(self.root, {"download_mbps":1}) as receiver:
            for i in range(2):
                media._fetch("https://example/a")
            self.assertAlmostEqual(timer.t,2.005)
            self.assertEqual(session.get.call_count,2)
            self.assertGreater(receiver.timeout(media.SEGMENT_LIMIT), media.SEGMENT_LIMIT / 125000)
        adaptive = transfer.Receiver(self.root,{})
        adaptive.observe(1024*1024,5)
        slow = adaptive.timeout(media.SEGMENT_LIMIT)
        adaptive.observe(64*1024*1024,1)
        self.assertLess(adaptive.timeout(media.SEGMENT_LIMIT),slow)
        static = transfer.Receiver(self.root,{"adaptive_network":False})
        static.observe(1024*1024,5)
        self.assertEqual(static.timeout(media.SEGMENT_LIMIT),90)

    def test_small_upload_retry_and_unlimited(self):
        timer = _Clock()
        source = io.BytesIO(bytes(31250))
        with patch.object(transfer,"time",timer):
            stream = transfer.upload_stream(source, {"upload_mbps":.25})
            self.assertEqual(len(stream.read(100)),100)
            self.assertAlmostEqual(timer.t,.0032)
            stream.seek(0)
            self.assertEqual(len(stream.read()),31250)
            self.assertAlmostEqual(timer.t,1.0032)
            self.assertIs(transfer.upload_stream(source,{}), source)

    def test_real_google_stream_headers_and_pacing(self):
        import httplib2
        timer = _Clock()
        lengths = []
        class Server(httplib2.Http):
            def request(self, uri, method="GET", body=None, headers=None, **kw):
                if method == "POST":
                    return httplib2.Response({"status":"200", "location":"https://test/1"}), b""
                length = sum(len(piece) for piece in iter(lambda: body.read(8192), b""))
                self.assertions(length, headers)
                lengths.append(length)
                if sum(lengths) == total:
                    return httplib2.Response({"status":"200"}), b'{"id":"test"}'
                return httplib2.Response({"status":"308", "range":f"bytes=0-{sum(lengths)-1}"}), b""
        total = 512*1024+31
        server = Server()
        server.assertions = lambda length, headers: self.assertEqual(length,int(headers["Content-Length"]))
        yt = build("youtube","v3",http=server)
        with patch.object(transfer,"time",timer):
            upload = transfer.upload_media(io.BytesIO(bytes(total)),{"upload_mbps":.25})
            req = yt.videos().insert(part="status",body={"status":{"privacyStatus":"private"}},media_body=upload)
            for _ in range(3):
                _, result = transfer.next_chunk(req)
            self.assertEqual(result["id"],"test")
            self.assertEqual(lengths,[262144,262144,31])
            self.assertAlmostEqual(timer.t,total / 31250)

    def test_adaptive_chunk_sizing_and_error_restoration(self):
        item = transfer.upload_media(io.BytesIO(b"test"),{})
        initial = item.chunksize()
        item.observe(30,initial)
        slow = item.chunksize()
        self.assertLess(slow,initial)
        item.observe(.5,slow)
        self.assertEqual(item.chunksize(),slow*2)
        fixed = transfer.upload_media(io.BytesIO(b"test"),{"adaptive_network":False})
        fixed.observe(30,initial)
        self.assertEqual(fixed.chunksize(),initial)
        with patch.object(transfer,"_execution_state",return_value=transfer._ES_CONTINUOUS) as fn:
            with self.assertRaises(OSError):
                with transfer.awake():
                    raise OSError
            self.assertEqual([c.args[0] for c in fn.call_args_list],[0x80000001,0x80000000])
