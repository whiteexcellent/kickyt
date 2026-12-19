"""Optional public Kick replay reader. Video transfers never wait for chat HTTP."""
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlencode
import urllib.request
import urllib.error

import automation
import durable

DB = "chat.sqlite3"
log = logging.getLogger("kickyt.chat")
_MAX_PAGE = 2 * 1024**2
_MAX_MESSAGES = 100_000
_workers = {}
_guard = threading.Lock()


class Denied(Exception):
    pass


class SlowDown(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise Denied()


def _fetch(url):
    # Public pages only. Never send a token, session cookie or browser credentials.
    opener = urllib.request.build_opener(_NoRedirect())
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "KickYT"})
    try:
        with opener.open(req, timeout=12) as response:
            raw = response.read(_MAX_PAGE + 1)
            if len(raw) > _MAX_PAGE:
                raise ValueError("Sohbet sayfası çok büyük.")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        with exc:
            if exc.code in (429, 503):
                value = exc.headers.get("Retry-After", "")
                if value.isdigit() and len(value) < 11:
                    raise SlowDown(max(60, int(value))) from None
                from email.utils import parsedate_to_datetime
                try:
                    delay = parsedate_to_datetime(value).timestamp() - time.time()
                except (TypeError, ValueError, OverflowError):
                    delay = 120
                raise SlowDown(max(60, delay)) from None
            if 300 <= exc.code < 500:
                raise Denied() from None
            raise


