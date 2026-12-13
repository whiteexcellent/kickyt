#!/usr/bin/env python3
"""Kick yayınını kaydeder, yayın bitince YouTube'a yükler.
  python kickyt.py auth   -> bir kere YouTube girişi (tarayıcılı bilgisayarda)
  python kickyt.py son    -> son biten VOD'u yükler ve çıkar
  python kickyt.py        -> sürekli çalışır, her yeni yayını yükler
"""
import json, logging, shutil, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
TOKEN = BASE / "token.json"
SECRETS = BASE / "client_secret.json"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
STREAMLINK = [sys.executable, "-m", "streamlink"]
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
}

def load_config():
    if not (BASE / "config.json").exists():
        sys.exit("Önce panelde kanal ayarlarını kaydedin veya config.example.json dosyasını config.json olarak kopyalayın.")
    cfg = {**DEFAULTS, **json.loads((BASE / "config.json").read_text(encoding="utf-8"))}
    if not cfg["channel"]:
        sys.exit("config.json içinde 'channel' boş.")
    return cfg

def read_meta(d):
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))

def write_meta(d, meta):
    tmp = d / "meta.tmp"
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(20):
        try:
            return tmp.replace(d / "meta.json")
        except PermissionError:  # Windows: panel o an dosyayı okuyor
            if attempt == 19:
                raise
            time.sleep(0.1)

# ---------- kayıt ----------
def probe(url):
    """Yayın açıksa bilgisini döndürür, kapalıysa None."""
    r = subprocess.run(STREAMLINK + ["--json", url], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180)
    try:
        data = json.loads(r.stdout)
    except ValueError:
        log.warning("streamlink cevap vermedi: %s", (r.stderr or r.stdout)[-300:])
        return None
    if data.get("streams"):
        return data.get("metadata") or {}
    err = data.get("error", "")
    if err and "No playable streams" not in err:
        log.warning("Kick hatası (yayın kapalı sayılmadı mı kontrol et): %s", err)
    return None

def open_session(root):
    for d in sorted(root.iterdir()):
        if (d / "meta.json").exists() and read_meta(d)["state"] == "recording":
            return d
    return None

def record_loop(cfg, root):
    url = f"https://kick.com/{cfg['channel']}"
    while True:
        try:
            info = probe(url)
            d = open_session(root)
            if info is not None:
                if d is None:
                    now = datetime.now()
                    d = root / now.strftime("%Y-%m-%d_%H-%M-%S")
                    d.mkdir()
                    write_meta(d, {"state": "recording", "title": info.get("title") or "Yayın",
                                   "date": now.strftime("%d.%m.%Y"), "last_seen": time.time(), "uploaded": {}})
                    log.info("Yayın başladı: %s", info.get("title"))
                part = d / f"ham_{int(time.time())}.ts"
                subprocess.run(STREAMLINK + ["--stream-segment-attempts", "10", "--stream-timeout", "120",
                                             "-o", str(part), url, cfg["quality"]])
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
    """Bitmiş VOD'lar, eskiden yeniye."""
    channel_id = kick_json(f"https://kick.com/api/v2/channels/{cfg['channel']}")["id"]
    videos = find_videos(kick_json(f"https://web.kick.com/api/v1/channels/{channel_id}/videos"))
    done = []
    for v in videos:
        if not v.get("end_time") or v.get("is_live") or v.get("status", "public") != "public":
            continue
        end = datetime.fromisoformat(v["end_time"].replace("Z", "+00:00"))
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        if time.time() - end.timestamp() >= cfg["grace_minutes"] * 60:
            done.append({**v, "_end": end, "_channel_id": channel_id})
    return sorted(done, key=lambda v: v["_end"])

def queue_vod(root, v, state="download"):
    d = root / f"vod_{v['id']}"
    if not d.exists():
        d.mkdir()
        write_meta(d, {"state": state, "id": str(v["id"]), "channel_id": v["_channel_id"], "title": v.get("title") or "Yayın",
                       "date": v["_end"].astimezone().strftime("%d.%m.%Y"),
                       "duration": v.get("duration") or 0, "uploaded": {}})
    return d

def require_space(folder, need):
    free = shutil.disk_usage(folder).free
    if free < need:
        raise RuntimeError(f"Disk yetersiz: {need / 1e9:.1f} GB gerekli, {free / 1e9:.1f} GB boş.")

