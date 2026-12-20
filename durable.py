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
import subprocess
import tempfile
import threading
import time

import queue_backup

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
        con.execute("PRAGMA secure_delete=ON")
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
            if file.is_symlink() or file.parent.is_symlink() or file.parent.is_junction():
                continue
            try:
                rows.append((file.parent.name, file.read_text(encoding="utf-8")))
            except OSError:
                continue
    result = []
    for name, payload in rows:
        d = root / name
        if not name or name in (".", "..") or d.parent != root or d.is_symlink() or d.is_junction():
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


def backup_queue(root):
    with _writes:
        return queue_backup.save(root, DATABASE, protect=_protect_sessions)


def _protect_sessions(meta):
    if meta.get("sessions"):
        import local_vault
        for key, session in meta["sessions"].items():
            if isinstance(session, str):
                meta["sessions"][key] = local_vault.protect(session)
            elif isinstance(session, dict) and session.get("uri"):
                session["uri"] = local_vault.protect(session["uri"])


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
            _protect_sessions(meta)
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
        prior = json.loads(row[1]) if row else {}
        checkpoint = (prior.get("in_flight") != meta.get("in_flight")
                      or prior.get("uploaded", {}) != meta.get("uploaded", {})
                      or prior.get("state") != meta["state"] and meta["state"] in ("done", "cleanup"))
        try:
            queue_backup.save(d.parent, DATABASE, force=checkpoint, protect=_protect_sessions)
        except (OSError, ValueError, sqlite3.DatabaseError):
            log.warning("Kuyruk yedeği güncellenemedi. Disk alanını ve kuyruk bütünlüğünü kontrol edin.")


def recover(root):
    """Import legacy jobs, restore missing mirrors and retain completed tombstones."""
    with _writes:
        restore_flag = root / ".queue-restored"
        restoring = queue_backup.ensure(root, DATABASE) or restore_flag.exists()
        with _db(root) as con:
            rows = dict(con.execute("SELECT folder,payload FROM jobs"))
        for name, payload in rows.items():
            d = root / name
            if name in ("", ".", "..") or d.parent != root or d.is_symlink() or d.is_junction():
                raise RuntimeError("Güvensiz görev klasörü.")
            d.mkdir(exist_ok=True)
            path = d / "meta.json"
            if restoring and path.is_file() and not path.is_symlink() and path.read_bytes() != payload.encode():
                path.rename(d / f"meta.before-restore-{time.time_ns()}.json")
            m = json.loads(payload)
            if m.get("sessions"):
                _protect_sessions(m)
                if m != json.loads(payload):
                    write_meta(d, m)
                    continue
            if not path.is_file() or path.read_bytes() != payload.encode():
                _mirror(d, payload)
        for file in root.glob("*/meta.json"):
            if (file.parent.name not in rows and not file.parent.is_symlink()
                    and not file.parent.is_junction() and not file.is_symlink()):
                try:
                    meta = json.loads(file.read_text(encoding="utf-8"))
                    if not isinstance(meta, dict) or not isinstance(meta.get("state"), str):
                        raise ValueError("Geçersiz görev")
                except (ValueError, UnicodeError):
                    file.rename(file.with_name(f"meta.invalid-{time.time_ns()}"))
                    meta = dict(state="needs_review", title=file.parent.name, uploaded={},
                                error="Eski görev kaydı bozuk. Yerel dosyaları kontrol edin.")
                if restoring:
                    if file.exists():
                        shutil.copyfile(file, file.with_name(f"meta.before-restore-{time.time_ns()}.json"))
                    meta.update(state="needs_review", review_phase="restored",
                                error="Yedekte olmayan kayıt bulundu. Studio ve dosyaları kontrol edin.")
                write_meta(file.parent, meta)
        if restoring:
            restore_flag.unlink(missing_ok=True)
        if rows:
            backup_queue(root)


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


def _remote_duration(value):
    # YouTube contentDetails.duration uses ISO 8601, usually whole seconds.
    match = re.fullmatch(r"P(?:(\d+)D)?T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", str(value))
    if not match:
        return None
    seconds = sum(float(part or 0) * factor for part, factor in zip(match.groups(), (86400, 3600, 60, 1)))
    return seconds if 0 < seconds < float("inf") else None


def _media_proof(path):
    import media
    if path.is_symlink() or not path.is_file():
        raise ValueError("MP4 dosyası eksik.")
    return {"bytes": path.stat().st_size, "seconds": media.quality(path)["duration"]}


