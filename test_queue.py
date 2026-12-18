import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import kickyt
import ui


class QueueTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cfg = dict(kickyt.DEFAULTS, channel="example", data_dir=str(self.root))
        self.videos = [dict(id=str(i), _channel_id=7, _end=datetime.now(timezone.utc),
                            duration=90, title=f"Video {i}") for i in range(1, 4)]
        mock = patch.object(kickyt, "finished_vods", return_value=self.videos)
        mock.start()
        self.addCleanup(mock.stop)

    def test_wait_and_deduplicate(self):
        active = kickyt.queue_vod(self.root, self.videos[2])
        kickyt.queue_vod(self.root, self.videos[0], "skipped")
        kickyt.select_vods(self.cfg, self.root, ["2", "1"])
        with self.assertRaises(ValueError):
            kickyt.select_vods(self.cfg, self.root, ["1"])
        for state in ("download", "ended", "merged", "done"):
            kickyt.write_meta(active, {**kickyt.read_meta(active), "state": state})
            kickyt.advance_queue(self.cfg, self.root)
            expected = "download" if state == "done" else "queued"
            self.assertEqual(kickyt.read_meta(self.root / "vod_1")["state"], expected)
            self.assertEqual(kickyt.read_meta(self.root / "vod_2")["state"], "queued")

    def test_invalid_selection(self):
        with self.assertRaises(ValueError):
            kickyt.select_vods(self.cfg, self.root, ["1", "../x"])
        self.assertFalse(list(self.root.iterdir()))

    def test_explorer(self):
        d = kickyt.queue_vod(self.root, self.videos[0])
        video = d / "video_00.mp4"
        video.write_bytes(b"sample")
        with patch.object(ui, "config", return_value=self.cfg), patch.object(ui.subprocess, "Popen") as launch:
            with self.assertRaises(ValueError):
                ui.reveal({"key": "../token.json"})
            ui.reveal({"key": ui.local_files()[0]["key"]})
            # Windows TEMP may use an 8.3 alias while reveal() resolves the full path.
            launch.assert_called_once_with(["explorer.exe", "/select,", str(video.resolve(strict=True))])
            self.assertTrue(Path(launch.call_args.args[0][2]).samefile(video))


if __name__ == "__main__":
    unittest.main()
