#!/usr/bin/env python3
"""Kick yayınını kaydeder, yayın bitince YouTube'a yükler.
  python kickyt.py auth   -> bir kere YouTube girişi (tarayıcılı bilgisayarda)
  python kickyt.py son    -> son biten VOD'u yükler ve çıkar
  python kickyt.py        -> sürekli çalışır, her yeni yayını yükler
"""
import json, logging, shutil, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path
import durable
import disk_leases
import local_vault
import youtube_policy
import safe_logs
from concurrent.futures import ThreadPoolExecutor

_token_lock = threading.RLock()
_PLAYLIST_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"

if __name__ == "__main__":
    sys.modules["kickyt"] = sys.modules[__name__]

BASE = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent
TOKEN = BASE / "token.json"
SECRETS = BASE / "client_secret.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]
STREAMLINK = [sys.executable, "--streamlink"] if getattr(sys, "frozen", False) else [sys.executable, "-m", "streamlink"]
log = logging.getLogger("kickyt")

DEFAULTS = {
    "channel": "",
    "mode": "vod",  # "vod": yayın bitince Kick VOD'unu indir, "record": canlıyken kaydet
    "quality": "best",
    "privacy": "private",
    "title": "Yayın Tekrarı Bölüm {bolum}",  # {bolum} {date} {title}
    "first_episode": 1,
    "thumbnail": "kapak.jpg",
    "description": "{date} tarihli Kick yayını.\nCanlı izle: https://kick.com/{channel}",
    "tags": ["kick", "yayın tekrarı"],
    "category_id": "20",
    "poll_seconds": 60,
    "grace_minutes": 10,
    "part_hours": 11,
    "keep_files": False,
    "backup_dir": "",  # doluysa silmeden önce buraya kopyalanır (örn. Drive klasörü)
    "data_dir": "kayitlar",
    "download_mbps": 0,
    "upload_mbps": 0, "max_downloads": 1, "playlist_id": "",
    "adaptive_network": True,
    "original_names": True,
    "capture_chat": False,
    "video_encoder": 'auto',
    "channels": [], "schedule": "", "notifications": False,
    "manual_vods": [], "archive_pages": 20, "channel_settings": {},
    "min_free_gb": 1, "max_storage_gb": 0,
}

def load_config():
    if not (BASE / "config.json").exists():
        sys.exit("Önce panelde kanal ayarlarını kaydedin veya config.example.json dosyasını config.json olarak kopyalayın.")
    cfg = {**DEFAULTS, **json.loads((BASE / "config.json").read_text(encoding="utf-8"))}
    if not cfg["channel"]:
        sys.exit("config.json içinde 'channel' boş.")
    return cfg

def read_meta(d):
    import durable
    return durable.read_meta(d)

def write_meta(d, meta):
    import durable
    durable.write_meta(d, meta)

def read_client(*, migrate=False):
    raw = SECRETS.read_text(encoding="utf-8-sig")
    client = json.loads(local_vault.reveal(raw))
    if migrate and sys.platform == "win32" and not raw.startswith("dpapi:v1:"):
        local_vault.replace(SECRETS, raw)
    return client


def read_token():
    with _token_lock:
        return json.loads(local_vault.reveal(TOKEN.read_text(encoding="utf-8")))


def _migrate_token():
    with _token_lock:
        raw = TOKEN.read_text(encoding="utf-8")
        if not raw.startswith("dpapi:") and sys.platform == "win32":
            json.loads(raw)
            local_vault.replace(TOKEN, raw)


def account_id():
    if not TOKEN.exists():
        return None
    return read_token().get("kickyt_account")

def job_settings(cfg):
    return {"capture_chat": cfg.get("capture_chat", False), "youtube_account": account_id(), "selected_channel": cfg["channel"], "selected_privacy": cfg["privacy"],
            "settings": {k: cfg[k] for k in ("title", "description", "tags", "category_id",
                "quality", "part_hours", "playlist_id", "thumbnail", "keep_files", "backup_dir", "original_names") if k in cfg}}

def bound_config(cfg, meta):
    return {**cfg, **meta.get("settings", {}),
            "privacy": meta.get("selected_privacy", cfg["privacy"])}

# ---------- kayıt ----------
def probe(url):
    """Yayın açıksa bilgisini döndürür, kapalıysa None."""
    r = subprocess.run(STREAMLINK + ["--json", url], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180)
    try:
        data = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError("Streamlink yanıtı okunamadı. Mevcut kayıt açık tutuluyor.") from None
    if data.get("streams"):
        return data.get("metadata") or {}
    err = data.get("error", "")
    if err and "No playable streams" not in err:
        raise RuntimeError("Kick yayın durumu doğrulanamadı.")
    return None

