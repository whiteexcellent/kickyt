"""SQLite is authoritative. meta.json is a recoverable compatibility mirror."""
from contextlib import closing, contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import threading
import time

log = logging.getLogger("kickyt")
_writes = threading.RLock()
DATABASE = "kickyt.sqlite3"
ACTIVE = ("ended", "merged", "verifying", "backup", "cleanup")


@contextmanager
def worker_lock(root):
    """Kernel releases this lock even if the process is killed."""
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".worker.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                if not handle.tell():
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Kayıt klasörü kilitlenemedi. Başka bir aktarıcı çalışıyor olabilir.") from exc
        yield


@contextmanager
def _db(root):
    with closing(sqlite3.connect(root / DATABASE, timeout=15)) as con:
        con.execute("PRAGMA synchronous=FULL")
        con.execute("""CREATE TABLE IF NOT EXISTS jobs(
            folder TEXT PRIMARY KEY, state TEXT NOT NULL, revision INTEGER NOT NULL,
            payload TEXT NOT NULL, source TEXT UNIQUE)""")
        with con:
            yield con


def _mirror(d, payload):
    with tempfile.NamedTemporaryFile(dir=d, delete=False, mode="w", encoding="utf-8") as out:
        path = Path(out.name)
        try:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            for attempt in range(20):
                try:
                    path.replace(d / "meta.json")
                    break
                except PermissionError:
                    if attempt == 19:
                        raise
                    time.sleep(.1)
        finally:
            out.close()
            path.unlink(missing_ok=True)


def snapshot(root, states=(), *, reverse=False, skip_history=False):
    """Read one consistent set of jobs. Never hold a cursor while performing I/O."""
    if not root.is_dir():
        return []
    database = root / DATABASE
    if database.is_file():
        query = "SELECT folder, payload FROM jobs"
        if states:
            query += " WHERE state IN (" + ",".join("?" for _ in states) + ")"
        elif skip_history:
            query += " WHERE state != 'skipped'"
        query += " ORDER BY folder " + ("DESC" if reverse else "ASC")
        with closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro", uri=True, timeout=5)) as db:
            rows = db.execute(query, tuple(states)).fetchall()
    else:
        # Before the first worker migrates a legacy installation, allow read-only preview.
        rows = []
        for file in sorted(root.glob("*/meta.json"), reverse=reverse):
            if file.is_symlink() or file.parent.is_symlink():
                continue
            try:
                rows.append((file.parent.name, file.read_text(encoding="utf-8")))
            except OSError:
                continue
    result = []
    for name, payload in rows:
        d = root / name
        if not name or name in (".", "..") or d.parent != root or d.is_symlink():
            continue
        try:
            meta = json.loads(payload)
            state = meta["state"]
        except (TypeError, ValueError, KeyError):
            log.warning("Görev okunamadı: %s", name)
            continue
        if (not states or state in states) and not (skip_history and state == "skipped"):
            result.append((d, meta))
    return result


def read_meta(d):
    with _db(d.parent) as con:
        row = con.execute("SELECT payload FROM jobs WHERE folder=?", (d.name,)).fetchone()
    if row:
        return json.loads(row[0])
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))


def write_meta(d, meta):
    # Compare-and-swap protects a completed receipt from stale UI/worker writes.
    with _writes:
        with _db(d.parent) as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT revision,payload FROM jobs WHERE folder=?", (d.name,)).fetchone()
            if row and row[0] != meta.get("_revision"):
                raise RuntimeError("Görev güncellendi. Güncel durumu tekrar okuyun.")
            rev = (row[0] if row else 0) + 1
            import task_tools
            task_tools.record(con, d, meta, rev, json.loads(row[1]) if row else {})
            payload = json.dumps(dict(meta, _revision=rev), ensure_ascii=False, indent=2)
            source = None
            if meta.get("channel_id") is not None and meta.get("id") is not None:
                source = json.dumps([str(meta["channel_id"]), str(meta["id"])])
            con.execute("""INSERT INTO jobs VALUES(?,?,?,?,?)
                ON CONFLICT(folder) DO UPDATE SET state=excluded.state,
                revision=excluded.revision,payload=excluded.payload,source=excluded.source""",
                        (d.name, meta["state"], rev, payload, source))
        meta["_revision"] = rev
        _mirror(d, payload)