def download_size(cfg, channel_id, meta):
    """İndirme + birleştirme için gereken tahmini yer."""
    try:
        import archive
        rate = archive.estimate(channel_id, meta["id"], cfg["quality"])[1]
    except Exception:
        rate = 8_000_000
    return int(rate * meta["duration"] / 8 * 2.1) + 1_000_000_000

def media_seconds(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    return float(r.stdout)

def download(d, cfg):
    meta = read_meta(d)
    part = d / "indiriliyor.part"
    # Liste yanıtında recording_url boş olabilir. Her denemede güncel adresi al.
    channel_id = meta.get("channel_id") or kick_json(f"https://kick.com/api/v2/channels/{cfg['channel']}")["id"]
    info = kick_json(f"https://web.kick.com/api/v1/channels/{channel_id}/videos/{meta['id']}")["data"]
    playlist = info.get("recording_url") or ""
    if not playlist.startswith("https://"):
        raise RuntimeError("Kick bu kayıt için oynatma adresi vermedi.")
    url = "hls://" + playlist
    part.unlink(missing_ok=True)
    require_space(d, download_size(cfg, channel_id, meta))
    log.info("VOD indiriliyor: %s", meta["title"])
    result = subprocess.run(STREAMLINK + ["--loglevel", "warning", "--force", "--stream-segment-attempts", "10",
                                 "--stream-timeout", "360", "--stream-segment-timeout", "30",
                                 "--stream-segment-threads", "4", "-o", str(part), url, cfg["quality"]])
    if result.returncode:
        raise RuntimeError(f"Streamlink indirme hatası ({result.returncode})")
    got = media_seconds(part)
    if got < meta["duration"] * 0.95:
        raise RuntimeError(f"VOD eksik indi: {got:.0f} / {meta['duration']:.0f} sn")
    part.replace(d / "ham_1.ts")
    meta["state"] = "ended"
    for key in ("error", "fails", "retry_at"):
        meta.pop(key, None)
    write_meta(d, meta)

def note_error(d, error):
    meta = read_meta(d)
    meta["error"] = str(error)[:300]
    write_meta(d, meta)

def try_download(d, cfg):
    """Hata olursa giderek uzayan aralıkla tekrar dener, diğer yayınları engellemez."""
    meta = read_meta(d)
    if time.time() < meta.get("retry_at", 0):
        return
    try:
        download(d, cfg)
    except Exception as e:
        log.exception("%s indirilemedi, sonra tekrar denenecek", d.name)
        meta = read_meta(d)
        meta["fails"] = meta.get("fails", 0) + 1
        meta["retry_at"] = time.time() + min(60 * 2 ** min(meta["fails"], 6), 3600)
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
        meta.update(state="queued", selected_channel=cfg["channel"], selected_privacy=cfg["privacy"])
        write_meta(d, meta)


def advance_queue(cfg, root):
    waiting = []
    for file in sorted(root.glob("*/meta.json")):
        meta = read_meta(file.parent)
        if meta["state"] in ("ended", "merged") or (meta["state"] == "download" and meta.get("fails", 0) < 3):
            return
        if meta["state"] == "queued" and meta.get("selected_channel") == cfg["channel"]:
            waiting.append((file.parent, meta))
    if waiting:
        d, meta = waiting[0]
        if meta["selected_privacy"] != cfg["privacy"]:
            log.warning("Sıra bekliyor. Seçim sırasındaki görünürlük: %s", meta["selected_privacy"])
            return
        meta["state"] = "download"
        write_meta(d, meta)


def vod_loop(cfg, root):
    while True:
        try:
            vods = finished_vods(cfg)
            seen = root / "izleme_basladi"
            if not seen.exists():  # ilk çalıştırmada eski arşivi yükleme
                for v in vods:
                    queue_vod(root, v, state="skipped")
                seen.touch()
            else:
                for v in vods:
                    queue_vod(root, v)
            advance_queue(cfg, root)
            for d in sorted(root.iterdir()):
                if not (d / "meta.json").exists():
                    continue
                meta = read_meta(d)
                if meta["state"] == "download" and meta.get("selected_channel", cfg["channel"]) == cfg["channel"]:
                    try_download(d, cfg)
        except Exception:
            log.exception("VOD kontrolünde hata, tekrar denenecek")
        time.sleep(cfg["poll_seconds"])

def upload_latest(cfg, root):
    vods = finished_vods(cfg)
    if not vods:
        sys.exit("Bitmiş VOD bulunamadı (kanalda VOD açık mı?).")
    d = queue_vod(root, vods[-1])
    meta = read_meta(d)
    if meta["state"] == "empty":
        sys.exit("Son yayından video çıkmadı.")
    if meta["state"] == "queued":
        sys.exit("Bu yayın zaten sırada. Otomatik izlemeyi başlatın.")
    if meta["state"] == "done":
        sys.exit("Son VOD zaten yüklenmiş.")
    if meta["state"] == "skipped":
        meta["state"] = "download"
        write_meta(d, meta)
    for attempt in range(1, 13):
        try:
            if read_meta(d)["state"] == "download":
                download(d, cfg)
            return process(d, cfg)
        except Exception as e:
            log.exception("Deneme %s/12 başarısız", attempt)
            note_error(d, e)
            if attempt == 12:
                sys.exit("Yüklenemedi. Sorunu giderip tekrar deneyin.")
            time.sleep(300)

# ---------- birleştirme ----------
def merge(d, part_hours):
    """Ham parçaları birleştirir ve YouTube sınırına göre böler (yeniden kodlama yok)."""
    raws = sorted(p for p in d.glob("ham_*.ts") if p.stat().st_size > 0)
    if not raws:
        return False
    for old in d.glob("video_*.mp4"):
        old.unlink()
    require_space(d, sum(p.stat().st_size for p in raws) + 500_000_000)
    lst = d / "liste.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in raws), encoding="utf-8")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "warning", "-y",
                    "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
                    "-f", "segment", "-segment_time", str(int(part_hours * 3600)),
                    "-segment_format_options", "movflags=+faststart",
                    "-reset_timestamps", "1", str(d / "video_%02d.mp4")], check=True)
    for p in raws:
        p.unlink()
    lst.unlink()
    return True