def _connect(root):
    path = root / DB
    if path.is_symlink():
        raise ValueError("Geçersiz sohbet veritabanı.")
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS progress(
        job TEXT PRIMARY KEY, channel TEXT, cid TEXT, start INTEGER, stop INTEGER,
        stamp INTEGER, due REAL DEFAULT 0, errors INTEGER DEFAULT 0,
        state TEXT DEFAULT 'pending', reason TEXT DEFAULT '', count INTEGER DEFAULT 0, stalls INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS messages(
        job TEXT NOT NULL, mid TEXT NOT NULL, at INTEGER NOT NULL, username TEXT, body TEXT,
        PRIMARY KEY(job,mid));
    CREATE INDEX IF NOT EXISTS chat_time ON messages(job,at);
    """)
    return db


def _register(db, folder, meta, cfg):
    if not (cfg.get("capture_chat") is True and meta.get("capture_chat") is True
            and meta.get("selected_channel") == cfg["channel"]):
        return
    if meta["state"] in ("skipped", "queued", "needs_review", "empty"):
        return
    cid = str(meta.get("channel_id") or "")
    if meta.get("id") is not None:
        if not re.fullmatch(r"[1-9][0-9]{0,19}", cid):
            return
        end = int(float(meta.get("end_ts") or 0)*1000)
        begin = end - round(float(meta.get("duration") or 0)*1000)
    else:
        begin = int(float(meta.get("start_ts") or 0)*1000)
        end = None if meta["state"] == "recording" else int(float(meta.get("last_seen") or 0)*1000)
    if begin <= 0 or (end is not None and not begin < end <= begin + 604800000):
        return
    with db:
        db.execute("""INSERT INTO progress(job,channel,cid,start,stop,stamp)
            VALUES(?,?,?,?,?,?) ON CONFLICT(job) DO UPDATE SET stop=excluded.stop
            WHERE progress.channel=excluded.channel AND progress.start=excluded.start
              AND progress.stop IS NULL""", (folder.name, cfg["channel"], cid, begin, end, begin))


def _rows(payload, cid, start, stop):
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise ValueError("Bilinmeyen sohbet biçimi.")
    data = payload["data"]
    messages = data.get("messages")
    if not isinstance(messages, list) or str(data.get("channel_id", cid)) != cid:
        raise ValueError("Sohbet kanalı uyuşmuyor.")
    rows, removed, last = [], [], 0
    for msg in messages:
        if not isinstance(msg, dict) or str(msg.get("channel_id", cid)) != cid:
            raise ValueError("Mesaj kanalı uyuşmuyor.")
        mid = msg.get("id")
        if type(mid) not in (int, str) or not 1 <= len(str(mid)) <= 128:
            continue
        if msg.get("deleted_at") or msg.get("is_deleted"):
            removed.append(str(mid))
            continue
        try:
            dt = datetime.fromisoformat(msg["created_at"])
            if dt.tzinfo is None:
                continue
            ms = int(dt.timestamp()*1000)
        except (OverflowError, ValueError, KeyError, TypeError, OSError):
            continue
        last = max(last, ms)
        if not start <= ms < stop:
            continue
        sender, txt = msg.get("sender"), msg.get("content")
        name = sender.get("username") if isinstance(sender, dict) else None
        if isinstance(txt, str) and isinstance(name, str) and txt.strip() and name.strip():
            rows.append((str(mid), ms, name[:96], txt[:1024]))
    if messages and not last and not removed:
        raise ValueError("Mesaj zamanı doğrulanamadı.")
    return rows, removed, last


def _page(db, row, root, cfg):
    job, cid = row["job"], row["cid"]
    stop = row["stop"] if row["stop"] is not None else int((time.time()-30)*1000)
    stamp = row["stamp"]
    if stamp >= stop:
        with db:
            db.execute("UPDATE progress SET due=?,state=? WHERE job=?",
                       (time.time()+10, "done" if row["stop"] is not None else "pending", job))
        return
    automation.require_space(root/job, 8*1024**2, cfg)
    if not cid:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", cfg["channel"]):
            raise Denied()
        info = _fetch("https://kick.com/api/v2/channels/" + cfg["channel"])
        cid = str(info["id"])
        if not re.fullmatch(r"[1-9][0-9]{0,19}", cid) or str(info.get("slug", "")).lower() != cfg["channel"]:
            raise Denied()
    if not re.fullmatch(r"[1-9][0-9]{0,19}", cid):
        raise Denied()
    stamp_text = datetime.fromtimestamp(stamp/1000, timezone.utc).isoformat(timespec="milliseconds")
    url = f"https://kick.com/api/v2/chat/{cid}?" + urlencode({"start_time": stamp_text.replace("+00:00", "Z")})
    rows, removed, last = _rows(_fetch(url), cid, row["start"], stop)
    # Empty windows advance. A stale nonempty window is retried at most twice.
    stale = bool(last and last <= stamp)
    stalls = row["stalls"]+1 if stale else 0
    position = min(stop, last if last > stamp else stamp + (1 if stale else 8000))
    with db:
        count = row["count"]
        for mid in removed:
            count -= db.execute("DELETE FROM messages WHERE job=? AND mid=?", (job,mid)).rowcount
        deleted = set(removed)
        for record in rows:
            if count >= _MAX_MESSAGES:
                break
            if record[0] not in deleted:
                count += db.execute("INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?)", (job,*record)).rowcount
        state = "done" if row["stop"] is not None and position >= stop else "pending"
        reason = ""
        if count >= _MAX_MESSAGES:
            state, reason = "blocked", "Mesaj sınırına ulaşıldı."
        elif stalls >= 3:
            state, reason = "blocked", "Sohbet sayfası ilerlemiyor. Kayıt kısmi."
        db.execute("""UPDATE progress SET cid=?,stamp=?,count=?,state=?,reason=?,stalls=?,due=?,errors=0
                      WHERE job=?""", (cid,position,count,state,reason,stalls,time.time()+1,job))


def _attempt(db, row, root, profile):
    try:
        _page(db, row, root, profile)
        return 0
    except Exception as exc:
        failed = row["errors"]+1
        blocked = isinstance(exc, Denied) or failed >= 6
        delay = float(exc.args[0]) if isinstance(exc, SlowDown) else min(3600, 15*2**failed)
        reason = "Erişim reddedildi." if isinstance(exc, Denied) else (
            "Disk alanı yetersiz." if isinstance(exc, automation.DiskFull) else "Sohbet alınamadı.")
        log.warning("%s %s (%s)", row["job"], reason, type(exc).__name__)
        with db:
            db.execute("UPDATE progress SET errors=?,due=?,state=?,reason=? WHERE job=?",
                       (failed,time.time()+delay,"blocked" if blocked else "pending",reason,row["job"]))
            if isinstance(exc, SlowDown):
                db.execute("UPDATE progress SET due=max(due,?) WHERE state='pending'", (time.time()+delay,))
        return delay if isinstance(exc, SlowDown) else 0


def _loop(root, profiles, stop, idle, wake):
    refresh, marker, eligible = 0, None, set()
    try:
        with closing(_connect(root)) as db:
            while not stop.is_set():
                try:
                    if time.monotonic() >= refresh or wake.is_set():
                        wake.clear()
                        current = (root / durable.DATABASE).stat().st_mtime_ns
                        if current != marker:
                            eligible.clear()
                            for folder, meta in durable.snapshot(root, skip_history=True):
                                cfg = profiles.get(meta.get("selected_channel"))
                                if (cfg and meta.get("capture_chat") is True and folder.is_dir()
                                        and meta.get("state") not in ("queued", "needs_review", "empty")):
                                    try:
                                        _register(db, folder, meta, cfg)
                                    except (ValueError, TypeError, OverflowError):
                                        continue
                                    eligible.add((folder.name, cfg["channel"]))
                            marker = current
                        refresh = time.monotonic() + 20
                    row = next((r for r in db.execute("SELECT * FROM progress WHERE state='pending' ORDER BY due")
                                if (r["job"],r["channel"]) in eligible), None)
                    if not row:
                        idle.set()
                        wake.wait(2)
                        continue
                    idle.clear()
                    if row["due"] > time.time():
                        wake.wait(min(2, row["due"]-time.time()))
                        continue
                    _attempt(db, row, root, profiles[row["channel"]])
                    stop.wait(1)
                except Exception as exc:
                    log.warning("Sohbet kaydı bekliyor (%s)", type(exc).__name__)
                    stop.wait(10)
    except Exception as exc:
        log.warning("Sohbet kaydı başlatılamadı (%s)", type(exc).__name__)
    finally:
        idle.set()
        with _guard:
            _workers.pop(root, None)


def start(root, profiles):
    root = Path(root)
    active = {cfg["channel"]: cfg for cfg in profiles if cfg.get("capture_chat") is True}
    if not active:
        return threading.Event()
    with _guard:
        if root not in _workers:
            args = threading.Event(), threading.Event(), threading.Event()
            _workers[root] = args
            threading.Thread(target=_loop, args=(root,active,*args), name="KickYT-chat", daemon=True).start()
        return _workers[root][0]


def drain(root, profiles, timeout=30):
    with _guard:
        worker = _workers.get(Path(root))
    if worker:
        stop, idle, wake = worker
        idle.clear()
        wake.set()
        idle.wait(timeout)
        stop.set()
        wake.set()


@lru_cache(maxsize=3)
def _summary(path, mtime):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.25)) as db:
        return {name: f"{count} mesaj · " + {"done":"Tarama bitti", "pending":"Sohbet bekliyor",
                    "blocked":"Sohbet durdu"}.get(state, "") + (" · " + reason if reason else "")
                for name,count,state,reason in db.execute("SELECT job,count,state,reason FROM progress")}


def status(folder):
    path = folder.parent / DB
    try:
        if not path.is_file() or path.is_symlink():
            return ""
        return _summary(path, path.stat().st_mtime_ns).get(folder.name, "")
    except (OSError, sqlite3.Error):
        return "Sohbet bilgisi okunamadı."


def stored(source, meta, duration):
    """Return the selected part's local replay as supported overlay JSON."""
    import extras
    path = source.parent.parent / DB
    if not path.is_file() or path.is_symlink():
        raise ValueError("Kayıt için sohbet bulunamadı.")
    names = meta.get("retained_names", {})
    origin = next((k for k,v in names.items() if v == source.name), source.name)
    match = re.fullmatch(r"video_([0-9]{1,4})\.mp4", origin)
    if not match:
        raise ValueError("Sohbet başlangıcı belirlenemedi.")
    offset = 0
    for index in range(int(match[1])):
        old = f"video_{index:02d}.mp4"
        prev = source.parent / names.get(old, old)
        if prev.parent != source.parent or prev.resolve() != prev or not prev.is_file():
            raise ValueError("Önceki video kısmı bulunamadı.")
        offset += extras._duration(prev)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=2)) as db:
        job = source.parent.name
        row = db.execute("SELECT start,channel,cid FROM progress WHERE job=?", (job,)).fetchone()
        if (not row or row[1] != meta.get("selected_channel")
                or str(meta.get("channel_id") or row[2]) != row[2]):
            raise ValueError("Sohbet bu kayda ait değil.")
        start = row[0] + round(offset * 1000)
        body = bytearray(b"[")
        for ms,name,msg in db.execute("""SELECT at,username,body FROM messages WHERE job=?
                       AND at>=? AND at<? ORDER BY at""", (job,start,start+round(duration*1000))):
            if len(body) > 1:
                body.extend(b",")
            body.extend(json.dumps({"offset_ms": ms-start,"username":name,"content":msg},
                                  ensure_ascii=False).encode())
            if len(body) > 32*1024**2:
                raise ValueError("Bu kısım için sohbet 32 MiB sınırını aşıyor.")
        if len(body) == 1:
            raise ValueError("Bu kısımda kaydedilmiş mesaj yok.")
        body.extend(b"]")
        return bytes(body)
