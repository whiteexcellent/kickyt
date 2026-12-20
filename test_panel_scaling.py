import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import durable
import panel_data
import ui


class PanelScaling(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / "kayitlar"
        self.root.mkdir()
        self.enterContext(patch.object(ui,"BASE",self.base))
        with durable._db(self.root) as db:
            for n in range(2000):
                state = "download" if n in (3, 8) else "done"
                db.execute("INSERT INTO jobs VALUES(?,?,?,?,NULL)",(f"vod_{n}",state,1,
                    json.dumps(dict(state=state,title=str(n),date="today",id=str(n)))))

    def test_bounded_archive(self):
        with patch.object(panel_data.json,"loads",wraps=json.loads) as decode:
            result = panel_data.archive_jobs(self.root,[{"id":"3"},{"id":"23"}])
            self.assertEqual(decode.call_count,3)
            self.assertEqual({d.name for d,m in result},{"vod_3","vod_8","vod_23"})

    def test_history_boundary(self):
        rows, _, pages, total = panel_data.page(self.root,1)
        self.assertEqual((pages,total),(67,2000))
        self.assertEqual([m["id"] for _,m in rows[:3]],["8","3","1999"])
        self.assertEqual(panel_data.page(self.root,2)[0][0][1]["id"],"1971")

    def test_files_stable_across_insert(self):
        for n in (1999,1969):
            folder=self.root/f"vod_{n}"
            folder.mkdir()
            (folder/"video_00.mp4").touch()
        with patch.object(panel_data.json,"loads",wraps=json.loads) as decode:
            first=ui.local_files(before=0)
            self.assertEqual(decode.call_count,panel_data.PAGE_SIZE)
        with durable._db(self.root) as db:
            db.execute("INSERT INTO jobs VALUES('new','done',1,?,NULL)",(json.dumps({"state":"done"}),))
        second=ui.local_files(before=int(first["cursor"]))
        self.assertEqual([m["title"] for m in first["files"]],["1999"])
        self.assertEqual([m["title"] for m in second["files"]],["1969"])
