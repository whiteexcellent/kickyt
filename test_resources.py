"""Resource regressions without timing thresholds or provider requests."""
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import automation
import media


class ResourceChecks(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.job = self.root / "vod_x"
        self.job.mkdir()

    def test_incremental_hash_accepts_existing_checkpoints(self):
        rows = [(i / 10, f"https://cdn.example/kayıt/{i}.ts?token=new") for i in range(1027)]
        dumps = json.dumps
        for count in (1, 255, 256, 257, 1024, 1027):
            subset = rows[:count]
            old = dumps([(t, urlsplit(url).path) for t, url in subset]).encode()
            with patch.object(media.json, "dumps", wraps=dumps) as encode:
                self.assertEqual(media._layout_hash(subset), hashlib.sha256(old).hexdigest())
                self.assertLessEqual(max(len(c.args[0]) for c in encode.call_args_list), 256)

    def test_reuses_buffer_without_weakening_hash_check(self):
        block = b"x" * (2 * 1024 * 1024 + 27)
        digest = hashlib.sha256(block).hexdigest()
        journal = b'["source"]\n' + (json.dumps([len(block), digest]).encode() + b"\n") * 2

        class Reader(io.BytesIO):
            def readinto(self, b):
                buffers.add(id(b.obj))
                sizes.append(len(b))
                return super().readinto(b)

        buffers, sizes = set(), []
        self.assertEqual(media._resume(io.BytesIO(journal), Reader(block * 2), ["source"], 2, True), 2)
        self.assertEqual(len(buffers), 1)
        self.assertEqual(max(sizes), 1024 * 1024)
        with self.assertRaisesRegex(RuntimeError, "özeti"):
            media._resume(io.BytesIO(journal), Reader(block + block[:-1] + b"y"), ["source"], 2, True)

    def test_external_writes_count_immediately(self):
        other = self.root / "elsewhere"
        other.mkdir()
        cfg = dict(min_free_gb=0, max_storage_gb=0.000001)
        automation.require_space(self.job, 800, cfg)
        (other / "new").write_bytes(b"x" * 300)
        with self.assertRaises(automation.DiskFull):
            automation.require_space(self.job, 800, cfg)
        (other / "new").unlink()
        automation.require_space(self.job, 800, cfg)

    def test_no_scan_without_quota_and_no_silent_denial(self):
        with patch.object(automation.os, "scandir", side_effect=PermissionError) as scan:
            automation.require_space(self.job, 1, dict(min_free_gb=0))
            scan.assert_not_called()
            with self.assertRaises(PermissionError):
                automation.require_space(self.job, 1, dict(min_free_gb=0, max_storage_gb=1))

    def test_quota_includes_journal_before_segment_write(self):
        cfg = dict(min_free_gb=0, max_storage_gb=1, quality="best")
        def get(url):
            # Simulate only enough quota remaining for one 188-byte TS packet.
            cfg["max_storage_gb"] = (automation._usage(self.root) + 188) / 1e9
            return b"G" + b"x" * 187, url
        with patch.object(media, "_playlist", return_value=(1, [(1, "https://test/1.ts")])), \
                patch.object(media, "_get", get), self.assertRaises(automation.DiskFull):
            media.download(self.job, cfg, dict(id="x"), "https://test/index.m3u8")
        self.assertEqual((self.job / "indiriliyor.part").stat().st_size, 0)
        self.assertEqual(len((self.job / ".hls.jsonl").read_bytes().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