def open_session(root, channel):
    for d, meta in durable.snapshot(root, ("recording",)):
        if meta.get("selected_channel") == channel:
            return d
    return None

def record_loop(cfg, root):
    url = f"https://kick.com/{cfg['channel']}"
    while True:
        try:
            info = probe(url)
            d = open_session(root, cfg["channel"])
            if info is not None:
                if d is None:
                    import extras, automation
                    if not extras.allowed(cfg):
                        time.sleep(cfg["poll_seconds"])
                        continue
                    now = datetime.now()
                    d = root / (now.strftime("%Y-%m-%d_%H-%M-%S_%f_") + cfg["channel"])
                    d.mkdir()
                    write_meta(d, {**job_settings(cfg), "state": "recording", "start_ts": time.time(), "title": info.get("title") or "Yayın",
                                   "date": now.strftime("%d.%m.%Y"), "last_seen": time.time(), "uploaded": {}})
                    log.info("Yayın başladı: %s", info.get("title"))

                part = d / f"ham_{int(time.time())}.ts"
                import transfer
                with disk_leases.reserve(d, 1_000_000_000, cfg), transfer.awake(), subprocess.Popen(STREAMLINK + ["--stream-segment-attempts", "10", "--stream-timeout", "120",
                                                    "-o", str(part), url, cfg["quality"]]) as recorder:
                    try:
                        while recorder.poll() is None:
                            try:
                                recorder.wait(timeout=10)
                            except subprocess.TimeoutExpired:
                                disk_leases.check(d, 100_000_000, cfg)
                    except BaseException:
                        recorder.kill()
                        raise
                    if recorder.returncode:
                        log.warning("Canlı bağlantı kesildi. Kayıt durumu yeniden kontrol edilecek.")
                meta = read_meta(d)
                meta["last_seen"] = time.time()
                write_meta(d, meta)
                time.sleep(15)  # kısa kopmalarda hemen tekrar bağlan
                continue
            if d and time.time() - read_meta(d)["last_seen"] > cfg["grace_minutes"] * 60:
                meta = read_meta(d)
                meta["state"] = "ended"
                write_meta(d, meta)
                log.info("Yayın bitti, yükleme sırasına alındı: %s", d.name)
        except Exception:
            log.exception("Kayıt döngüsünde hata")
        time.sleep(cfg["poll_seconds"])

# ---------- VOD ----------
def kick_json(url):
    from curl_cffi import requests  # Cloudflare için Chrome taklidi
    r = requests.get(url, impersonate="chrome", timeout=60,
                     headers={"Accept": "application/json", "Referer": "https://kick.com/"})
    r.raise_for_status()
    return r.json()

def find_videos(data):
    """Cevabın içindeki video kayıtlarını bulur (resmi olmayan API, şekli değişebilir)."""
    if isinstance(data, dict):
        if "id" in data and "end_time" in data:
            return [data]
        data = list(data.values())
    return [v for x in data for v in find_videos(x)] if isinstance(data, list) else []

def finished_vods(cfg):
    import automation
    return automation.finished_vods(cfg)

def queue_vod(root, v, state="download", cfg=None):
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]+", str(v["id"])):
        raise ValueError("Geçersiz yayın kimliği")
    d = root / f"vod_{v['id']}"
    if d.is_symlink():
        raise ValueError("Geçersiz görev klasörü.")
    d.mkdir(exist_ok=True)
    if not (d / "meta.json").exists():
        write_meta(d, {**(job_settings(cfg) if cfg else {}), "state": state,
                       "id": str(v["id"]), "channel_id": v["_channel_id"],
                       "title": v.get("title") or "Yayın", "end_ts": v["_end"].timestamp(),
                       "date": v["_end"].astimezone().strftime("%d.%m.%Y"),
                       "duration": v.get("duration") or 0, "uploaded": {}})
    elif str(read_meta(d).get("channel_id")) != str(v["_channel_id"]):
        raise ValueError("Kayıt başka kanala ait")
    return d

def download_size(cfg, channel_id, meta):
    """İndirme + birleştirme için gereken tahmini yer."""
    try:
        import archive
        rate = archive.estimate(channel_id, meta["id"], cfg["quality"])[1]
    except Exception:
        rate = 8_000_000
    return int(rate * meta["duration"] / 8 * 2.1) + 1_000_000_000

