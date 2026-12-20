"""Channel profiles, bounded archive discovery, disk budgets and deferred covers."""
import io
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

log = logging.getLogger("kickyt")
PROFILE_KEYS = frozenset({
    "playlist_id", "capture_chat", "video_encoder", "original_names", "download_mbps", "upload_mbps", "adaptive_network",
    "title", "description", "privacy", "thumbnail", "quality", "mode", "keep_files",
    "backup_dir", "schedule", "manual_vods", "archive_pages", "min_free_gb",
    "max_storage_gb", "grace_minutes", "part_hours", "tags", "category_id",
})
_SAFE_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")


def _channel(name):
    if not isinstance(name, str) or not _SAFE_ID.fullmatch(name):
        raise ValueError("Kick kanal adı geçersiz.")
    return name.lower()


def _manual_ids(cfg):
    entries = cfg.get("manual_vods", [])
    if not isinstance(entries, list) or len(entries) > 50:
        raise ValueError("En çok 50 VOD kimliği veya bağlantısı girin.")
    ids = {}
    for entry in entries:
        value = str(entry).strip()
        if value.startswith("https://"):
            url = urlsplit(value)
            match = re.fullmatch(r"/([\w-]+)/videos/([\w-]+)/?", url.path)
            if (url.netloc not in ("kick.com", "www.kick.com") or not match or
                    _channel(match[1]) != _channel(cfg["channel"])):
                raise ValueError("VOD bağlantısı seçili Kick kanalına ait olmalı.")
            value = match[2]
        if type(entry) not in (str, int) or not _SAFE_ID.fullmatch(value):
            raise ValueError("VOD kimliği geçersiz.")
        ids[value] = None
    return ids


def _gb(cfg, name, default):
    n = cfg.get(name, default)
    if type(n) not in (int, float) or not 0 <= n <= 1e9:
        raise ValueError(f"{name} negatif olmayan bir sayı olmalı.")
    return math.ceil(n * 1e9)


def _validate(cfg):
    playlist = cfg.get("playlist_id", "")
    if not isinstance(playlist, str) or (playlist and not re.fullmatch(r"[A-Za-z0-9_-]{10,100}", playlist)):
        raise ValueError("YouTube oynatma listesi kimliği geçersiz.")
    if type(cfg.get("max_downloads", 1)) is not int or not 1 <= cfg.get("max_downloads", 1) <= 4:
        raise ValueError("Eş zamanlı indirme sayısı 1 ile 4 arasında olmalı.")
    import transfer
    transfer.validate(cfg)
    for key in ("capture_chat", "original_names", "adaptive_network"):
        if key in cfg and type(cfg[key]) is not bool:
            raise ValueError("Geçersiz seçenek: " + key)
    if cfg.get("video_encoder","auto") not in ("auto","cpu","nvenc","qsv","amf"):
        raise ValueError("Geçersiz video kodlayıcısı.")
    _gb(cfg, "min_free_gb", 1)
    _gb(cfg, "max_storage_gb", 0)
    pages = cfg.get("archive_pages", 20)
    if type(pages) is not int or not 1 <= pages <= 100:
        raise ValueError("archive_pages 1 ile 100 arasında olmalı.")
    _manual_ids(cfg)
    if cfg.get("privacy", "private") not in ("private", "unlisted", "public"):
        raise ValueError("Görünürlük geçersiz.")
    if cfg.get("mode", "vod") not in ("vod", "record"):
        raise ValueError("Kayıt türü geçersiz.")
    for key in ("quality", "thumbnail", "backup_dir", "category_id", "title", "description", "schedule"):
        if key in cfg and not isinstance(cfg[key], str):
            raise ValueError(f"{key} metin olmalı.")
    cover = cfg.get("thumbnail", "")
    if cover and not re.fullmatch(r"[\w -][\w .-]*\.(?:jpe?g|png)", cover, re.I):
        raise ValueError("Kapak için yalnızca JPEG veya PNG dosya adı verin.")
    if "schedule" in cfg:
        import extras
        extras.validate_schedule(cfg["schedule"])
    if not cfg.get("title", "Yayın").strip() or not cfg.get("quality", "best").strip():
        raise ValueError("Başlık veya kalite boş olamaz.")
    for key in ("title", "description"):
        try:
            cfg.get(key, "").format(title="", date="", channel="", bolum=1)
        except (LookupError, AttributeError, ValueError, TypeError) as exc:
            raise ValueError("Kanal şablonu geçersiz.") from exc
    if not isinstance(cfg.get("keep_files", False), bool):
        raise ValueError("keep_files doğru veya yanlış olmalı.")
    if not isinstance(cfg.get("tags", []), list) or not all(isinstance(tag, str) for tag in cfg.get("tags", [])):
        raise ValueError("tags etiket listesi olmalı.")
    for key, low, high in (("part_hours", 1 / 3600, 12), ("grace_minutes", 0, 525600)):
        n = cfg.get(key, 1)
        if type(n) not in (int, float) or not low <= n <= high:
            raise ValueError(f"{key} geçersiz.")


