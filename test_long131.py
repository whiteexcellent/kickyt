"""No network, real Google client, logical length only; simulate the last 8 MiB."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import google_auth_httplib2
import httplib2
from googleapiclient.discovery import build
import kickyt, media, transfer

TOTAL = 256_000_000_000
OFFSET = TOTAL - 8 * 1024**2 - 113
URL = 'https://local.invalid/saved'


class LogicalStream(io.IOBase):
    pos = 0
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self, pos, whence=0):
        self.pos = [0, self.pos, TOTAL][whence] + pos
        return self.pos

    def read(self, n=-1):
        assert self.pos >= OFFSET
        size = min(TOTAL - self.pos, n if n >= 0 else TOTAL)
        self.pos += size
        return bytes(size)


class Session:
    refreshes = 0
    def before_request(self, req, method, uri, headers):
        headers['authorization'] = str(self.refreshes)
    def refresh(self, req):
        self.refreshes += 1


class Backend(httplib2.Http):
    def __init__(self):
        super().__init__()
        self.offset = OFFSET
        self.probes = 0
        self.parts = []
    def request(self, uri, method, body=None, headers=None, **kw):
        assert uri == URL and method == 'PUT'
        span = headers['Content-Range']
        if span == f'bytes */{TOTAL}':
            self.probes += 1
            if self.offset == TOTAL:
                return httplib2.Response({'status':'200'}), b'{"id":"confirmed"}'
            return httplib2.Response({'status':'308','range':f'bytes=0-{self.offset-1}'}), b''
        sent = len(body.read() if hasattr(body, 'read') else body)
        self.parts.append(sent)
        assert span == f'bytes {self.offset}-{self.offset+sent-1}/{TOTAL}', (span, sent)
        if headers['authorization'] == '0':
            return httplib2.Response({'status':'401'}), b'{}'
        self.offset += sent
        if self.offset == TOTAL:
            raise TimeoutError('reply lost')
        return httplib2.Response({'status':'308','range':f'bytes=0-{self.offset-1}'}), b''


class LongTransfer(unittest.TestCase):
    def test_limits(self):
        media.upload_limits(43200, TOTAL)
        for args in [(43200.01,TOTAL), (43200,TOTAL+1)]:
            with self.assertRaises(ValueError): media.upload_limits(*args)
        self.assertLess(media._segment_seconds(12,43200,TOTAL*2),21600)

    def test_resumed_token_rollover_and_lost_final_response(self):
        server = Backend()
        auth = Session()
        client = build('youtube','v3',http=google_auth_httplib2.AuthorizedHttp(auth,http=server),static_discovery=True)
        cfg = dict(kickyt.DEFAULTS, _durable_upload=True, channel='foo')
        item = transfer.upload_media(LogicalStream(),cfg)
        saved = dict(uri=URL,size=TOTAL,offset=OFFSET)
        with tempfile.TemporaryDirectory() as tmp, patch.object(kickyt.time, 'sleep'):
            result = kickyt._upload_media(client,item,Path(tmp)/'task'/'clip.mp4','clip',cfg,'',saved,None)
        self.assertEqual(result,'confirmed')
        self.assertEqual(auth.refreshes,1)
        self.assertEqual(server.probes,2)
        self.assertEqual(server.parts,[8388608,8388608,113])
        self.assertEqual(server.offset,TOTAL)

    def test_paced_authenticated_replay(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        clock = SimpleNamespace(monotonic=lambda: 0, sleep=Mock())
        amount = 31250
        item = transfer.upload_media(io.BytesIO(bytes(amount)), dict(upload_mbps=.25))
        def send():
            self.assertFalse(item.has_stream())
            self.assertEqual(len(item.getbytes(0,item.chunksize())),amount)
            return None, {'id':'confirmed'}
        stub = SimpleNamespace(http=google_auth_httplib2.AuthorizedHttp(Session(),http=Backend()),
                               resumable=item,resumable_progress=0,next_chunk=send)
        with patch.object(transfer,'time',clock):
            transfer.next_chunk(stub)
        clock.sleep.assert_called_once_with(1.0)
