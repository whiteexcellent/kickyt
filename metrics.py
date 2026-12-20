"""Disposable telemetry, separate from the authoritative job ledger."""
from contextlib import closing
import ctypes
import datetime as dt
import os
from pathlib import Path
import sqlite3
import subprocess
import threading
import time

_DB = "transfer-metrics.sqlite3"
_ECO = ".eco-mode"


def eco(root):
    return (Path(root) / _ECO).is_file()


def set_eco(root, enabled):
    if type(enabled) is not bool:
        raise ValueError("Ekonomik mod için geçersiz seçim.")
    root.mkdir(exist_ok=True, parents=True)
    flag = root / _ECO
    if enabled:
        if not flag.exists():
            flag.touch(exist_ok=False)
    else:
        flag.unlink(missing_ok=True)


def _path(root):
    path = root / _DB
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise OSError("Ölçüm dosyası güvenli değil.")
    return path


def _store(d, stage, progress, rate, eta, size, estimated, traffic):
    with closing(sqlite3.connect(_path(d.parent), timeout=.2)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS latest(job TEXT PRIMARY KEY,
            stage TEXT, percent REAL, speed REAL, eta REAL, size INTEGER,
            total INTEGER, updated REAL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS daily(day TEXT PRIMARY KEY,
                   downloaded INTEGER, uploaded INTEGER)""")
        now = time.time()
        db.execute("DELETE FROM latest WHERE updated < ?", (now - 3600,))
        db.execute("INSERT OR REPLACE INTO latest VALUES(?,?,?,?,?,?,?,?)",
                   (d.name, stage, progress, rate, eta, size, estimated, now))
        if traffic:
            today = dt.date.today()
            db.execute("DELETE FROM daily WHERE day < ?", ((today-dt.timedelta(days=400)).isoformat(),))
            db.execute("""INSERT INTO daily VALUES(?,?,?) ON CONFLICT(day) DO UPDATE SET
                downloaded=downloaded+excluded.downloaded, uploaded=uploaded+excluded.uploaded""",
                       (today.isoformat(), traffic if stage == "download" else 0,
                        traffic if stage == "upload" else 0))


class Meter:
    """Rates since this transfer started. Never count prior resumable bytes twice."""
    def __init__(self, d, stage, total):
        self.d = Path(d)
        self.stage = stage
        self.total = total
        self.active = (self.d / "meta.json").is_file() and total > 0
        self.reset(0)

    def reset(self, done, size=None):
        self.offset = self.high_water = done
        self.base = self.saved = done if size is None else size
        self.started = time.monotonic()
        self.last = None
        self.day = dt.date.today()

    def update(self, done, size=None):
        if not self.active or done < self.high_water:
            return
        now = time.monotonic()
        if (done < self.total and self.last is not None and self.day == dt.date.today()
                and now - self.last < (6 if eco(self.d.parent) else 1)):
            return
        self.high_water = done
        self.last = now
        elapsed = now - self.started
        done = min(self.total, done)
        progress = 100 * done / self.total
        eta = (self.total - done) * elapsed / (done-self.offset) if done > self.offset else None
        rate, estimate, traffic = None, None, 0
        if self.stage in ("download", "upload"):
            size = int(done if size is None else size)
            traffic = max(0, size - self.saved)
            rate = (size-self.base)/elapsed if elapsed >= .1 else None
            estimate = self.total if self.stage == "upload" else (
                max(size, round(size * self.total / done)) if done else None)
        try:
            _store(self.d, self.stage, progress, rate, eta, size, estimate, traffic)
            self.saved += traffic
            self.day = dt.date.today()
        except (sqlite3.Error, OSError, OverflowError):
            # Job success and resumability must never depend on optional telemetry.
            pass


def run_ffmpeg(d, stage, seconds, args):
    """Consume FFmpeg's real media timestamps without buffering the process output."""
    meter = Meter(d, stage, seconds)
    command = [args[0], "-progress", "pipe:1", "-nostats", *args[1:]]
    saving = eco(d.parent)
    if saving and stage == "decode" and "-threads:v" in command:
        command[command.index("-threads:v") + 1] = "1"
    flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" and saving else 0
    with subprocess.Popen(command, stdout=subprocess.PIPE, creationflags=flags) as proc:
        try:
            for line in proc.stdout:
                if line.startswith(b"out_time_us="):
                    try:
                        stamp = int(line.split(b"=",1)[1])
                    except ValueError:
                        continue
                    meter.update(min(stamp/1e6, seconds*.999))
            if proc.wait():
                raise subprocess.CalledProcessError(proc.returncode, args)
        except BaseException:
            proc.kill()
            raise
    meter.update(seconds)


# Windows exposes a counter per process and per physical engine. Sum across
# processes on each engine, then report the busiest engine, as Task Manager does.
_gpu_lock = threading.Lock()
_query = _counter = None


def _gpu():
    global _query, _counter
    if os.name != "nt":
        return None
    with _gpu_lock:
        pdh = ctypes.windll.pdh
        ref, handle, word = ctypes.byref, ctypes.c_void_p, ctypes.c_uint32
        if _query is None:
            q, c = handle(), handle()
            if pdh.PdhOpenQueryW(None, 0, ref(q)):
                return None
            path = r"\GPU Engine(*)\Utilization Percentage"
            if pdh.PdhAddEnglishCounterW(q, path, 0, ref(c)) or pdh.PdhCollectQueryData(q):
                pdh.PdhCloseQuery(q)
                return None
            _query, _counter = q, c
            return None
        if pdh.PdhCollectQueryData(_query):
            pdh.PdhCloseQuery(_query)
            _query = _counter = None
            return None

        class Item(ctypes.Structure):
            _fields_ = [("name", ctypes.c_wchar_p), ("status", word), ("value", ctypes.c_double)]

        size, count = word(), word()
        get = pdh.PdhGetFormattedCounterArrayW
        get(_counter, 0x200, ref(size), ref(count), None)
        if not 0 < size.value <= 16*1024**2:
            return None
        buf = ctypes.create_string_buffer(size.value)
        if get(_counter, 0x200, ref(size), ref(count), buf) or count.value*ctypes.sizeof(Item) > len(buf):
            return None
        values = ctypes.cast(buf, ctypes.POINTER(Item))
        engines = {}
        for i in range(count.value):
            item = values[i]
            if item.status in (0, 1) and item.name and 0 <= item.value <= 100:
                engine = item.name.split("_luid_")[-1]
                engines[engine] = engines.get(engine, 0) + item.value
        return round(min(100, max(engines.values())), 1) if engines else None


def _resources():
    result = {"cpu": None, "ram": None, "gpu": None}
    try:
        import psutil
        result.update(cpu=psutil.cpu_percent(interval=.1), ram=psutil.virtual_memory().percent)
    except (ImportError, OSError):
        pass
    try:
        result["gpu"] = _gpu()
    except (OSError, AttributeError):
        pass
    return result


_sample_lock = threading.Lock()
_sample = None


def _sample_resources(saving):
    """Reuse a physical system sample across browser tabs and overlapping requests."""
    global _sample
    with _sample_lock:
        age = 10 if saving else 2
        if _sample is None or not 0 <= time.monotonic() - _sample[0] < age:
            values = _resources()
            _sample = time.monotonic(), values
        return dict(_sample[1])


def snapshot(root):
    saving = eco(root)
    result = dict(eco=saving, live=[], days=[], months=[], **_sample_resources(saving))
    try:
        path = _path(root)
        if not path.is_file():
            return result
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=.2)) as db:
            db.row_factory = sqlite3.Row
            now = time.time()
            paused = {stage for stage, flag in (("download", ".downloads-paused"), ("upload", ".uploads-paused"))
                      if (Path(root) / flag).exists()}
            for row in db.execute("SELECT * FROM latest WHERE updated>? AND percent<100 ORDER BY updated DESC LIMIT 20",
                                  (now - 120,)):
                item = dict(row)
                item["paused"] = item["stage"] in paused
                item["stale"] = now - item["updated"] > 20
                if item["paused"] or item["stale"]:
                    item.update(speed=None, eta=None)
                item["remaining"] = (max(0,item["total"]-item["size"])
                                     if item["total"] is not None and item["size"] is not None else None)
                result["live"].append(item)
            today = dt.date.today()
            first_month = today.replace(day=1)
            for _ in range(11):
                first_month = (first_month - dt.timedelta(days=1)).replace(day=1)
            result["days"] = [list(r) for r in db.execute(
                "SELECT * FROM daily WHERE day BETWEEN ? AND ? ORDER BY day",
                ((today-dt.timedelta(days=29)).isoformat(),today.isoformat()))]
            result["months"] = [list(r) for r in db.execute(
                """SELECT substr(day,1,7), sum(downloaded), sum(uploaded) FROM daily
                WHERE day BETWEEN ? AND ? GROUP BY 1 ORDER BY 1""",
                (first_month.isoformat(),today.isoformat()))]
    except (sqlite3.Error, OSError):
        result["unavailable"] = True
    return result
