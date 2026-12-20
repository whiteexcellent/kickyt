"""Read a bounded page from the task database. Never export account or job data in diagnostics."""
from contextlib import closing
import json
from datetime import datetime, timezone
import shutil
import sqlite3
import sys
import durable
import version

PAGE_SIZE = 30

def _risk(summary, state, privacy, keep, error):
    if state in ("done","empty","skipped"):
        return
    if privacy == "public":
        summary["public_uploads"] = True
    if not keep:
        summary["deletes_local"] = True
    if state == "needs_review" or error:
        import safe_logs
        summary.setdefault("critical_error", safe_logs.clean(error or "İnceleme bekleyen görev var.")[:300])


def page(root, number, summary=None):
    dbfile = root / durable.DATABASE
    if not dbfile.is_file():
        rows = durable.snapshot(root, reverse=True, skip_history=True)
        if summary is not None:
            for _,m in rows:
                _risk(summary,m.get("state"),m.get("selected_privacy"),m.get("settings",{}).get("keep_files"),m.get("error"))
        total = len(rows)
        pages = max(1, (total + PAGE_SIZE-1)//PAGE_SIZE)
        number = min(max(number,1), pages)
        return rows[(number-1)*PAGE_SIZE:number*PAGE_SIZE], number, pages, total
    with closing(sqlite3.connect(dbfile.resolve().as_uri()+"?mode=ro", uri=True, timeout=2)) as con:
        con.execute("BEGIN")
        if summary is not None:
            for row in con.execute("""SELECT state,json_extract(payload,'$.selected_privacy'),
                json_extract(payload,'$.settings.keep_files'),json_extract(payload,'$.error')
                FROM jobs WHERE state NOT IN ('done','empty','skipped')"""):
                _risk(summary,*row)
        # Never sort full JSON payloads (including old upload sessions) into a temporary table.
        active, done = con.execute("""SELECT COUNT(*) FILTER(WHERE state NOT IN ('done','skipped')),
            COUNT(*) FILTER(WHERE state='done') FROM jobs""").fetchone()
        total = active + done
        pages = max(1, (total + PAGE_SIZE-1)//PAGE_SIZE)
        number = min(max(number,1), pages)
        offset = (number-1)*PAGE_SIZE
        rows = []
        if offset < active:
            rows = con.execute("""SELECT folder,payload FROM jobs
                WHERE state NOT IN ('done','skipped') ORDER BY rowid DESC LIMIT ? OFFSET ?""",
                (PAGE_SIZE,offset)).fetchall()
        if len(rows) < PAGE_SIZE and done:
            rows += con.execute("""SELECT folder,payload FROM jobs WHERE state='done'
                ORDER BY rowid DESC LIMIT ? OFFSET ?""",
                (PAGE_SIZE-len(rows),max(0,offset-active))).fetchall()
    return _decode(root,rows),number,pages,total


def file_batch(root, before=0, folder=None):
    """Limit filesystem scans per refresh. Keyset cursor is stable across new inserts."""
    dbfile = root / durable.DATABASE
    if not dbfile.is_file():
        jobs = durable.snapshot(root, reverse=True, skip_history=True)
        return [(d,m) for d,m in jobs if folder is None or d.name == folder], 0
    with closing(sqlite3.connect(dbfile.resolve().as_uri()+"?mode=ro", uri=True, timeout=2)) as con:
        if folder is not None:
            rows = con.execute("SELECT folder,payload FROM jobs WHERE folder=? AND state!='skipped'", (folder,))
            return _decode(root, rows), 0
        records = con.execute("""SELECT rowid,folder,payload FROM jobs
            WHERE state!='skipped' AND rowid<=? ORDER BY rowid DESC LIMIT ?""",
            (before or 2**63-1, PAGE_SIZE+1)).fetchall()
    cursor = records.pop()[0] if len(records) > PAGE_SIZE else 0
    return _decode(root, ((d,m) for _,d,m in records)), cursor


def _decode(root,rows):
    result = []
    for name, payload in rows:
        d = root / name
        if not name or name in ('.','..') or d.parent != root or d.is_symlink():
            continue
        try:
            meta = json.loads(payload)
            if isinstance(meta, dict) and isinstance(meta.get("state"),str):
                result.append((d,meta))
        except ValueError:
            continue
    return result

def diagnostics(root, base):
    stats = {}
    counts = dict(waiting_space=0, in_flight=0, with_error=0)
    database = root / durable.DATABASE
    status = "empty"
    if database.is_file():
        try:
            with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as con:
                status = "ok" if con.execute("PRAGMA quick_check(1)").fetchone()==("ok",) else "error"
                for state,count in con.execute("SELECT state,count(*) FROM jobs GROUP BY state"):
                    key = state if state in ('download','ended','merged','queued','done','recording','verifying','backup','cleanup','skipped','needs_review') else 'other'
                    stats[key] = stats.get(key,0)+count
                # Use only aggregate integers. Never copy strings, paths or IDs into a report.
                counts.update(zip(counts, con.execute("""
                    SELECT count(*) FILTER (WHERE json_extract(payload,'$.waiting_bytes')>0),
                           count(*) FILTER (WHERE json_extract(payload,'$.in_flight') IS NOT NULL),
                           count(*) FILTER (WHERE json_extract(payload,'$.error') IS NOT NULL)
                    FROM jobs WHERE state NOT IN ('done','skipped')""").fetchone()))
        except sqlite3.Error:
            status = "error"
    return dict(version=version.VERSION, platform=sys.platform, database=status, tasks=stats,
                generated_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                sqlite_version=sqlite3.sqlite_version, queue_summary=counts,
                paused_downloads=(root / ".downloads-paused").exists(),
                paused_uploads=(root / ".uploads-paused").exists(),
                eco=(root / ".eco-mode").exists(),
                free_bytes=shutil.disk_usage(root if root.exists() else base).free,
                ffmpeg=bool(shutil.which("ffmpeg")), ffprobe=bool(shutil.which("ffprobe")))


def archive_jobs(root, rows):
    """Return the current archive's jobs plus off-page active transfers."""
    dbfile = root / durable.DATABASE
    if not dbfile.is_file():
        return durable.snapshot(root, skip_history=True)
    keys = sorted({"vod_" + str(row["id"]) for row in rows})
    with closing(sqlite3.connect(dbfile.resolve().as_uri()+"?mode=ro", uri=True, timeout=2)) as con:
        con.execute("BEGIN")
        data = con.execute("SELECT folder,payload FROM jobs WHERE state='download'").fetchall()
        for i in range(0, len(keys), 400):
            batch = keys[i:i+400]
            placeholders = ",".join("?" for _ in batch)
            data.extend(con.execute("SELECT folder,payload FROM jobs WHERE state NOT IN ('skipped','download') "
                                    f"AND folder IN ({placeholders})", batch))
    return _decode(root, data)