def download(d, cfg):
    meta = read_meta(d)
    part = d / "indiriliyor.part"
    # Liste yanıtında recording_url boş olabilir. Her denemede güncel adresi al.
    channel_id = meta.get("channel_id") or kick_json(f"https://kick.com/api/v2/channels/{cfg['channel']}")["id"]
    info = kick_json(f"https://web.kick.com/api/v1/channels/{channel_id}/videos/{meta['id']}")["data"]
    if (str(info.get("id", meta["id"])) != str(meta["id"]) or
            str(info.get("channel_id", channel_id)) != str(channel_id) or
            info.get("is_live") or info.get("status", "public") != "public"):
        raise ValueError("Yayın kimliği veya erişim durumu değişti.")
    playlist = info.get("recording_url") or ""
    if not playlist.startswith("https://"):
        raise RuntimeError("Kick bu kayıt için oynatma adresi vermedi.")
    import automation, media
    cfg = bound_config(cfg, meta)
    estimate = existing = 0
    if not (d / "ham_1.ts").exists():
        existing = part.stat().st_size if part.is_file() else 0
        estimate = download_size(cfg, channel_id, meta)
    try:
        with disk_leases.reserve(d, max(0, estimate - existing), cfg):
            if meta.get("youtube_account") or cfg.get("_require_auth"):
                youtube_health(meta.get("duration", 0), meta.get("youtube_account"),
                               playlist=cfg.get("playlist_id"))
            log.info("VOD indiriliyor: %s", meta["title"])
            media.download(d, cfg, meta, playlist)
    except automation.DiskFull as exc:
        exc.required_total = estimate
        raise

    meta["state"] = "ended"
    for key in ("error", "fails", "retry_at"):
        meta.pop(key, None)
    write_meta(d, meta)

def note_error(d, error):
    meta = read_meta(d)
    meta["error"] = safe_logs.clean(error)[:300]
    write_meta(d, meta)

def try_download(d, cfg):
    """Hata olursa giderek uzayan aralıkla tekrar dener, diğer yayınları engellemez."""
    meta = read_meta(d)
    if _blocked(meta) or time.time() < meta.get("retry_at", 0):
        return
    try:
        download(d, cfg)
    except Exception as e:
        log.exception("%s indirilemedi, sonra tekrar denenecek", d.name)
        meta = read_meta(d)
        import automation
        if isinstance(e, youtube_policy.Rejected) and _block(d, meta, e):
            return
        if isinstance(e, automation.DiskFull):
            meta["state"] = "queued"
            if getattr(e, "required_total", None):
                meta["admission_estimate"] = e.required_total
        meta["fails"] = meta.get("fails", 0) + 1
        meta["retry_at"] = getattr(e, "until", time.time() + min(60 * 2 ** min(meta["fails"], 6), 3600))
        write_meta(d, meta)
        note_error(d, e)

def select_vods(cfg, root, ids):
    """Only accept finished videos returned by Kick for the configured channel."""
    if not isinstance(ids, list) or not ids or not all(isinstance(x, str) for x in ids):
        raise ValueError("En az bir yayın seçin.")
    selected = set(ids)
    videos = [v for v in finished_vods(cfg) if str(v["id"]) in selected]
    if len(videos) != len(selected):
        raise ValueError("Bazı kayıtlar artık erişilebilir değil veya bekleme süresi dolmadı.")
    root.mkdir(exist_ok=True)
    pending = []
    for video in videos:
        d = queue_vod(root, video, state="skipped")
        meta = read_meta(d)
        if meta["state"] != "skipped" or meta.get("uploaded"):
            raise ValueError("Seçilen yayın zaten sırada veya işlenmiş. Listeyi kontrol edin.")
        pending.append((d, meta))
    for d, meta in pending:
        meta.update(state="queued", **job_settings(cfg))
        write_meta(d, meta)


def advance_queue(cfg, root):
    waiting = []
    slots = cfg.get("max_downloads", 1)
    now = time.time()
    for folder, meta in durable.snapshot(root, ("queued", "download", "ended", "merged")):
        if meta.get("selected_channel", cfg["channel"]) != cfg["channel"]:
            continue
        if _blocked(meta):
            continue
        if meta["state"] in ("ended", "merged", "download"):
            if max(meta.get("retry_at", 0), meta.get("upload_retry_at", 0)) <= now:
                slots -= 1
                if not slots:
                    return
        if meta["state"] == "queued" and meta.get("selected_channel") == cfg["channel"]:
            waiting.append((folder, meta))
    if waiting:
        import task_tools
        for _ in range(slots):
            task_tools.admit(cfg, waiting)
            remaining = [(d, m) for d, m in waiting if m["state"] == "queued"]
            if len(remaining) == len(waiting) or not remaining:
                break
            waiting = remaining


