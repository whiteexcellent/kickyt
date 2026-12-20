import json
import tempfile
import unittest
from pathlib import Path

import durable
import panel_data


class Report(unittest.TestCase):
    def test_aggregate_only(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / ".uploads-paused").touch()
            with durable._db(root) as db:
                db.execute("INSERT INTO jobs VALUES (?,?,?,?,?)", ("secret_id", "secret_state", 1,
                    json.dumps(dict(waiting_bytes=100, error="secret_error", in_flight="secret_name")), None))
            report = panel_data.diagnostics(root, root)
            self.assertEqual(report['tasks'], {"other":1})
            self.assertTrue(report["paused_uploads"])
            self.assertFalse(report["paused_downloads"])
            self.assertEqual(report["queue_summary"], dict(waiting_space=1, with_error=1, in_flight=1))
            self.assertNotIn("secret", json.dumps(report))
            self.assertNotIn(str(root), json.dumps(report))

    def test_corrupt_queue(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root/durable.DATABASE).write_bytes(b"corrupted" * 90)
            self.assertEqual(panel_data.diagnostics(root, root)["database"], "error")