def _profiles(cfg):
    raw = cfg.get("channel_settings", {})
    if not isinstance(raw, dict):
        raise ValueError("channel_settings kanal adı ile ayarları eşleştirmeli.")
    profiles = {}
    for name, values in raw.items():
        key = _channel(name)
        if key in profiles or not isinstance(values, dict) or values.keys() - PROFILE_KEYS:
            raise ValueError(f"Tekrarlanan kanal veya bilinmeyen ayar: {name}")
        profiles[key] = values
    return profiles


def channel_config(cfg, channel=None):
    """Always derive from the unmodified global configuration."""
    name = _channel(cfg["channel"] if channel is None else channel)
    profile = _profiles(cfg).get(name, {})
    result = {**cfg, "channel": name}
    if name != str(cfg.get("channel", "")).lower():
        result["manual_vods"] = []
    result.update(profile)
    _validate(result)
    return result


def validate_settings(cfg):
    _validate(cfg)
    for name in _profiles(cfg):
        channel_config(cfg, name)
    return cfg


def watch_marker(root, cfg):
    return Path(root) / ("izleme_basladi_" + _channel(cfg["channel"]))


def _next_query(payload):
    """Extract only pagination values. Never follow a provider-supplied host."""
    if not isinstance(payload, dict):
        return None
    blocks = [payload]
    if isinstance(payload.get("data"), dict):
        blocks.append(payload["data"])
    for block in list(blocks):
        blocks.extend(block[k] for k in ("meta", "pagination", "links") if isinstance(block.get(k), dict))
    for block in blocks:
        cursor = block.get("next_cursor") or block.get("nextCursor")
        if cursor:
            return {"cursor": str(cursor)}
        link = block.get("next_page_url") or block.get("next") or block.get("next_page")
        if link:
            if str(link).isdigit():
                return {"page": int(link)}
            params = parse_qs(urlsplit(str(link)).query)
            for key in ("cursor", "page", "offset"):
                if params.get(key):
                    return {key: params[key][0]}
        current = block.get("current_page", block.get("page"))
        last = block.get("last_page", block.get("total_pages"))
        if current is not None and (block.get("has_more") is True or
                                    (last is not None and int(current) < int(last))):
            return {"page": int(current) + 1}
    return None


def _archive_rows(payload):
    """Accept a real empty list, but never infer one from an error envelope."""
    import kickyt
    while isinstance(payload, dict):
        if (payload.get("error") or payload.get("errors") or payload.get("success") is False or
                payload.get("status") in ("error", "failed")):
            raise ValueError("Kick arşivi hata döndürdü.")
        payload = next((payload[k] for k in ("data", "videos", "results", "items")
                        if k in payload), None)
    if not isinstance(payload, list):
        raise ValueError("Kick arşiv cevabı tanınmadı.")
    rows = kickyt.find_videos(payload)
    if payload and not rows:
        raise ValueError("Kick arşiv kayıtları tanınmadı.")
    return rows