def discover(cfg, root):
    import automation
    seen = automation.watch_marker(root, cfg)
    initial = not seen.exists()
    cutoff = time.time() if initial else seen.stat().st_mtime
    for v in finished_vods(cfg):
        historical = initial or v["_end"].timestamp() + cfg["grace_minutes"] * 60 < cutoff
        queue_vod(root, v, "skipped" if historical else "queued", cfg)
    if initial:
        import os
        seen.touch()
        os.utime(seen, (cutoff, cutoff))

def vod_cycle(profiles, root):
    import extras, transfer, metrics
    from itertools import zip_longest
    limit = 1 if metrics.eco(root) else profiles[0].get("max_downloads", 1)
    batches = []
    for cfg in profiles:
        try:
            discover(cfg, root)
        except Exception:
            log.exception("%s arşivi alınamadı", cfg["channel"])
    for cfg in profiles:
        if transfer.paused(root) or not extras.allowed(cfg):
            continue
        try:
            advance_queue(dict(cfg, max_downloads=limit), root)
            rows = [(folder, meta) for folder, meta in durable.snapshot(root, ("download",))
                    if meta.get("selected_channel") == cfg["channel"] and not _blocked(meta) and meta.get("retry_at", 0) <= time.time()]
            rows.sort(key=lambda row: (-row[1].get("priority", 0), row[1].get("end_ts", 0)))
            batches.append([(folder, cfg, m.get("priority", 0)) for folder, m in rows])
        except Exception:
            log.exception("%s VOD kuyruğu hatası", cfg["channel"])
    # Round-robin keeps one channel's backlog from occupying every initial slot.
    with ThreadPoolExecutor(max_workers=limit, thread_name_prefix="vod") as pool:
        def run(item):
            folder, cfg, _ = item
            if not transfer.paused(root) and extras.allowed(cfg):
                try:
                    try_download(folder, cfg)
                except Exception:
                    log.exception("%s VOD görevi başlatılamadı", folder.name)
        # An explicit priority applies across channels, without spending a
        # channel's turn among the remaining ordinary items.
        pending = [item for batch in batches for item in batch if item[2]]
        pending.sort(key=lambda item: item[2], reverse=True)
        ordinary = [[item for item in batch if not item[2]] for batch in batches]
        pending.extend(item for group in zip_longest(*ordinary) for item in group if item)
        list(pool.map(run, pending))


def vod_loop(profiles, root):
    import metrics
    while True:
        vod_cycle(profiles, root)
        time.sleep(profiles[0]["poll_seconds"] * (2 if metrics.eco(root) else 1))


def upload_latest(cfg, root):
    vods = finished_vods(cfg)
    if not vods:
        sys.exit("Bitmiş VOD bulunamadı (kanalda VOD açık mı?).")
    d = queue_vod(root, vods[-1], cfg=cfg)
    meta = read_meta(d)
    if meta["state"] == "empty":
        sys.exit("Son yayından video çıkmadı.")
    if meta["state"] == "queued":
        sys.exit("Bu yayın zaten sırada. Otomatik izlemeyi başlatın.")
    if meta["state"] == "done":
        sys.exit("Son VOD zaten yüklenmiş.")
    if meta["state"] == "skipped":
        meta.update(state="download", **job_settings(cfg))
        write_meta(d, meta)
    if meta.get("selected_channel") != cfg["channel"] or meta["state"] == "needs_review":
        sys.exit("Kanal veya görev durumu incelenmeli.")
    failures = 0
    while True:
        current = read_meta(d)
        if _blocked(current):
            sys.exit(current.get("error") or "Görevi geçmişten kontrol edin.")
        try:
            if current["state"] == "download":
                download(d, cfg)
            process(d, cfg)
            current = read_meta(d)
            if current["state"] == "needs_review":
                sys.exit(current.get("error", "İnceleme gerekli."))
            if current["state"] == "done":
                return
            if current["state"] in ("verifying", "merged", "cleanup") and current.get("verify_after"):
                log.info("YouTube işleme onayı bekleniyor. Tek seferlik işlem doğrulama bitince kapanacak.")
                failures = 0
                time.sleep(max(1, min(120, current["verify_after"] - time.time())))
                continue
            sys.exit("Görev tamamlanamadı. Görev durumunu kontrol edin.")
        except Exception as e:
            failures += 1
            deferred = youtube_policy.defer(BASE, e)
            if not deferred and _block(d, read_meta(d), e):
                sys.exit(read_meta(d)["error"])
            note_error(d, deferred or e)
            if deferred:
                sys.exit(str(deferred))
            if failures >= 12:
                sys.exit("Yüklenemedi. Sorunu giderip tekrar deneyin.")
            time.sleep(300)


