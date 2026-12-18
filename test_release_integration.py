import json
import sqlite3
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import archive
import durable
import kickyt
import ui
import updater


class IntegratedChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for context in (patch.object(ui, "BASE", self.root), patch.dict(ui.jobs, clear=True),
                        patch.object(kickyt, "TOKEN", self.root / "token.json")):
            context.start()
            self.addCleanup(context.stop)

    def test_only_explicit_private_mode_dispatches(self):
        with patch.object(ui, "start") as start:
            for payload in ({}, {"mode":"private"}, {"mode":"private","confirm":1}, {"mode":"public","confirm":True}):
                with self.assertRaises(ValueError):
                    ui.action("youtube-test", payload)
            start.assert_not_called()
            ui.action("youtube-test", {"mode":"verify"})
            start.assert_called_once_with("youtube_test", ["--verify"])
            start.reset_mock()
            ui.action("youtube-test", {"mode":"private", "confirm":True})
            start.assert_called_once_with("youtube_test", ["--upload-private"])

    def test_frozen_uses_check_entry_and_excludes_worker(self):
        with patch.object(sys, "frozen", True, create=True), patch.object(ui, "token_problem", return_value=""), \
                patch.object(ui.subprocess,"Popen") as popen:
            popen.return_value.poll.return_value = None
            ui.action("youtube-test", {"mode":"verify"})
            self.assertEqual(popen.call_args.args[0], [sys.executable, "--youtube-check", "--verify"])
            for command in ("worker","youtube_test"):
                with self.assertRaises(ValueError):
                    ui.start(command, [])
            with self.assertRaises(ValueError):
                ui.action("auth", {})
            popen.assert_called_once()

    def test_one_connection_and_sqlite_survives_lost_mirror(self):
        root = self.root / "kayitlar"
        for i in range(20):
            folder = root / str(i)
            folder.mkdir(parents=True)
            durable.write_meta(folder, {"state":"done" if i%2 else "skipped", "date":"today",
                                        "title":"test","uploaded":{},"sessions":{"private":"never-echo"}})
            (folder / "meta.json").unlink()
        (folder / "sohbet_video_00_test.mp4").write_bytes(b"x")
        with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as con:
            state = ui.state()
            self.assertEqual(con.call_count, 1)
        self.assertEqual(len(state["videos"]), 10)
        self.assertNotIn("never-echo",json.dumps(state))
        self.assertEqual(ui.local_files()[0]["name"], "sohbet_video_00_test.mp4")

    def test_snapshot_handles_unmigrated_folder(self):
        d = self.root / "old"
        d.mkdir()
        (d / "meta.json").write_text('{"state":"download"}')
        self.assertEqual(durable.snapshot(self.root, ("download",)), [(d, {"state":"download"})])
        self.assertFalse((self.root / durable.DATABASE).exists())

    def test_unchanged_partial_is_not_reprobed(self):
        path = self.root / "sample.part"
        path.write_bytes(b"abc")
        with patch.object(archive.subprocess, "check_output", return_value=b"1.25") as ffprobe:
            archive.probe(path, 2)
            archive.probe(path, 2)
            ffprobe.assert_called_once()
            path.write_bytes(b"abcdef")
            self.assertEqual(archive.probe(path,2)["bytes"],6)
            self.assertEqual(ffprobe.call_count,2)

    def test_update_and_overlay_commands(self):
        page = ui.panel_bytes()
        self.assertIn(b"overlayForm", page)
        self.assertIn(b"update-check", page)
        with patch.object(updater, "check") as check, patch.object(updater, "set_auto") as auto:
            ui.action("update-check", {})
            check.assert_called_once()
            with self.assertRaises(ValueError):
                ui.action("update-auto", {"enabled":"false"})
            ui.action("update-auto", {"enabled":False})
            auto.assert_called_once_with(False)
        self.assertEqual(ui.action("overlay", {"cancel":True}), {"ok":True})