def finished_vods(cfg):
    import kickyt
    name = _channel(cfg["channel"])
    _validate(cfg)
    ident = kickyt.kick_json(f"https://kick.com/api/v2/channels/{name}")["id"]
    if not str(ident).isascii() or not str(ident).isdigit():
        raise ValueError("Kick kanal kimliği geçersiz.")
    base = f"https://web.kick.com/api/v1/channels/{ident}/videos"
    now = time.time()
    found = {}

    def consider(video, requested=None):
        if not isinstance(video, dict):
            return
        key = str(video.get("id", ""))
        if (not _SAFE_ID.fullmatch(key) or video.get("id") is None or
                (requested is not None and key != requested) or
                str(video.get("channel_id", ident)) != str(ident) or
                not video.get("end_time") or video.get("is_live") or
                video.get("status", None if requested else "public") != "public"):
            return
        try:
            end = datetime.fromisoformat(str(video["end_time"]).replace("Z", "+00:00"))
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)
            duration = int(video.get("duration") or 0)
            if duration < 0 or now - end.timestamp() < cfg.get("grace_minutes", 10) * 60:
                return
        except (ValueError, TypeError, OSError, OverflowError):
            log.warning("Geçersiz Kick kayıt bilgisi atlandı: %s", key)
            return
        found[key] = {**video, "duration": duration, "_end": end, "_channel_id": ident}

    url, seen = base, set()
    for _ in range(cfg.get("archive_pages", 20)):
        seen.add(url)
        payload = kickyt.kick_json(url)
        for video in _archive_rows(payload):
            consider(video)
        query = _next_query(payload)
        if not query:
            break
        url = base + "?" + urlencode(query)
        if url in seen:
            log.warning("Kick arşiv sayfası tekrarlandı, tarama durdu.")
            break
    else:
        log.warning("Kick taraması archive_pages sınırına ulaştı.")
    for key in _manual_ids(cfg):
        if key not in found:
            try:
                detail = kickyt.kick_json(f"{base}/{key}")["data"]
                consider(detail, key)
            except Exception as error:
                log.warning("Elle eklenen VOD okunamadı: %s (%s)", key, type(error).__name__)
    return sorted(found.values(), key=lambda v: (v["_end"], str(v["id"])))


class DiskFull(RuntimeError):
    pass


def _usage(root):
    # Never reuse a previous scan: another worker or user can consume the
    # remaining quota between HLS segments. On Windows DirEntry.stat reuses
    # file metadata from directory enumeration, avoiding one open per file.
    total = 0
    pending = [root]
    while pending:
        folder = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if not (os.name == "nt" and os.path.isjunction(entry.path)):
                            pending.append(entry.path)
                    else:
                        total += entry.stat(follow_symlinks=False).st_size
                except FileNotFoundError:
                    continue  # a worker completed or replaced the file
    return total


def require_space(folder, need, cfg):
    """Check additional bytes for one task under the recordings root. Never evict."""
    folder = Path(folder)
    if need < 0:
        raise ValueError("Gerekli boyut negatif olamaz.")
    reserve = _gb(cfg, "min_free_gb", 1)
    limit = _gb(cfg, "max_storage_gb", 0)
    free = shutil.disk_usage(folder).free
    if free < need + reserve:
        raise DiskFull(f"Disk yetersiz: rezerv dahil {(need + reserve)/1e9:.2f} GB gerekli, {free/1e9:.2f} GB boş.")
    if limit:
        used = _usage(folder.parent)
        if used + need > limit:
            raise DiskFull(f"Kayıt kotası yetersiz: {(used+need)/1e9:.2f} GB gerekiyor, sınır {limit/1e9:.2f} GB.")