def recover(root):
    """Import legacy jobs, restore missing mirrors and retain completed tombstones."""
    with _writes:
        with _db(root) as con:
            rows = dict(con.execute("SELECT folder,payload FROM jobs"))
        for name, payload in rows.items():
            d = root / name
            if name in ("", ".", "..") or d.parent != root or d.is_symlink():
                raise RuntimeError("Güvensiz görev klasörü.")
            d.mkdir(exist_ok=True)
            path = d / "meta.json"
            if not path.is_file() or path.read_bytes() != payload.encode():
                _mirror(d, payload)
        for file in root.glob("*/meta.json"):
            if file.parent.name not in rows and not file.parent.is_symlink():
                try:
                    meta = json.loads(file.read_text(encoding="utf-8"))
                    if not isinstance(meta, dict) or not isinstance(meta.get("state"), str):
                        raise ValueError("Geçersiz görev")
                except (ValueError, UnicodeError):
                    file.rename(file.with_name(f"meta.invalid-{time.time_ns()}"))
                    meta = dict(state="needs_review", title=file.parent.name, uploaded={},
                                error="Eski görev kaydı bozuk. Yerel dosyaları kontrol edin.")
                write_meta(file.parent, meta)


def _review(d, meta, reason):
    meta.update(state="needs_review", error=reason, review_phase=meta["state"])
    write_meta(d, meta)
    log.error("%s: %s", d.name, reason)


def _hash(path):
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise RuntimeError(f"Geçersiz medya dosyası: {path.name}")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _backup_files(meta, target):
    label = re.sub(r"[^0-9.-]", "_", str(meta["date"]))
    for i, (name, digest) in enumerate(meta["manifest"].items(), 1):
        yield name, digest, target / f"Bolum_{int(meta['episode'])}_{label}_{i}.mp4"


def _publish_backup(tmp, copy):
    # POSIX rename overwrites, Windows rename fails if the destination exists.
    # link is atomic and fails closed on filesystems without hard link support.
    if os.name == "nt":
        tmp.rename(copy)
    else:
        os.link(tmp, copy)


def _backup(d, meta, target):
    if not target.is_dir() or target.resolve() == d.resolve():
        raise RuntimeError("Yedek klasörü erişilebilir ve kayıt klasöründen farklı olmalı.")
    for name, digest, copy in _backup_files(meta, target):
        if not copy.exists():
            tmp = target / f".{copy.name}.{digest}.part"
            if tmp.is_symlink():
                raise RuntimeError("Geçersiz yedek yolu.")
            tmp.unlink(missing_ok=True)
            with (d / name).open("rb") as src, tmp.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            if _hash(tmp) != digest:
                raise RuntimeError("Yedek doğrulanamadı.")
            try:
                _publish_backup(tmp, copy)
            except FileExistsError:
                # A concurrent writer won. Accept only identical content.
                pass
            finally:
                tmp.unlink(missing_ok=True)
        if _hash(copy) != digest:
            raise RuntimeError(f"Farklı bir yedek zaten var: {copy.name}")


def _valid_files(files, pattern):
    return isinstance(files, dict) and all(
        re.fullmatch(pattern, name) and isinstance(digest, str)
        and re.fullmatch(r"[0-9a-f]{64}", digest) for name, digest in files.items()
    )


def _valid_ledger(meta):
    manifest, uploaded = meta.get("manifest"), meta.get("uploaded")
    confirmed = meta.get("verified", {})
    if not (manifest and _valid_files(manifest, r"video_\d+\.mp4")
            and _valid_files(meta.get("raw_inputs"), r"ham_\d+\.ts")
            and isinstance(uploaded, dict) and isinstance(confirmed, dict)):
        return False
    if (not set(uploaded) <= set(manifest)
            or any(not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", v)
                   for v in uploaded.values())
            or len(set(uploaded.values())) != len(uploaded)
            or any(not vid or uploaded.get(name) != vid for name, vid in confirmed.items())):
        return False
    if meta["state"] in ("verifying", "backup", "cleanup"):
        return set(uploaded) == set(manifest) and not meta.get("in_flight") and not meta.get("sessions")
    return True