def _token_stamp():
    try:
        return TOKEN.stat().st_mtime_ns
    except OSError:
        return 0


def _blocked(meta):
    block = meta.get("upload_blocked")
    if not isinstance(block, dict) or block.get("retry") != meta.get("manual_retry", 0):
        return False
    return "token" not in block or block["token"] == _token_stamp()


def _block(d, meta, error):
    failure = youtube_policy.rejection(error)
    if failure is None:
        return False
    block = {"retry":meta.get("manual_retry", 0)}
    if failure.reauth:
        block["token"] = _token_stamp()
    meta.update(upload_blocked=block, error=str(failure), upload_retry_at=0, retry_at=0)
    write_meta(d, meta)
    log.warning("%s • %s", d.name, failure)
    return True


def restart_expired(root, key, revision):
    """Operator has checked Studio and explicitly approved replacing a dead session."""
    import task_tools
    with durable.worker_lock(root):
        d = task_tools._folder(Path(root).resolve(), key)
        m = read_meta(d)
        name = m.get("expired_upload")
        if (not name or m.get("state") != "needs_review" or m.get("review_phase") != "merged"
                or type(revision) != int or revision != m.get("_revision")
                or name != m.get("in_flight") or not m.get("sessions", {}).get(name)
                or not durable._valid_ledger(m) or name in m["uploaded"] or name not in m["manifest"]
                or not m.get("youtube_account") or m["youtube_account"] != account_id()
                or durable._hash(d / name) != m["manifest"][name]):
            raise ValueError("Oturum veya görev değişti. Dosyayı ve ilk YouTube hesabını kontrol edin.")
        m["sessions"].pop(name)
        for k in ("in_flight","in_flight_title","expired_upload","progress","review_phase",
                  "error","upload_blocked","upload_retry_at"):
            m.pop(k, None)
        m.update(state="merged",manual_retry=m.get("manual_retry",0)+1)
        write_meta(d,m)
        return {"ok":True}


# ---------- birleştirme ----------
def merge(d, part_hours):
    import media
    return media.merge(d, part_hours)

# ---------- bölüm numarası ve kapak ----------
def next_episode(cfg):
    """Sıradaki numarayı verir ve bolum.txt'yi bir artırır."""
    f = BASE / "bolum.txt"
    n = int(f.read_text().strip()) if f.exists() else cfg["first_episode"]
    tmp = f.with_suffix(".counter.tmp")
    tmp.write_text(str(n + 1))
    tmp.replace(f)
    return n

def youtube_client():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    import google_auth_httplib2, httplib2
    youtube_policy.check(BASE)
    with _token_lock:
        token = read_token()
        creds = Credentials.from_authorized_user_info(token)
        if not creds.has_scopes(SCOPES):
            raise AccessError("YouTube okuma izni gerekli. Panelden tekrar giriş yapın.")
        if not creds.valid:
            creds.refresh(Request())
            save_token(creds, token.get("kickyt_account"))
    transport = httplib2.Http(timeout=180)
    # In Google's resumable protocol 308 means "resume incomplete", not a redirect.
    transport.redirect_codes = transport.redirect_codes - {308}
    http = google_auth_httplib2.AuthorizedHttp(creds, http=transport)
    return build("youtube", "v3", http=http, static_discovery=True)


class PreflightError(RuntimeError):
    # No media bytes have been submitted by this attempt.
    safe_rejection = True


class AccessError(PreflightError, youtube_policy.LoginRequired):
    pass


class InvalidUpload(PreflightError, youtube_policy.Rejected):
    pass