# NULL source + NULL image denotes a disabled or completed cover. That also
# preserves legacy success tombstones without accidentally replaying uploads.
_MAX_FAILURES = 8


def _connect(root):
    db = sqlite3.connect(Path(root) / "covers.sqlite3", timeout=10)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS covers (
                video TEXT PRIMARY KEY, image BLOB, mime TEXT, attempts INTEGER NOT NULL DEFAULT 0,
                due REAL NOT NULL DEFAULT 0, lease TEXT, error TEXT,
                source TEXT, owner TEXT, paused REAL)""")
            fields = {row[1] for row in db.execute("PRAGMA table_info(covers)")}
            for field, kind in (("source", "TEXT"), ("owner", "TEXT"), ("paused", "REAL")):
                if field not in fields:
                    db.execute(f"ALTER TABLE covers ADD COLUMN {field} {kind}")
        return db
    except BaseException:
        db.close()
        raise


def _read_cover(filename):
    import kickyt
    from PIL import Image
    path = kickyt.BASE / filename
    if path.is_symlink() or path.resolve().parent != kickyt.BASE.resolve():
        raise ValueError("Kapak dosyası uygulama klasöründe olmalı.")
    with path.open("rb") as source:
        image = source.read(2 * 1024 * 1024 + 1)
    if len(image) > 2 * 1024 * 1024:
        raise ValueError("Kapak en çok 2 MiB olmalı.")
    try:
        with Image.open(io.BytesIO(image), formats=["JPEG", "PNG"]) as pic:
            if pic.width * pic.height > 20_000_000:
                raise ValueError("Kapak en çok 20 megapiksel olmalı.")
            mime = Image.MIME[pic.format]
            pic.verify()
        with Image.open(io.BytesIO(image), formats=["JPEG", "PNG"]) as pic:
            pic.load()
    except (OSError, Image.DecompressionBombError, SyntaxError, EOFError) as error:
        raise ValueError("Geçerli bir JPEG veya PNG seçin.") from error
    return image, mime


def _exclusive_source(owner, source):
    """Only retry a mutable profile filename if it still has exactly one owner."""
    import kickyt
    try:
        cfg = {**kickyt.DEFAULTS, **json.loads((kickyt.BASE / "config.json").read_text(encoding="utf-8"))}
        active = {_channel(cfg["channel"]), *(_channel(c) for c in cfg.get("channels", []))}
        names = active | _profiles(cfg).keys()
        owners = {name for name in names
                  if channel_config(cfg, name)["thumbnail"].casefold() == source.casefold()}
        return owner in active and owners == {owner}
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _repair_file(vid):
    if not _SAFE_ID.fullmatch(vid):
        raise ValueError("YouTube video kimliği geçersiz.")
    return f"cover_{vid}.jpg"


def queue_thumbnail(d, vid, cfg):
    """Freeze valid bytes once. Missing files remain bound to channel + filename.

    If ownership becomes ambiguous, only an explicit cover_<YouTube-ID>.jpg
    next to config.json is accepted. An empty thumbnail setting opts out.
    """
    root = Path(d).parent
    with closing(_connect(root)) as db, db:
        if db.execute("SELECT 1 FROM covers WHERE video=?", (vid,)).fetchone():
            return
        image = mime = error = owner = None
        source = cfg.get("thumbnail") or None
        due = 0
        if source:
            owner = _channel(cfg["channel"])
            try:
                image, mime = _read_cover(source)
            except (OSError, ValueError) as exc:
                error = f"Kapak eksik veya geçersiz ({source}). {_repair_file(vid)} dosyasını ekleyin."
                log.warning("%s (%s)", error, type(exc).__name__)
                due = time.time() + 60
        db.execute("""INSERT OR IGNORE INTO covers(video,image,mime,source,owner,due,error)
                      VALUES(?,?,?,?,?,?,?)""", (vid, image, mime, source, owner, due, error))


def _send_cover(client, vid, image, mime):
    from googleapiclient.http import MediaIoBaseUpload
    media = MediaIoBaseUpload(io.BytesIO(image), mimetype=mime)
    client().thumbnails().set(videoId=vid, media_body=media).execute()


def retry_thumbnails(root, client):
    """After 8 failures, only a newly supplied video-specific file resumes work.

    For a frozen image that file signals reactivation but never changes the blob.
    A dead worker's lease expires in 15 minutes.
    """
    import kickyt
    if not (Path(root) / "covers.sqlite3").exists():
        return
    with closing(_connect(root)) as db:
        for _ in range(8):
            now, lease = time.time(), uuid.uuid4().hex
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("""SELECT video,image,mime,attempts,source,owner,paused FROM covers
                    WHERE (image IS NOT NULL OR source IS NOT NULL) AND due<=?
                    ORDER BY due,rowid LIMIT 1""", (now,)).fetchone()
                if not row:
                    return
                vid, image, mime, attempts, source, owner, paused = row
                db.execute("UPDATE covers SET due=?,lease=? WHERE video=?", (now + 900, lease, vid))
            try:
                repair = _repair_file(vid)
                path = kickyt.BASE / repair
                if paused is not None:
                    try:
                        changed = path.is_file() and not path.is_symlink() and path.stat().st_mtime > paused
                    except OSError:
                        changed = False
                    if not changed:
                        with db:
                            db.execute("UPDATE covers SET due=?,lease=NULL WHERE video=? AND lease=?",
                                       (now + 60, vid, lease))
                        continue
                    attempts = 0
                if image is None:
                    filename = repair if path.exists() or not _exclusive_source(owner, source) else source
                    image, mime = _read_cover(filename)
                    attempts = 0
                # Commit repaired bytes before making the first request.
                if row[1] is None or paused is not None:
                    with db:
                        if not db.execute("""UPDATE covers SET image=?,mime=?,attempts=0,paused=NULL
                                WHERE video=? AND lease=?""", (image, mime, vid, lease)).rowcount:
                            continue
                _send_cover(client, vid, image, mime)
            except Exception as error:
                delay = min(86400, 60 * 2 ** min(11, attempts))
                headers = getattr(error, "resp", None)
                retry = headers.get("retry-after", "") if hasattr(headers, "get") else ""
                if str(retry).isdigit() and len(str(retry)) <= 9:
                    delay = max(delay, int(retry))
                message = type(error).__name__
                if image is None:
                    message = f"Kapak eksik veya geçersiz ({source}). {repair} dosyasını ekleyin."
                paused = time.time() if attempts + 1 >= _MAX_FAILURES else None
                if paused is not None:
                    delay = max(60, int(retry) if str(retry).isdigit() and len(str(retry)) <= 9 else 0)
                with db:
                    db.execute("""UPDATE covers SET attempts=?,due=?,error=?,lease=NULL,paused=?
                        WHERE video=? AND lease=?""", (attempts+1, time.time()+delay, message, paused, vid, lease))
                log.warning("Kapak %s yüklenemedi (%s): %s", vid, attempts + 1, message)
            else:
                with db:
                    db.execute("""UPDATE covers SET image=NULL,source=NULL,error=NULL,lease=NULL,paused=NULL
                        WHERE video=? AND lease=?""", (vid, lease))
                log.info("Kapak eklendi: %s", vid)


def thumbnail_errors(root):
    """A panel read must neither create a queue nor claim a retry."""
    path = Path(root) / "covers.sqlite3"
    if not path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
            rows = db.execute("SELECT video,error,attempts,paused FROM covers WHERE error IS NOT NULL")
            return {vid: (f"Kapak bekliyor: {error} ({n} deneme). Yeniden denenecek." if paused is None else
                          f"Kapak durduruldu ({error}, {n} deneme). Devam için {_repair_file(vid)} dosyasını yenileyin.")
                    for vid, error, n, paused in rows}
    except sqlite3.OperationalError:
        return {}  # worker may be initializing the database