def _wait_for_video(d, meta, vid, reason):
    if meta.get("verification_video") != vid:
        meta["verification_video"] = vid
        meta["verification_started"] = time.time()
    if time.time() - meta.setdefault("verification_started", time.time()) > 48 * 3600:
        return _review(d, meta, f"YouTube doğrulaması zaman aşımına uğradı ({vid}). {reason}")
    meta["verify_after"] = time.time() + 120
    meta["error"] = reason
    write_meta(d, meta)
    return False


def _verify(d, meta, client, only=None):
    receipts = meta["uploaded"]
    confirmed = meta.setdefault("verified", {})
    for name, vid in receipts.items():
        if only is not None and name != only:
            continue
        if not meta.get("youtube_account") or meta.get("selected_privacy") not in ("private", "unlisted", "public"):
            return _review(d, meta, "Beklenen YouTube kanalı veya gizlilik bilgisi eksik.")
        result = client().videos().list(
            part="snippet,status,processingDetails,fileDetails,contentDetails", id=vid,
            fields="items(id,snippet/channelId,status,processingDetails(processingStatus,processingFailureReason),"
                   "fileDetails/fileSize,contentDetails/duration)").execute()
        item = next((x for x in result.get("items", []) if x.get("id") == vid), {})
        info = item.get("status", {})
        details = item.get("processingDetails", {})
        status, processing = info.get("uploadStatus"), details.get("processingStatus")
        if status in ("deleted", "failed", "rejected") or processing in ("failed", "terminated"):
            reasons = [info.get("rejectionReason"), info.get("failureReason"), details.get("processingFailureReason")]
            codes = ", ".join(c for c in reasons if isinstance(c, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", c))
            return _review(d, meta, f"YouTube işleme hatası: {vid} ({status}, {processing}). "
                           f"Neden: {codes or 'belirtilmedi'}. YouTube Studio üzerinden kontrol edin.")
        if item and (item.get("snippet", {}).get("channelId") != meta["youtube_account"]
                     or info.get("privacyStatus") != meta["selected_privacy"]):
            return _review(d, meta, f"YouTube kanalı veya gizlilik ayarı farklı: {vid}. Dosyalar korunuyor.")
        if status != "processed" or processing != "succeeded":
            return _wait_for_video(d, meta, vid, f"YouTube işleme sonucu bekleniyor ({vid}).")
        if name not in meta.get("legacy_names", []):
            size = item.get("fileDetails", {}).get("fileSize")
            seconds = _remote_duration(item.get("contentDetails", {}).get("duration"))
            if size is None or seconds is None:
                return _wait_for_video(d, meta, vid, f"YouTube süre ve orijinal dosya boyutu bekleniyor ({vid}).")
            proofs = meta.setdefault("media_proofs", {})
            if name not in proofs:
                try:
                    path = d / name
                    if path.is_symlink() or _hash(path) != meta["manifest"][name]:
                        return _review(d, meta, f"Yerel video değişti: {name}")
                    proofs[name] = _media_proof(path)
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    return _review(d, meta, f"Yerel video doğrulanamadı: {name}")
            proof = proofs[name]
            if str(size) != str(proof["bytes"]):
                return _review(d, meta, f"YouTube dosya boyutu farklı ({vid}). Yerel {proof['bytes']} bayt, YouTube {size} bayt.")
            if abs(seconds - proof["seconds"]) > 1:
                return _review(d, meta, f"YouTube video süresi farklı ({vid}). Yerel {proof['seconds']:.2f} sn, YouTube {seconds:.2f} sn.")
        if meta.get("verification_video") == vid:
            for key in ("verification_video", "verification_started", "verify_after", "error"):
                meta.pop(key, None)
        if confirmed.get(name) != vid:
            confirmed[name] = vid
            write_meta(d, meta)
    return True


def _stamp(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _cleanup(d, meta, client):
    if (meta.get("legacy_receipts") or meta.get("legacy_names") or meta.get("reconciled")
            or not _valid_ledger(meta) or meta["uploaded"] != meta.get("verified")
            or not isinstance(meta.get("retain_local"), bool)
            or not isinstance(meta.get("backup_target"), str)):
        return _review(d, meta, "Temizlik için doğrulanmış kayıt eksik.")
    expected = {} if meta["retain_local"] else dict(meta["manifest"])
    expected.update(meta["raw_inputs"])
    if expected != meta.get("cleanup_plan"):
        return _review(d, meta, "Temizlik listesi kaynak kayıtlarıyla uyuşmuyor.")
    checks = {}
    for name, digest in expected.items():
        path = d / name
        checks[path] = _stamp(path)
        if path.is_symlink() or (checks[path] is not None and _hash(path) != digest):
            return _review(d, meta, f"Temizlikten önce dosya değişti: {name}")
    if meta["backup_target"]:
        target = Path(meta["backup_target"])
        try:
            checks.update((copy, _stamp(copy)) for _, _, copy in _backup_files(meta, target))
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
    # Local hashes and backup validation can take hours. Never trust a cached
    # video status after that interval, including after a process restart.
    if not _verify(d, meta, client):
        return
    if (d.is_symlink() or d.is_junction() or
            any(_stamp(path) != stamp for path, stamp in checks.items())):
        return _review(d, meta, "Doğrulama sırasında dosya veya yedek değişti. Temizlik durduruldu.")
    for name in expected:
        if checks[d / name] is not None:
            (d / name).unlink()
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
    if d.is_symlink() or d.is_junction():
        raise RuntimeError("Geçersiz kayıt klasörü.")
    cfg = dict(cfg, channel=meta.get("selected_channel", cfg["channel"]),
               privacy=meta.get("selected_privacy", cfg["privacy"]), _durable_upload=True)
    if meta["state"] == "ended":
        import media
        try:
            merged = kickyt.merge(d, cfg["part_hours"])
        except media.LiveGapError as exc:
            return _review(d, meta, str(exc))
        if not merged:
            return _review(d, meta, "Birleştirme için ham kayıt bulunamadı.")
        meta["state"] = "merged"
        write_meta(d, meta)
    uploaded = meta.setdefault("uploaded", {})
    if meta["state"] == "cleanup":
        return _cleanup(d, meta, client)
    videos = list(d.glob("video_*.mp4"))
    if not videos or not all(re.fullmatch(r"video_\d+\.mp4", v.name) for v in videos):
        return _review(d, meta, "Beklenen MP4 dosyaları bulunamadı.")
    videos.sort(key=lambda p: int(p.stem.split("_")[1]))
    fresh = "manifest" not in meta
    if fresh:
        # Legacy video IDs are evidence of transfer but lack a bound local hash.
        # Verify them remotely without ever deleting the corresponding local files.
        if uploaded:
            meta["legacy_receipts"] = True
            meta["legacy_names"] = list(uploaded)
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
            if session is not None and not isinstance(session, dict):
                return _review(d, meta, "Eski yükleme oturumu doğrulanamadı.")
            if (not fresh and _hash(video) != manifest[name]) or (session and (
                    not session.get("uri") or session.get("size") != video.stat().st_size)):
                return _review(d, meta, "Dosya veya yükleme oturumu değişti.")
            suffix = f" (Kısım {i}/{len(videos)})" if len(videos) > 1 else ""
            title = kickyt.clean_title(cfg["title"].format(**values), suffix)
            description = cfg["description"].format(**values)
            if not meta.get("youtube_account") or not meta.get("selected_privacy"):
                return _review(d, meta, "Görev için beklenen YouTube kanalı veya gizlilik bilgisi eksik.")
            cfg["_expected_owner"] = meta["youtube_account"]
            if session:
                import local_vault
                session = dict(session, uri=local_vault.reveal(session["uri"]))
            try:
                meta.setdefault("media_proofs", {})[name] = _media_proof(video)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                return _review(d, meta, f"Yükleme öncesi video doğrulanamadı: {name}")
            yt = client()
            meta["in_flight"] = name
            meta["in_flight_title"] = title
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
                if getattr(exc, "safe_rejection", False):
                    if name not in sessions:
                        meta.pop("in_flight", None)
                        meta.pop("in_flight_title", None)
                        write_meta(d, meta)
                    raise
                if name in sessions and getattr(getattr(exc, "resp", None), "status", None) in (404, 410):
                    meta["expired_upload"] = name
                if name not in sessions or meta.get("expired_upload") == name:
                    return _review(d, meta, "Yükleme sonucu belirsiz. Önce YouTube Studio'yu kontrol edin.")
                raise
            if not vid or vid in uploaded.values():
                return _review(d, meta, "YouTube video kimliği doğrulanamadı.")
            uploaded[name] = vid
            sessions.pop(name, None)
            for key in ("in_flight", "in_flight_title", "progress", "error"):
                meta.pop(key, None)
            write_meta(d, meta)
            log.info("Yüklendi: https://youtu.be/%s", vid)
        if i < len(videos) and len(uploaded) < len(videos) and not _verify(d, meta, client, only=name):
            return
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
    if not _playlist(d, meta, client):
        return
    if meta.get("legacy_receipts") or meta.get("reconciled"):
        meta.update(state="done", retained_reason="Eski veya elle eşleştirilen yükleme. Yerel dosyalar korundu.")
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
    return _cleanup(d, meta, client)


def _playlist(d, meta, client):
    playlist = meta.get("settings", {}).get("playlist_id")
    if not playlist:
        return True
    if not isinstance(playlist, str) or not re.fullmatch(r"[A-Za-z0-9_-]{10,100}", playlist):
        return _review(d, meta, "Geçersiz YouTube oynatma listesi kimliği.")
    yt = client()
    owned = yt.playlists().list(part="snippet", id=playlist, fields="items(id,snippet/channelId)").execute()
    if not any(p.get("id") == playlist and p.get("snippet", {}).get("channelId") == meta["youtube_account"]
               for p in owned.get("items", [])):
        return _review(d, meta, "Oynatma listesi bağlı kanala ait değil veya erişilemiyor.")
    for vid in meta["uploaded"].values():
        if meta.get("playlist_added", {}).get(vid) == playlist:
            continue
        found = yt.playlistItems().list(part="id", playlistId=playlist, videoId=vid, maxResults=1).execute()
        items = found.get("items")
        if not isinstance(items, list) or any(not isinstance(item, dict) or not item.get("id") for item in items):
            return _review(d, meta, "Liste üyeliği doğrulanamadı. Studio'da listeyi kontrol edin.")
        if not items:
            if meta.get("playlist_pending") == vid:
                return _review(d, meta, "Listeye ekleme sonucu belirsiz. Studio'da listeyi kontrol edin.")
            # An ambiguous write is never blindly replayed, even after a crash.
            meta["playlist_pending"] = vid
            write_meta(d, meta)
            result = yt.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": playlist, "resourceId": {"kind": "youtube#video", "videoId": vid}
            }}).execute()
            if not result.get("id"):
                return _review(d, meta, "Listeye ekleme doğrulanamadı.")
        meta.setdefault("playlist_added", {})[vid] = playlist
        meta.pop("playlist_pending", None)
        write_meta(d, meta)
    return True