def youtube_health(duration=0, expected=None, *, yt=None, playlist=None):
    youtube_policy.check(BASE)
    try:
        owner = account_id()
        if not owner or (expected and expected != owner):
            raise AccessError("YouTube hesabı değişti. Görevin ilk hesabıyla yeniden giriş yapın.")
        if playlist and _PLAYLIST_SCOPE not in (read_token().get("scopes") or []):
            raise AccessError("Oynatma listesi izni için panelden yeniden giriş yapın.")
        api = yt or youtube_client()
        rows = api.channels().list(part="id,status", mine=True).execute().get("items", [])
        if len(rows) != 1 or rows[0].get("id") != owner:
            raise AccessError("YouTube kanal kimliği eşleşmiyor. Doğru kanalı bağlayın.")
        status = rows[0].get("status", {}).get("longUploadsStatus", "longUploadsUnspecified")
        if duration > 900 and status != "allowed":
            message = {
                "eligible": "15 dakikadan uzun videolar için youtube.com/verify üzerinden kanalı doğrulayın.",
                "disallowed": "Kanal uzun videoya kapalı. YouTube Studio’da özellik uygunluğunu ve kısıtlamaları kontrol edin.",
            }.get(status, "15 dakikadan uzun video izni doğrulanamadı. Kanal erişimini yenileyip tekrar kontrol edin.")
            raise AccessError(message)
        if playlist:
            lists = api.playlists().list(part="snippet", id=playlist,
                                         fields="items(id,snippet/channelId)").execute().get("items", [])
            if not any(row.get("id") == playlist and row.get("snippet", {}).get("channelId") == owner
                       for row in lists):
                raise AccessError("Oynatma listesi bulunamadı veya bağlı YouTube kanalına ait değil.")
        return {"account": owner, "longUploadsStatus": status}
    except (PreflightError, youtube_policy.Deferred):
        raise
    except Exception as exc:
        raise (youtube_policy.defer(BASE, exc) or youtube_policy.rejection(exc) or
               PreflightError("YouTube bağlantısı doğrulanamadı. Ağı ve kanal izinlerini kontrol edin.")) from None

def clean_title(text, suffix=""):
    text = text.replace("<", "").replace(">", "").strip()
    return text[:100 - len(suffix)] + suffix

def network_errors():
    import http.client
    import httplib2
    from google.auth.exceptions import TransportError
    return (OSError, httplib2.HttpLib2Error, http.client.HTTPException, TransportError)

def upload_file(yt, path, title, cfg, description, session=None, on_update=None):
    """Kesintiye dayanıklı yükleme. session verilirse yarım kalan yerden devam eder."""
    import transfer
    if cfg.get("_durable_upload") and cfg.get("channel"):
        if transfer.upload_paused(path.parent.parent):
            raise PreflightError("YouTube yüklemesi duraklatıldı. Panelden devam ettirin.")
        import media as video
        try:
            duration = video.quality(path)["duration"]
            video.upload_limits(duration, path.stat().st_size)
        except Exception as exc:
            raise InvalidUpload("Yükleme öncesi video boyutu veya süresi doğrulanamadı. " + safe_logs.clean(exc)[:160]) from None
        youtube_health(duration, cfg.get("_expected_owner"), yt=yt, playlist=cfg.get("playlist_id"))
    with path.open("rb") as stream:
        media = transfer.upload_media(stream, cfg)
        return _upload_media(yt, media, path, title, cfg, description, session, on_update)


