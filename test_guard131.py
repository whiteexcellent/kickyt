import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import ui,kickyt,durable

class Guards(unittest.TestCase):
    def test_queued_public_across_pages(self):
        base=Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg=dict(kickyt.DEFAULTS,channel="demo",privacy="private",keep_files=True)
        root=base/cfg["data_dir"]
        for i in range(33):
            d=root/str(i)
            d.mkdir(parents=True)
            durable.write_meta(d,dict(state="queued",selected_privacy="public" if not i else "private",
                settings={"keep_files":bool(i)},error="critical" if not i else ""))
        with patch.object(ui,"BASE",base),patch.object(ui,"config",return_value=cfg),patch.object(ui,"token_problem",return_value=""),patch.object(kickyt,"account_id",return_value="A"),patch.object(ui,"start") as start:
            s=ui.state()
            self.assertTrue(s["public_uploads"] and s["deletes_local"])
            self.assertEqual(s["critical_error"],"critical")
            for data in ({},{"expected_account":"B","confirm_public":True},{"expected_account":"A"}):
                with self.assertRaises(ValueError):
                    ui.action("start",data)
            start.assert_not_called()
            ui.action("start",dict(expected_account="A",confirm_public=True))
            start.assert_called_once()
