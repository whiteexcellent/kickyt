"""Offline capability checks for the size-reduced static Google service."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from google.auth.credentials import AnonymousCredentials
from googleapiclient import discovery_cache
from googleapiclient.discovery import build
from googleapiclient.http import MediaInMemoryUpload
import windows_media


class BundleSizeTests(unittest.TestCase):
    def test_compact_api_keeps_upload_and_playlist_routes(self):
        original = (Path(discovery_cache.DISCOVERY_DOC_DIR) / "youtube.v3.json").read_bytes()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "googleapiclient/discovery_cache/documents"
            folder.mkdir(parents=True)
            path = folder / "youtube.v3.json"
            path.write_bytes(original)
            windows_media.trim_discovery(root)
            reduced = path.read_bytes()
            self.assertLess(len(reduced), len(original))
            self.assertEqual(windows_media._youtube_schema(json.loads(reduced)), json.loads(reduced))
            with patch.object(discovery_cache, "DISCOVERY_DOC_DIR", str(folder)):
                api = build("youtube", "v3", credentials=AnonymousCredentials(), static_discovery=True)
                try:
                    stub = MediaInMemoryUpload(b"x", mimetype="video/mp4", resumable=True)
                    upload = api.videos().insert(part="snippet,status", body={}, media_body=stub)
                    self.assertIn("uploadType=resumable", upload.uri)
                    api.videos().list(part="snippet,status,processingDetails,fileDetails", id="clip")
                    api.channels().list(part="id,status", mine=True)
                    api.playlists().list(part="snippet", mine=True, pageToken="page")
                    api.playlistItems().list(part="id", playlistId="playlist", videoId="clip")
                    api.playlistItems().insert(part="snippet", body={})
                    api.thumbnails().set(videoId="clip")
                finally:
                    api.close()

    def test_wrong_api_rejected(self):
        with self.assertRaises(ValueError):
            windows_media._youtube_schema({"id": "not-youtube"})