def _upload_media(yt, media, path, title, cfg, description, session, on_update):
    import transfer
    from googleapiclient.errors import HttpError
    from google.auth.exceptions import RefreshError
    body = {"snippet": {"title": title, "description": description,
                        "tags": cfg["tags"], "categoryId": cfg["category_id"]},
            "status": {"privacyStatus": cfg["privacy"], "selfDeclaredMadeForKids": False}}
    size = media.size()

    def new_request(uri=None):
        media.stream().seek(0)
        req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
        if uri:  # önce sunucuya "nerede kalmıştık" diye sorar
            req.resumable_uri = uri
            req._in_error_state = True
        return req

    saved = session["uri"] if session and session.get("size") == size else None
    meter = None
    root = path.parent.parent if cfg.get("_durable_upload") and cfg.get("channel") else None
    if root is not None and (path.parent / "meta.json").is_file():
        import metrics
        meter = metrics.Meter(path.parent, "upload", size)
    baseline = bool(saved)
    if baseline and meter and type(session.get("offset")) is int and 0 <= session["offset"] <= size:
        meter.reset(session["offset"])
        baseline = False
    req = new_request(saved)

    def checkpoint():
        if on_update:
            record = None
            if req.resumable_uri:
                record = {"uri": req.resumable_uri, "size": size, "offset": req.resumable_progress}
            on_update(record, percent)

    response, fails, restarts, shown, percent = None, 0, 0, -10, 0
    while response is None:
        error = None
        if root is not None and transfer.upload_paused(root):
            raise PreflightError("YouTube yüklemesi duraklatıldı. Panelden devam ettirin.")
        try:
            status, response = transfer.next_chunk(req)
            fails = 0
            if meter:
                if baseline:
                    meter.reset(status.resumable_progress if status else size)
                else:
                    meter.update(status.resumable_progress if status else size)
                baseline = False
            if status:
                percent = int(status.progress() * 100)
                if percent >= shown + 10:
                    shown = percent
                    log.info("%s: %%%d", path.name, percent)
        except RefreshError as e:
            if req.resumable_uri:
                checkpoint()
            failure = youtube_policy.rejection(e)
            if failure:
                raise failure from None
            raise PreflightError("Google oturumu geçici olarak yenilenemedi.") from None
        except HttpError as e:
            code = e.resp.status
            deferred = youtube_policy.defer(BASE, e)
            if deferred:
                if req.resumable_uri:
                    checkpoint()
                raise deferred from None
            if not cfg.get("_durable_upload") and code in (404, 410) and req.resumable_uri and restarts < 2:
                log.warning("Yükleme oturumunun süresi dolmuş, baştan başlanıyor.")
                req, restarts, percent = new_request(), restarts + 1, 0
                continue
            if code in (404, 410) and req.resumable_uri:
                checkpoint()
                raise
            failure = youtube_policy.rejection(e)
            if failure:
                if req.resumable_uri:
                    checkpoint()
                raise failure from None
            if code != 429 and code < 500:
                if not req.resumable_uri:
                    raise PreflightError(f"YouTube yükleme isteğini reddetti (HTTP {code}). "
                                         "Kanal izinlerini ve video bilgilerini kontrol edin.") from None
                raise
            # A final chunk may already have committed. Probe the same session
            # before sending more bytes, even when the failed PUT had no reply.
            if req.resumable_uri:
                req._in_error_state = True
            error = e
        except network_errors() as e:
            if req.resumable_uri:
                req._in_error_state = True
            error = e
        if response is None:
            checkpoint()
        if error:
            fails += 1
            if fails > cfg.get("_upload_retry_limit", 4):
                if not req.resumable_uri:
                    raise PreflightError("Yükleme oturumu başlatılamadı. Bağlantı yenilendiğinde tekrar denenecek.") from None
                raise error
            log.warning("Bağlantı hatası, tekrar deneniyor (%s): %s", fails, type(error).__name__)
            delay = min(2 ** min(fails, 9), 300)
            if root is None:
                time.sleep(delay)
            else:
                # Exit at the next safe checkpoint even during network backoff.
                for _ in range(delay):
                    if transfer.upload_paused(root):
                        break
                    time.sleep(1)
    return response["id"]

def process(d, cfg, client=None):
    import durable, automation
    meta = read_meta(d)
    if meta.get("youtube_account") and account_id() != meta["youtube_account"]:
        raise AccessError("YouTube hesabı değişti. Görevin ilk hesabıyla yeniden giriş yapın.")
    cfg = bound_config(cfg, meta)
    if meta["state"] == "ended" and not (d / ".merge.json").exists():
        size = sum(p.stat().st_size for p in d.glob("ham_*.ts"))
        staged = sum(p.stat().st_size for p in (d / ".remux").glob("video_*.mp4"))
        with disk_leases.reserve(d, max(0, size - staged) + 500_000_000, cfg):
            return durable.process(d, cfg, client or youtube_client)
    return durable.process(d, cfg, client or youtube_client)

def upload_cycle(profiles, root):
    import extras, automation, transfer
    by_channel = {cfg["channel"]: cfg for cfg in profiles}
    for d, meta in durable.snapshot(root, durable.ACTIVE):
        try:
            cfg = by_channel.get(meta.get("selected_channel"))
            if not cfg or _blocked(meta) or meta["state"] not in ("ended", "merged", "verifying", "backup", "cleanup"):
                continue
            if meta["state"] in ("ended", "merged") and (not extras.allowed(cfg) or transfer.upload_paused(root)):
                continue
            try:
                youtube_policy.check(BASE)
            except youtube_policy.Deferred:
                return
            if time.time() >= meta.get("upload_retry_at", 0):
                process(d, cfg)
        except Exception as e:
            log.exception("%s işlenemedi", d.name)
            try:
                meta = read_meta(d)
                deferred = youtube_policy.defer(BASE, e)
                if not deferred and _block(d, meta, e):
                    continue
                paused = transfer.upload_paused(root)
                meta.update(error=safe_logs.clean(deferred or e)[:300],
                            upload_retry_at=deferred.until if deferred else (0 if paused else time.time()+300))
                write_meta(d, meta)
            except Exception:
                log.exception("Hata bilgisi yazılamadı")
    automation.retry_thumbnails(root, client=youtube_client)

def upload_loop(profiles, root):
    while True:
        try:
            upload_cycle(profiles, root)
        except Exception:
            log.exception("Yükleme döngüsü hatası")
        time.sleep(30)