def reconcile(root, key, video_id, revision, client=None):
    """Only accept a matching user-selected receipt. Keep all media after manual pairing."""
    import kickyt
    if (not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id)
            or type(revision) is not int or not isinstance(key, str)):
        raise ValueError("Geçerli YouTube video kimliği ve görev gerekli.")
    with worker_lock(root):
        jobs = snapshot(root)
        d, m = next(((d, m) for d, m in jobs if d.name == key), (None, {}))
        name = m.get("in_flight")
        if (not d or m.get("_revision") != revision or m.get("state") != "needs_review"
                or m.get("review_phase") not in ("merged", "restored") or not name
                or not _valid_ledger(m) or name not in m["manifest"] or name in m["uploaded"]
                or not m.get("in_flight_title") or _hash(d / name) != m["manifest"][name]):
            raise ValueError("Görev veya dosya eşleştirmeye uygun değil.")
        if any(video_id in item.get("uploaded", {}).values() for _, item in jobs):
            raise ValueError("Video zaten bir görevde kayıtlı.")
        if not m.get("youtube_account") or kickyt.account_id() != m["youtube_account"]:
            raise ValueError("İlk YouTube hesabıyla oturum açın.")
        yt = (client or kickyt.youtube_client)()
        result = yt.videos().list(part="snippet,status,processingDetails,fileDetails", id=video_id,
                                  fields="items(id,snippet(channelId,title),status,processingDetails/processingStatus,fileDetails/fileSize)").execute()
        item = next((v for v in result.get("items", []) if v.get("id") == video_id), {})
        snippet = item.get("snippet", {})
        status = item.get("status", {})
        if (snippet.get("channelId") != m["youtube_account"] or snippet.get("title") != m["in_flight_title"]
                or str(item.get("fileDetails", {}).get("fileSize")) != str((d / name).stat().st_size)
                or not m.get("selected_privacy") or status.get("privacyStatus") != m["selected_privacy"]
                or status.get("uploadStatus") != "processed"
                or item.get("processingDetails", {}).get("processingStatus") != "succeeded"):
            raise ValueError("Video, kanal, başlık, dosya boyutu, gizlilik veya işleme sonucu uyuşmuyor.")
        m["uploaded"][name] = video_id
        m.get("sessions", {}).pop(name, None)
        m.update(state="merged", reconciled=True)
        for k in ("expired_upload", "in_flight", "in_flight_title", "progress", "error", "review_phase", "upload_retry_at"):
            m.pop(k, None)
        write_meta(d, m)
        return {"ok": True}