def _verify(d, meta, client):
    receipts = meta["uploaded"]
    confirmed = meta.setdefault("verified", {})
    for name, vid in receipts.items():
        if confirmed.get(name) == vid:
            continue
        result = client().videos().list(part="status,processingDetails", id=vid).execute()
        item = next((x for x in result.get("items", []) if x.get("id") == vid), {})
        status = item.get("status", {}).get("uploadStatus")
        processing = item.get("processingDetails", {}).get("processingStatus")
        if status in ("deleted", "failed", "rejected") or processing in ("failed", "terminated"):
            return _review(d, meta, f"YouTube işleme hatası: {vid} ({status}, {processing})")
        if status != "processed" or processing != "succeeded":
            start = meta.setdefault("verification_started", time.time())
            if time.time() - start > 48 * 3600:
                return _review(d, meta, f"YouTube işleme sonucu doğrulanamadı: {vid}")
            meta["verify_after"] = time.time() + 120
            write_meta(d, meta)
            return False
        confirmed[name] = vid
        write_meta(d, meta)
    return True


def _cleanup(d, meta):
    if (not _valid_ledger(meta) or meta["uploaded"] != meta.get("verified")
            or not isinstance(meta.get("retain_local"), bool)
            or not isinstance(meta.get("backup_target"), str)):
        return _review(d, meta, "Temizlik için doğrulanmış kayıt eksik.")
    expected = {} if meta["retain_local"] else dict(meta["manifest"])
    expected.update(meta["raw_inputs"])
    if expected != meta.get("cleanup_plan"):
        return _review(d, meta, "Temizlik listesi kaynak kayıtlarıyla uyuşmuyor.")
    for name, digest in expected.items():
        path = d / name
        if path.is_symlink() or (path.exists() and _hash(path) != digest):
            return _review(d, meta, f"Temizlikten önce dosya değişti: {name}")
    if meta["backup_target"]:
        target = Path(meta["backup_target"])
        try:
            if (not target.is_absolute() or not target.is_dir() or target.resolve() == d.resolve()
                    or any(_hash(copy) != digest for _, digest, copy in _backup_files(meta, target))):
                return _review(d, meta, "Yedek artık doğrulanamıyor. Yerel dosyalar korundu.")
        except (OSError, RuntimeError):
            return _review(d, meta, "Yedek okunamıyor. Yerel dosyalar korundu.")
    if "retained_names" in meta:
        import task_tools
        try:
            task_tools.publish_retained(d, meta)
        except (ValueError, RuntimeError, OSError):
            return _review(d, meta, "MP4 adı veya içeriği doğrulanamadı. Dosyalar korundu.")
    for name in expected:
        (d / name).unlink(missing_ok=True)
    for name in (".merge.json", ".hls.jsonl"):
        (d / name).unlink(missing_ok=True)
    stage = d / ".remux"
    if stage.is_dir() and not stage.is_symlink() and not any(stage.iterdir()):
        stage.rmdir()
    meta["state"] = "done"
    meta.pop("error", None)
    write_meta(d, meta)


