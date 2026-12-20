import datetime as dt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import metrics


class P2Resources(unittest.TestCase):
    def test_sample_cache_eco_and_normal(self):
        with patch.object(metrics, "_sample", None), patch.object(metrics, "_resources", return_value={"cpu":2}) as read, patch.object(metrics.time,"monotonic") as clock:
            clock.return_value = 10
            metrics._sample_resources(False)["cpu"] = 100
            clock.return_value = 11
            self.assertEqual(metrics._sample_resources(False)["cpu"], 2)
            clock.return_value = 18
            metrics._sample_resources(True)
            self.assertEqual(read.call_count, 1)
            metrics._sample_resources(False)
            self.assertEqual(read.call_count, 2)

    def test_calendar_windows_and_clock_rollback(self):
        with TemporaryDirectory() as base, patch.object(metrics,"_sample_resources",return_value={}):
            root = Path(base).resolve()
            metrics._store(root/"test", "upload", 100, None, 0, 10, 10, 10)
            today = dt.date.today()
            with metrics.closing(metrics.sqlite3.connect(metrics._path(root))) as db, db:
                for days in (30, 380, -1):
                    db.execute("INSERT INTO daily VALUES (?,?,?)", ((today-dt.timedelta(days=days)).isoformat(), 123,0))
            report=metrics.snapshot(root)
            self.assertEqual(report["days"], [[today.isoformat(),0,10]])
            self.assertEqual(sum(row[1] for row in report["months"]),123)

    def test_eco_reduces_threads_without_changing_input(self):
        args=["ffmpeg","-threads:v","2","-i","test"]
        with TemporaryDirectory() as base, patch.object(metrics.subprocess,"Popen") as spawn:
            spawn.return_value.__enter__.return_value.wait.return_value=0
            root=Path(base)
            metrics.set_eco(root,True)
            metrics.run_ffmpeg(root/"test", "decode", 1, args)
            command=spawn.call_args.args[0]
            self.assertEqual(command[command.index("-threads:v")+1],"1")
            self.assertEqual(args[2],"2")
