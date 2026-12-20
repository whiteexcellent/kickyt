import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import safe_logs
import updater


class Retention(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_only_managed_rotations_expire(self):
        path = self.base / "worker.out"
        old = time.time() - safe_logs.RETENTION - 10
        for name in ("worker.out.1", "worker.out.keep", "worker.out.4"):
            file = self.base / name
            file.write_text("old")
            os.utime(file, (old, old))
        safe_logs.drain(io.BytesIO(b"new\n"), path)
        self.assertFalse((self.base / "worker.out.1").exists())
        self.assertEqual((self.base / "worker.out.keep").read_text(), "old")
        self.assertEqual((self.base / "worker.out.4").read_text(), "old")

    def test_continuation_cannot_leak(self):
        path = self.base / "worker.out"
        safe_logs.drain(io.BytesIO(b"Bearer " + b"x"*17000 + b"secret-tail\nOK\n"), path)
        self.assertEqual(path.read_text().splitlines(), ["Bearer ***", "OK"])

    def test_snapshot_includes_external_flags(self):
        root = self.base / "custom"
        root.mkdir()
        (self.base / "config.json").write_text('{"data_dir":"custom"}')
        for flag in (".uploads-paused", ".downloads-paused", ".eco-mode"):
            (root / flag).touch()
        target = updater._snapshot_data(self.base, "1.2.1")
        manifest = json.loads((target / "snapshot.json").read_bytes())
        self.assertEqual(set(manifest["files"]), {"config.json", ".uploads-paused", ".downloads-paused", ".eco-mode"})
        with patch.object(updater.recovery, "_write", side_effect=lambda p, obj:p.write_text("{}")):
            with self.assertRaises(RuntimeError):
                updater._snapshot_data(self.base, "1.2.1")
        self.assertEqual(list(self.base.glob(".kickyt-data-*")), [target])