def process(d, cfg, client=None):
    import kickyt
    import automation
    client = client or kickyt.youtube_client
    meta = read_meta(d)
    if meta["state"] not in ACTIVE or meta.get("verify_after", 0) > time.time():
        return
    if d.is_symlink():
        raise RuntimeError("Geçersiz kayıt klasörü.")
    cfg = dict(cfg, channel=meta.get("selected_channel", cfg["channel"]),
               privacy=meta.get("selected_privacy", cfg["privacy"]), _durable_upload=True)
    if meta["state"] == "ended":
        if not kickyt.merge(d, cfg["part_hours"]):
            return _review(d, meta, "Birleştirme için ham kayıt bulunamadı.")
        meta["state"] = "merged"
        write_meta(d, meta)
    uploaded = meta.setdefault("uploaded", {})
    if meta["state"] == "cleanup":
        return _cleanup(d, meta)
    videos = sorted(d.glob("video_*.mp4"))
    if not videos or not all(re.fullmatch(r"video_\d+\.mp4", v.name) for v in videos):
        return _review(d, meta, "Beklenen MP4 dosyaları bulunamadı.")
    fresh = "manifest" not in meta
    if fresh:
        # Legacy video IDs are evidence of transfer but lack a bound local hash.
        # Verify them remotely without ever deleting the corresponding local files.
        if uploaded:
            meta["legacy_receipts"] = True
            meta.pop("verified", None)
        meta["manifest"] = {v.name: _hash(v) for v in videos}
        receipt = d / ".merge.json"
        if receipt.exists() and json.loads(receipt.read_text(encoding="utf-8")) != meta["manifest"]:
            return _review(d, meta, "Birleştirme sonrası MP4 değişti.")
        meta["raw_inputs"] = {
            p.name: _hash(p) for p in d.glob("ham_*.ts")
            if re.fullmatch(r"ham_\d+\.ts", p.name) and p.stat().st_size
        }
        if "episode" not in meta:
            meta["episode"] = kickyt.next_episode(cfg)
        write_meta(d, meta)
    manifest = meta["manifest"]
    if not _valid_ledger(meta) or set(manifest) != {p.name for p in videos}:
        return _review(d, meta, "Beklenen MP4 listesi değişti.")
    values = dict(title=meta["title"], date=meta["date"], channel=cfg["channel"], bolum=meta["episode"])
    sessions = meta.setdefault("sessions", {})
    for i, video in enumerate(videos, 1):
        name = video.name
        if name not in uploaded:
            session = sessions.get(name)
            if meta.get("in_flight") and (meta["in_flight"] != name or not session):
                return _review(d, meta, "Yükleme sonucu belirsiz. Önce YouTube Studio'yu kontrol edin.")
            if (not fresh and _hash(video) != manifest[name]) or (session and (
                    not session.get("uri") or session.get("size") != video.stat().st_size)):
                return _review(d, meta, "Dosya veya yükleme oturumu değişti.")
            suffix = f" (Kısım {i}/{len(videos)})" if len(videos) > 1 else ""
            title = kickyt.clean_title(cfg["title"].format(**values), suffix)
            description = cfg["description"].format(**values)
            yt = client()
            meta["in_flight"] = name
            write_meta(d, meta)

            def update(saved, percent):
                if saved:
                    sessions[name] = saved
                meta["progress"] = dict(name=name, percent=percent)
                write_meta(d, meta)

            try:
                vid = kickyt.upload_file(yt, video, title, cfg, description,
                                         session=session, on_update=update)
            except Exception as exc:
                if name not in sessions or getattr(getattr(exc, "resp", None), "status", None) in (404, 410):
                    return _review(d, meta, "Yükleme sonucu belirsiz. Önce YouTube Studio'yu kontrol edin.")
                raise
            if not vid or vid in uploaded.values():
                return _review(d, meta, "YouTube video kimliği doğrulanamadı.")
            uploaded[name] = vid
            sessions.pop(name, None)
            for key in ("in_flight", "progress", "error"):
                meta.pop(key, None)
            write_meta(d, meta)
            log.info("Yüklendi: https://youtu.be/%s", vid)
        automation.queue_thumbnail(d, uploaded[name], cfg)
    if "backup_target" not in meta:
        if cfg["backup_dir"]:
            meta["state"] = "backup"
            write_meta(d, meta)
            target = Path(cfg["backup_dir"]).resolve()
            _backup(d, meta, target)
            meta["backup_target"] = str(target)
        else:
            meta["backup_target"] = ""
    meta["state"] = "verifying"
    write_meta(d, meta)
    if not _verify(d, meta, client):
        return
    if meta.get("legacy_receipts"):
        meta.update(state="done", retained_reason="Eski yüklemenin dosya özeti yok. Yerel dosyalar korundu.")
        meta.pop("error", None)
        write_meta(d, meta)
        return
    meta["retain_local"] = bool(cfg["keep_files"])
    plan = {} if meta["retain_local"] else manifest.copy()
    plan.update(meta.get("raw_inputs", {}))
    if meta["retain_local"] and meta.get("settings", {}).get("original_names"):
        import task_tools
        meta["retained_names"] = task_tools.retained_plan(d, meta)
    meta.update(state="cleanup", cleanup_plan=plan)
    write_meta(d, meta)
    return _cleanup(d, meta)
