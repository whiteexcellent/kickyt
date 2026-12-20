"""Offline, in-memory transport for YouTube playlist discovery."""
from unittest.mock import patch, Mock
import json
import unittest
from urllib.parse import parse_qs, urlsplit

import httplib2
from googleapiclient.discovery import build
import durable
import kickyt
import playlist_picker


class LocalPlaylists(httplib2.Http):
    def request(self, uri, method="GET", **kwargs):
        url = urlsplit(uri)
        query = parse_qs(url.query)
        assert method == "GET" and query.get("mine")==["true"]
        if url.path.endswith("/channels"):
            result = {"items":[{"id":"owner"}]}
        elif url.path.endswith("/playlists"):
            key = "PL123456789"
            result = {"items":[{"id":key,"snippet":{"channelId":"owner","title":"Kesit"}},
                               {"id":key,"snippet":{"channelId":"owner","title":"Kesit"}},
                               {"id":"PL999999999","snippet":{"channelId":"other","title":"Gizli"}}],
                      "nextPageToken":"page2"}
        else:
            raise AssertionError(uri)
        return httplib2.Response({"status":"200"}), json.dumps(result).encode()


class PlaylistTests(unittest.TestCase):
    def setUp(self):
        api = build("youtube", "v3", http=LocalPlaylists(), static_discovery=True)
        self.enterContext(patch.object(kickyt,"youtube_client",return_value=api))
        self.enterContext(patch.object(kickyt,"account_id",return_value="owner"))
        self.enterContext(patch.object(kickyt,"read_token",return_value={"scopes":kickyt.SCOPES}))
        self.enterContext(patch("youtube_policy.check"))

    def test_discover_and_continue(self):
        first = playlist_picker.options({})
        self.assertEqual(first["lists"],[dict(id="PL123456789",title="Kesit",privacy=None)])
        self.assertFalse(first["can_add"])
        self.assertEqual(first["next"],"page2")
        last = playlist_picker.options(dict(account=first["account"],page=first["next"]))
        self.assertFalse(last["next"])

    def test_switched_owner_and_bad_cursor(self):
        for data in [dict(page="cursor",account="other"),dict(page=42),dict(page="x"*2049)]:
            with self.assertRaises(ValueError):
                playlist_picker.options(data)

    def test_unconfirmed_membership_never_inserts(self):
        yt = Mock()
        key = "PL123456789"
        yt.playlists().list().execute.return_value = {"items":[{"id":key,"snippet":{"channelId":"owner"}}]}
        meta = dict(settings=dict(playlist_id=key), youtube_account="owner", uploaded={"video_00.mp4":"vid"},
                    state="verifying")
        for response in ({},{"items":[{}]},{"items":None}):
            yt.playlistItems().list().execute.return_value=response
            with patch.object(durable,"write_meta"):
                self.assertFalse(durable._playlist(Mock(),meta,lambda:yt))
            yt.playlistItems().insert.assert_not_called()