# ---------- bölüm numarası ve kapak ----------
def next_episode(cfg):
    """Sıradaki numarayı verir ve bolum.txt'yi bir artırır."""
    f = BASE / "bolum.txt"
    n = int(f.read_text().strip()) if f.exists() else cfg["first_episode"]
    f.write_text(str(n + 1))
    return n

def set_thumbnail(yt, video_id, cfg):
    from googleapiclient.http import MediaFileUpload
    image = BASE / cfg["thumbnail"]
    if not cfg["thumbnail"] or not image.exists():
        log.warning("Kapak bulunamadı, atlandı: %s", image)
        return
    try:
        yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(image))).execute()
        log.info("Kapak eklendi.")
    except Exception as e:  # kapak hatası videoyu tekrar yükletmesin
        log.warning("Kapak eklenemedi (kanal telefonla doğrulandı mı?): %s", e)

# ---------- yükleme ----------
def youtube_client():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if not creds.valid:
        creds.refresh(Request())
        TOKEN.write_text(creds.to_json())
    return build("youtube", "v3", credentials=creds)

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
    from googleapiclient.http import MediaIoBaseUpload
    with path.open("rb") as stream:
        media = MediaIoBaseUpload(stream, mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        return _upload_media(yt, media, path, title, cfg, description, session, on_update)


def _upload_media(yt, media, path, title, cfg, description, session, on_update):
    from googleapiclient.errors import HttpError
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
    req = new_request(saved)
    response, fails, restarts, shown, percent = None, 0, 0, -10, 0
    while response is None:
        error = None
        try:
            status, response = req.next_chunk()
            fails = 0
            if status:
                percent = int(status.progress() * 100)
                if percent >= shown + 10:
                    shown = percent
                    log.info("%s: %%%d", path.name, percent)
        except HttpError as e:
            code = e.resp.status
            if code in (404, 410) and req.resumable_uri and restarts < 2:
                log.warning("Yükleme oturumunun süresi dolmuş, baştan başlanıyor.")
                req, restarts, percent = new_request(), restarts + 1, 0
                continue
            if code != 429 and code < 500:
                raise
            error = e
        except network_errors() as e:
            error = e
        if on_update and response is None:
            on_update({"uri": req.resumable_uri, "size": size} if req.resumable_uri else None, percent)
        if error:
            fails += 1
            if fails > 100:  # en az 8 saatlik kesinti
                raise error
            log.warning("Bağlantı hatası, tekrar deneniyor (%s): %s", fails, error)
            time.sleep(min(2 ** min(fails, 9), 300))
    return response["id"]

def backup(videos, meta, target):
    if not target.is_dir():
        raise RuntimeError(f"Yedek klasörü bulunamadı (Drive açık mı?): {target}")
    for i, video in enumerate(videos, 1):
        copy = target / f"Bolum_{meta['episode']}_{meta['date']}_{i}.mp4"
        shutil.copyfile(video, copy)
        if copy.stat().st_size != video.stat().st_size:
            raise RuntimeError(f"Yedek eksik kopyalandı: {copy}")
        log.info("Yedeklendi: %s", copy)

def process(d, cfg, client=youtube_client):
    meta = read_meta(d)
    if "selected_channel" in meta:
        cfg = {**cfg, "channel": meta["selected_channel"], "privacy": meta["selected_privacy"]}
    if meta["state"] == "ended":
        if not merge(d, cfg["part_hours"]):
            meta["state"] = "empty"
            write_meta(d, meta)
            return
        meta["state"] = "merged"
        write_meta(d, meta)
    videos = sorted(d.glob("video_*.mp4"))
    if "episode" not in meta:  # tekrar denemede numara değişmesin
        meta["episode"] = next_episode(cfg)
        write_meta(d, meta)
    values = {"title": meta["title"], "date": meta["date"], "channel": cfg["channel"],
              "bolum": meta["episode"]}
    for i, video in enumerate(videos, 1):
        if video.name in meta["uploaded"]:
            continue
        suffix = f" (Kısım {i}/{len(videos)})" if len(videos) > 1 else ""
        def on_update(session, percent, name=video.name):
            if session:
                meta.setdefault("sessions", {})[name] = session
            meta["progress"] = {"name": name, "percent": percent}
            meta.pop("error", None)
            write_meta(d, meta)

        vid = upload_file(client(), video, clean_title(cfg["title"].format(**values), suffix), cfg,
                          cfg["description"].format(**values),
                          session=meta.get("sessions", {}).get(video.name), on_update=on_update)
        meta["uploaded"][video.name] = vid
        meta.get("sessions", {}).pop(video.name, None)
        meta.pop("progress", None)
        write_meta(d, meta)
        log.info("Yüklendi: https://youtu.be/%s", vid)
        set_thumbnail(client(), vid, cfg)
    if cfg["backup_dir"]:  # hata olursa dosya silinmez, sonra tekrar denenir
        meta["state"] = "backup"
        write_meta(d, meta)
        backup(videos, meta, Path(cfg["backup_dir"]))
    meta["state"] = "done"
    meta.pop("error", None)
    write_meta(d, meta)
    if not cfg["keep_files"]:
        for video in videos:
            video.unlink()

def upload_loop(cfg, root):
    while True:
        wait = 30
        for d in sorted(root.iterdir()):
            try:
                if (d / "meta.json").exists() and read_meta(d)["state"] in ("ended", "merged", "backup"):
                    process(d, cfg)
            except Exception as e:
                log.exception("%s işlenemedi, 5 dakika sonra tekrar denenecek", d.name)
                wait = 300
                try:
                    note_error(d, e)
                except Exception:
                    log.exception("Hata bilgisi yazılamadı")
        time.sleep(wait)

# ---------- giriş ----------
def auth():
    from google_auth_oauthlib.flow import InstalledAppFlow
    creds = InstalledAppFlow.from_client_secrets_file(str(SECRETS), SCOPES).run_local_server(port=0)
    TOKEN.write_text(creds.to_json())
    print("Tamam, token.json oluşturuldu.")

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(),
                                  logging.FileHandler(BASE / "kickyt.log", encoding="utf-8")])
    if sys.argv[1:] == ["auth"]:
        return auth()
    cfg = load_config()
    if not shutil.which("ffprobe"):
        sys.exit("ffprobe kurulu değil.")
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg kurulu değil.")
    if not TOKEN.exists():
        sys.exit("Önce YouTube ile giriş yap (panelden ya da: python kickyt.py auth).")
    root = BASE / cfg["data_dir"]
    root.mkdir(exist_ok=True)
    if sys.argv[1:] == ["son"]:
        return upload_latest(cfg, root)
    threading.Thread(target=upload_loop, args=(cfg, root), daemon=True).start()
    log.info("İzleniyor: kick.com/%s (boş disk: %.0f GB)", cfg["channel"], shutil.disk_usage(root).free / 1e9)
    (vod_loop if cfg["mode"] == "vod" else record_loop)(cfg, root)

if __name__ == "__main__":
    main()
