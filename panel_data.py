"""Read a bounded page from the task database. Never export account or job data in diagnostics."""
from contextlib import closing
import json
import shutil
import sqlite3
import sys
import durable
import version

PAGE_SIZE = 30

def page(root, number):
    dbfile = root / durable.DATABASE
    if not dbfile.is_file():
        rows = durable.snapshot(root, reverse=True, skip_history=True)
        total = len(rows)
        pages = max(1, (total + PAGE_SIZE-1)//PAGE_SIZE)
        number = min(max(number,1), pages)
        return rows[(number-1)*PAGE_SIZE:number*PAGE_SIZE], number, pages, total
    with closing(sqlite3.connect(dbfile.resolve().as_uri()+"?mode=ro", uri=True, timeout=2)) as con:
        con.execute("BEGIN")
        total, = con.execute("SELECT COUNT(*) FROM jobs WHERE state!='skipped'").fetchone()
        pages = max(1, (total + PAGE_SIZE-1)//PAGE_SIZE)
        number = min(max(number,1), pages)
        rows = con.execute("""SELECT folder,payload FROM jobs WHERE state!='skipped'
            ORDER BY CASE WHEN state='done' THEN 1 ELSE 0 END, rowid DESC LIMIT ? OFFSET ?""",
            (PAGE_SIZE,(number-1)*PAGE_SIZE)).fetchall()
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
    return result,number,pages,total

def diagnostics(root, base):
    stats = {}
    database = root / durable.DATABASE
    status = "empty"
    if database.is_file():
        try:
            with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as con:
                status = "ok" if con.execute("PRAGMA quick_check(1)").fetchone()==("ok",) else "error"
                for state,count in con.execute("SELECT state,count(*) FROM jobs GROUP BY state"):
                    key = state if state in ('download','ended','merged','queued','done','recording','verifying','backup','cleanup','skipped','needs_review') else 'other'
                    stats[key] = stats.get(key,0)+count
        except sqlite3.Error:
            status = "error"
    return dict(version=version.VERSION, platform=sys.platform, database=status, tasks=stats,
                free_bytes=shutil.disk_usage(root if root.exists() else base).free,
                ffmpeg=bool(shutil.which("ffmpeg")), ffprobe=bool(shutil.which("ffprobe")))