# ---------- giriş ----------
def save_token(creds, identity):
    if not set(SCOPES).issubset(creds.granted_scopes or creds.scopes or []):
        raise RuntimeError("YouTube okuma ve yükleme izinleri gerekli.")
    if not identity or not creds.refresh_token:
        raise RuntimeError("Kanal kimliği veya yenileme izni alınamadı. Eski oturum korundu.")
    data = json.loads(creds.to_json())
    data["kickyt_account"] = identity
    with _token_lock:
        local_vault.replace(TOKEN, json.dumps(data))

def auth():
    from google_auth_oauthlib.flow import InstalledAppFlow
    config_path = BASE / "config.json"
    settings = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    scopes = list(SCOPES)
    if settings.get("playlist_id") or any(item.get("playlist_id") for item in settings.get("channel_settings", {}).values()):
        scopes.append(_PLAYLIST_SCOPE)
    creds = InstalledAppFlow.from_client_config(read_client(migrate=True), scopes).run_local_server(
        port=0, authorization_prompt_message="", prompt="consent", access_type="offline")
    if not set(scopes).issubset(creds.granted_scopes or creds.scopes or []):
        raise RuntimeError("Gerekli YouTube izinleri verilmedi. Eski oturum korundu.")
    from googleapiclient.discovery import build
    channels = build("youtube", "v3", credentials=creds).channels().list(part="id", mine=True).execute()
    items = channels.get("items", [])
    if len(items) != 1:
        raise RuntimeError("Tek bir YouTube kanalı seçerek yeniden giriş yapın.")
    save_token(creds, items[0]["id"])
    print("Tamam, token.json oluşturuldu.")

def locked_auth():
    import durable
    path = BASE / "config.json"
    settings = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    with durable.worker_lock(BASE / settings.get("data_dir", DEFAULTS["data_dir"])):
        return auth()

def run_profiles(profiles, root):
    vods = [cfg for cfg in profiles if cfg["mode"] == "vod"]
    live = [cfg for cfg in profiles if cfg["mode"] == "record"]
    for profile in (live if vods else live[1:]):
        threading.Thread(target=record_loop, args=(profile, root),
                         name="live-" + profile["channel"], daemon=True).start()
    if vods:
        return vod_loop(vods, root)
    return record_loop(live[0], root)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  safe_logs.handler(BASE / "kickyt.log")])
    safe_logs.redact_handlers()
    if sys.argv[1:] == ["auth"]:
        return locked_auth()
    cfg = load_config()
    if not shutil.which("ffprobe"):
        sys.exit("ffprobe kurulu değil.")
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg kurulu değil.")
    if not TOKEN.exists():
        sys.exit("Önce YouTube ile giriş yap (panelden ya da: python kickyt.py auth).")
    if not account_id() or not set(SCOPES).issubset(read_token().get("scopes") or []):
        sys.exit("YouTube işleme kontrolü için panelden tekrar giriş yapın.")
    root = BASE / cfg["data_dir"]
    root.mkdir(exist_ok=True)
    import automation, durable, extras
    automation.validate_settings(cfg)
    profiles = [dict(profile, _require_auth=True) for profile in extras.channels(cfg)]
    with durable.worker_lock(root):
        _migrate_token()
        if SECRETS.is_file():
            read_client(migrate=True)
        durable.recover(root)
        for file in root.glob("*/meta.json"):
            meta = read_meta(file.parent)
            if not meta.get("selected_channel") and meta["state"] not in ("done", "skipped", "empty", "needs_review"):
                meta.update(state="needs_review", error="Eski kayıt için kanal doğrulanmalı.")
                write_meta(file.parent, meta)
        import chat_capture, transfer
        single = sys.argv[1:] == ["son"]
        if single and (transfer.paused(root) or transfer.upload_paused(root)):
            sys.exit("Aktarım duraklatıldı. Önce panelden devam ettirin.")
        watched = profiles[:1] if single else profiles
        watcher = chat_capture.start(root, watched)
        try:
            if single:
                try:
                    return upload_latest(profiles[0], root)
                finally:
                    automation.retry_thumbnails(root, client=youtube_client)
                    if watched[0].get("capture_chat"):
                        chat_capture.drain(root, watched, timeout=30)
            threading.Thread(target=upload_loop, args=(profiles, root), daemon=True).start()
            log.info("İzleniyor: %s", ", ".join(c["channel"] for c in profiles))
            run_profiles(profiles, root)
        finally:
            watcher.set()

if __name__ == "__main__":
    main()
