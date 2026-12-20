"""Online SQLite queue snapshots. Restore only under the exclusive worker lock."""
from contextlib import closing
from collections import OrderedDict
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time

log = logging.getLogger("kickyt")
_PATTERN = re.compile(r"queue-(\d{18,20})-([a-f0-9]{64})\.sqlite3")


def _copies(root):
    for f in sorted(root.glob("queue-*.sqlite3"), reverse=True):
        if _PATTERN.fullmatch(f.name) and f.is_file() and not f.is_symlink():
            yield f


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _inspect(db, protect=None):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Kuyruk bütünlük denetimi başarısız.")
    updates = []
    for folder, state, rev, payload in db.execute("SELECT folder,state,revision,payload FROM jobs"):
        data = json.loads(payload)
        if (not folder or folder in (".", "..") or Path(folder).name != folder
                or not isinstance(data, dict) or data.get("state") != state or data.get("_revision") != rev):
            raise ValueError("Kuyruk kaydı geçersiz.")
        if protect and data.get("sessions"):
            protect(data)
            if data != json.loads(payload):
                updates.append((json.dumps(data, ensure_ascii=False, indent=2), folder))
    if updates:
        # A backup may be requested before old per-job sessions have migrated.
        db.execute("PRAGMA secure_delete=ON")
        with db:
            db.executemany("UPDATE jobs SET payload=? WHERE folder=?", updates)
        db.execute("VACUUM")
        _inspect(db)


_last = OrderedDict()


def save(root, name, *, force=True, protect=None):
    if not force and root in _last and time.monotonic() - _last[root][0] < 600:
        return _last[root][1]

    source = root / name
    if not source.is_file():
        return None
    if source.is_symlink():
        raise ValueError("Kuyruk yolu geçersiz.")
    old = list(_copies(root))
    with tempfile.TemporaryDirectory(dir=root, prefix=".queue-") as tmp:
        stage = Path(tmp) / name
        with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro", uri=True)) as src, \
                closing(sqlite3.connect(stage)) as dst:
            src.backup(dst)
            _inspect(dst, protect)
        final = root / f"queue-{time.time_ns()}-{_digest(stage)}.sqlite3"
        stage.replace(final)
    _last[root] = (time.monotonic(), final)
    if len(_last) > 64:
        _last.popitem(last=False)
    for f in old[2:]:
        f.unlink(missing_ok=True)
    return final


def _restore(root, name):
    source = root / name
    # Never re-submit work from an older snapshot. Certainty is lost after
    # corruption, including when an upload started between two snapshots.
    for copy in _copies(root):
        with tempfile.TemporaryDirectory(dir=root, prefix=".restore-") as tmp:
            stage = Path(tmp) / name
            shutil.copyfile(copy, stage)
            if _digest(stage) != _PATTERN.fullmatch(copy.name)[2]:
                continue
            try:
                with closing(sqlite3.connect(stage)) as db, db:
                    _inspect(db)
                    for folder, state, rev, payload in db.execute(
                            "SELECT folder,state,revision,payload FROM jobs").fetchall():
                        mirror = root / folder / "meta.json"
                        if (state in ("done", "skipped", "empty") and not mirror.parent.is_symlink()
                                and not mirror.parent.is_junction() and not mirror.is_symlink()
                                and mirror.is_file() and mirror.read_bytes() == payload.encode()):
                            continue
                        m = json.loads(payload)
                        m.update(state="needs_review", _revision=rev+1, review_phase="restored",
                                 error="Veritabanı yedekten kurtarıldı. YouTube Studio ve dosyaları kontrol edin.")
                        db.execute("UPDATE jobs SET state=?,revision=?,payload=? WHERE folder=?",
                                   (m["state"], rev+1, json.dumps(m, ensure_ascii=False, indent=2), folder))
                    _inspect(db)
            except (sqlite3.DatabaseError, ValueError):
                continue
            evidence = root / f"damaged-{time.time_ns()}.sqlite3"
            if source.exists():
                shutil.copyfile(source, evidence)
            for suffix in ("-journal", "-wal", "-shm"):
                side = root / (name + suffix)
                if side.exists():
                    side.rename(root / (evidence.name + suffix))
            (root / ".queue-restored").touch()
            stage.replace(source)
            log.warning("Görev kuyruğu doğrulanmış yedekten kurtarıldı. Bekleyen görevleri inceleyin.")
            return True
    raise RuntimeError("Kuyruk hasarlı ve geçerli yedek yok. Verilerin üzerine yazılmadı.")


def ensure(root, name):
    path = root / name
    if path.is_symlink():
        raise ValueError("Kuyruk yolu geçersiz.")
    if not path.exists() or not path.stat().st_size:
        if next(_copies(root), None) is None:
            return False
    else:
        try:
            with closing(sqlite3.connect(path)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():
                    if next(_copies(root), None) is None:
                        return False
                else:
                    _inspect(db)
                    return False
        except sqlite3.DatabaseError as exc:
            if getattr(exc, "sqlite_errorcode", 0) & 255 not in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
                raise
        except ValueError:
            pass
    return _restore(root, name)
