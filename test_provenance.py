import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import durable
import updater
import windows_media


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.release = updater.Release("1.2.0", "", 1, "a"*64)
        self.statement = {"_type": "https://in-toto.io/Statement/v1",
                          "predicateType": "https://slsa.dev/provenance/v1",
                          "subject": [
                              {"name": updater.ASSET, "digest": {"sha256": "a"*64}},
                              {"name": "KickYT.version", "digest": {"sha256": hashlib.sha256(b"1.2.0").hexdigest()}}]}

    def test_reject_replay_wrong_digest_and_missing_artifacts(self):
        with patch.object(updater, "_statement", return_value=self.statement):
            updater._verify_bundle(b"bundle", self.release)
            wrong_version = updater.Release("1.3.0", "", 1, "a"*64)
            wrong_hash = updater.Release("1.2.0", "", 1, "b"*64)
            for release in [wrong_version, wrong_hash]:
                with self.assertRaises(ValueError):
                    updater._verify_bundle(b"bundle", release)
            setup = self.root / "installer.exe"
            setup.write_bytes(b"app")
            with self.assertRaises(ValueError):
                updater._verify_bundle(b"bundle", self.release, setup)
            self.statement["subject"].append(self.statement["subject"][0])
            with self.assertRaises(ValueError):
                updater._verify_bundle(b"bundle", self.release)

    def test_reject_before_package_download(self):
        with patch.object(updater, "_open") as fetch, patch.object(updater, "_statement") as check:
            source = fetch.return_value.__enter__.return_value
            source.status = 200
            source.read.return_value = b"bogus"
            check.side_effect = ValueError("invalid signature")
            archive = self.root / updater.ASSET
            with self.assertRaises(ValueError):
                updater._download(archive, self.release)
            self.assertFalse(archive.exists())
            fetch.assert_called_once_with(f"{updater.WEB}/download/v1.2.0/{updater.BUNDLE}")

    @unittest.skipUnless(importlib.util.find_spec("sigstore"), "Only required for release builds")
    def test_packaged_trust_and_invalid_signature(self):
        windows_media.install_trust(self.root)
        with patch.object(updater.sys, "frozen", True, create=True), \
                patch.object(updater.sys, "_MEIPASS", str(self.root), create=True):
            self.assertTrue(updater._verifier())
            from sigstore.errors import Error
            with self.assertRaises((Error, ValueError)):
                updater._verify_bundle(b'{"untrusted":true}', self.release)

    def test_snapshot_without_credentials(self):
        (self.root / "config.json").write_text('{"data_dir":"db"}')
        (self.root / "youtube-wait.json").write_text('{"next":123}')
        (self.root / "token.json").write_text("private")
        job = self.root / "db" / "job"
        job.mkdir(parents=True)
        durable.write_meta(job, {"state":"done"})
        with durable.worker_lock(job.parent):
            copy = updater._snapshot_data(self.root, "1.1.0")
        self.assertEqual(set(p.name for p in copy.iterdir()),
                         {"config.json", "youtube-wait.json", "snapshot.json", durable.DATABASE})
        for name, digest in json.loads((copy / "snapshot.json").read_bytes())["files"].items():
            self.assertEqual(hashlib.sha256((copy / name).read_bytes()).hexdigest(), digest)
        db = sqlite3.connect(copy / durable.DATABASE)
        try:
            self.assertEqual(db.execute("select state from jobs").fetchone(), ("done",))
        finally:
            db.close()
        with patch.object(durable, "backup_queue", return_value=None), self.assertRaises(RuntimeError):
            updater._snapshot_data(self.root, "1.1.0")

    def test_pruned_runtime_can_build_youtube_client_offline(self):
        from googleapiclient import discovery_cache
        from googleapiclient.discovery import build
        from google.auth.credentials import AnonymousCredentials
        folder = self.root / "googleapiclient/discovery_cache/documents"
        folder.mkdir(parents=True)
        (folder / "youtube.v3.json").write_bytes((Path(discovery_cache.DISCOVERY_DOC_DIR) / "youtube.v3.json").read_bytes())
        (folder / "unused.json").write_text("{}")
        windows_media.trim_discovery(self.root)
        self.assertEqual([p.name for p in folder.iterdir()], ["youtube.v3.json"])
        with patch.object(discovery_cache, "DISCOVERY_DOC_DIR", str(folder)):
            api = build("youtube", "v3", credentials=AnonymousCredentials(), static_discovery=True)
            try:
                api.channels().list(part="status", mine=True)
                api.videos().list(part="status", id="fixture")
                api.playlistItems().list(part="id", playlistId="fixture")
            finally:
                api.close()
