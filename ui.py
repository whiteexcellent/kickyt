#!/usr/bin/env python3
"""kickyt kontrol paneli: python ui.py (sadece bu bilgisayardan erişilir)."""
import shutil, base64, json, os, signal, subprocess, sys, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import kickyt
import archive
import automation
import desktop
import p2_ui
import overlay
import task_tools
import transfer
import chat_capture
import updater
import extras
import durable
import safe_logs, panel_data
from urllib.parse import parse_qs, urlsplit

TRAY = False

BASE = kickyt.BASE
PORT = 8766
jobs = {}  # "worker" (izleme veya son VOD), "auth"
lock = threading.Lock()

def running(name):
    return name in jobs and jobs[name].poll() is None

def token_problem():
    """Local readiness only. A valid refresh token can renew expired access."""
    try:
        token = kickyt.read_token()
    except FileNotFoundError:
        return "Önce YouTube ile giriş yapın."
    except (ValueError, OSError):
        return "YouTube bağlantı dosyası okunamadı. Yeniden giriş yapın."
    scopes = token.get("scopes") if isinstance(token, dict) else None
    if not isinstance(scopes, list) or not all(scope in scopes for scope in kickyt.SCOPES):
        return "YouTube işleme kontrolü için okuma ve yükleme izinleri gerekli. Yeniden giriş yapın."
    if not all(isinstance(token.get(key), str) and token[key]
               for key in ("refresh_token", "client_id", "client_secret")):
        return "YouTube oturumu yenilenemiyor. Yeniden giriş yapın."
    account = token.get("kickyt_account")
    if not isinstance(account, str) or not account.strip():
        return "YouTube kanal kimliği eksik. Hesabı doğrulamak için yeniden giriş yapın."
    if kickyt.SECRETS.is_file():
        try:
            installed = kickyt.read_client()["installed"]
            if installed["client_id"] != token["client_id"]:
                return "Google istemcisi değişti. YouTube ile yeniden giriş yapın."
        except (ValueError, KeyError, TypeError, OSError):
            return "Google istemci dosyası geçersiz. Dosyayı yeniden seçin."
    return ""


def require_login():
    if running("youtube_test"):
        raise ValueError("Gizli deneme sürüyor. Tamamlanmasını bekleyin.")
    if running("auth"):
        raise ValueError("YouTube giriş işleminin tamamlanmasını bekleyin.")
    issue = token_problem()
    if issue:
        raise ValueError(issue)


def start(name, args):
    if name in ("youtube_test", "worker"):
        require_login()
    if name == "youtube_test" and running("worker"):
        raise ValueError("Gizli deneme için izlemeyi durdurun.")
    elif name == "auth" and running("worker"):
        raise ValueError("YouTube hesabını değiştirmeden önce izlemeyi durdurun.")
    if running(name):
        return
    cfg = config()
    profiles = extras.channels(cfg) if name == "worker" else []
    # Return immediate feedback if a CLI process already owns this folder.
    # The subprocess takes its own lock before doing any work.
    with durable.worker_lock(BASE / cfg["data_dir"]):
        pass
    command = desktop.launch_command(worker=True)
    if name == "youtube_test":
        command = [sys.executable, "--youtube-check"] if getattr(sys, "frozen", False) else [sys.executable, str(BASE / "youtube_check.py")]
    path = BASE / f"{name}.out"
    path.write_bytes(b"")
    jobs[name] = subprocess.Popen(command + args,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                  env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED":"1"})
    if jobs[name].stdout is not None:
        threading.Thread(target=safe_logs.drain, args=(jobs[name].stdout, path), daemon=True).start()
    jobs[name].profiles = profiles


def stop(name):
    if not running(name):
        return
    p = jobs[name]
    if os.name == "nt":  # streamlink/ffmpeg alt süreçleri de kapansın
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        os.killpg(p.pid, signal.SIGTERM)
    p.wait(timeout=20)

def config():
    f = BASE / "config.json"
    return {**kickyt.DEFAULTS, **(json.loads(f.read_text(encoding="utf-8")) if f.exists() else {})}

def active_config(cfg):
    return automation.channel_config(cfg) if cfg["channel"] else cfg


def cover_path(cfg):
    image = BASE / cfg["thumbnail"]
    if image == BASE:
        return image
    if (image.parent != BASE or image.suffix.lower() not in (".jpg", ".jpeg", ".png")
            or image.is_symlink() or ":" in image.name):
        raise ValueError("Kapak, uygulama klasöründe bir JPG veya PNG olmalı.")
    return image


def panel_bytes():
    template = (desktop.ASSETS / "panel.html").read_text(encoding="utf-8")
    extra = (desktop.ASSETS / "p2.html").read_text(encoding="utf-8")
    template = template.replace("<!-- OVERLAY -->", (desktop.ASSETS / "overlay.html").read_text(encoding="utf-8"))
    template = template.replace("<!-- TASK_TOOLS -->", (desktop.ASSETS / "task_tools.html").read_text(encoding="utf-8"))
    template = template.replace("<!-- PLAYLIST_PICKER -->", (desktop.ASSETS / "playlist_picker.html").read_text(encoding="utf-8"))
    return template.replace("<!-- P2 -->", extra).encode()


def tail(path, n=60):
    if not path.exists():
        return ""
    with path.open("rb") as source:
        source.seek(max(0, source.seek(0, 2) - 65536))
        return "\n".join(source.read().decode("utf-8", errors="replace").splitlines()[-n:])

def upload_risks(cfg):
    profiles = extras.channels(cfg) if cfg.get("channel") else [cfg]
    profiles += list(getattr(jobs.get("worker"), "profiles", [])) if running("worker") else []
    return dict(public_uploads=any(c.get("privacy")=="public" for c in profiles),
                deletes_local=any(not c.get("keep_files") for c in profiles))


def guard_target(data, public=True):
    owner = kickyt.account_id()
    if not owner or data.get("expected_account") != owner:
        raise ValueError("YouTube hedefi değişti. Paneli yenileyip kanalı kontrol edin.")
    if public:
        cfg = config()
        risks = upload_risks(cfg)
        panel_data.page(BASE / cfg["data_dir"],1,risks)
        if risks["public_uploads"] and data.get("confirm_public") is not True:
            raise ValueError("Herkese açık yükleme için panelden açık onay gerekli.")


def state(page=1):
    cfg = config()
    active = active_config(cfg)
    counter = BASE / "bolum.txt"
    videos = []
    root = BASE / cfg["data_dir"]
    covers = automation.thumbnail_errors(root) if root.exists() else {}
    risks = upload_risks(cfg)
    try:
        rows, page, pages, total = panel_data.page(root, page, risks)
        queue_error = False
    except panel_data.sqlite3.DatabaseError:
        rows, page, pages, total = [], 1, 1, 0
        queue_error = True
    for d, m in rows:
        videos.append({"key": d.name, "channel": m.get("selected_channel", cfg["channel"]),
                       **{k: m.get(k) for k in ("title", "date", "state", "episode", "uploaded", "progress", "_revision", "in_flight", "expired_upload", "error")}})
        if m.get("error"):
            videos[-1]["error"] = safe_logs.clean(m["error"])
        if m.get("capture_chat"):
            videos[-1]["chat"] = chat_capture.status(d)
        videos[-1]["thumbnail_error"] = ", ".join(
            covers[vid] for vid in m.get("uploaded", {}).values() if vid in covers)
    image = cover_path(active)
    issue = token_problem()
    profiles = getattr(jobs.get("worker"), "profiles", []) if running("worker") else []
    risks.setdefault("critical_error", "")
    return {**risks, "youtube_account": "" if issue else kickyt.account_id(), "queue_error": queue_error, "page": page, "total_pages": pages, "total_videos":total,
            "upload_paused": transfer.upload_paused(root), "paused": transfer.paused(root), "update": updater.status(), "config": cfg, "active": active, "login": desktop.login_mode(), "tray": TRAY,
            "free": shutil.disk_usage(root if root.exists() else BASE).free,
            "next": int(counter.read_text()) if counter.exists() else cfg["first_episode"],
            "running": running("worker"), "auth_running": running("auth"),
            "secret": kickyt.SECRETS.exists(), "token": not issue, "token_issue": issue,
            "watching": [{"channel": profile["channel"], "privacy": profile["privacy"],
                          "mode": profile["mode"], "schedule": profile.get("schedule", "")}
                         for profile in profiles],
            "thumb": int(image.stat().st_mtime) if image.is_file() else 0,
            "single": running("worker") and jobs["worker"].args[-1] == "son", "videos": videos,
            "log": tail(BASE / "worker.out") or tail(BASE / "kickyt.log"),
            "testing": running("youtube_test"),
            "test_log": tail(BASE / "youtube_test.out", 3),
            "auth_log": tail(BASE / "auth.out", 8)}

def save(data):
    cfg = config()
    channel = str(data["channel"]).strip().rstrip("/").split("/")[-1]
    if not channel.replace("_", "").replace("-", "").isalnum():
        raise ValueError("Kanal adı geçersiz.")
    title = str(data["title"]).strip()
    try:
        title.format(bolum=1, date="", title="", channel=channel)
        str(data["description"]).format(date="", title="", channel="", bolum=1)
    except Exception:
        raise ValueError("Başlık/açıklamada sadece {bolum} {date} {title} {channel} kullanılabilir.")
    if not title or data["privacy"] not in ("private", "unlisted", "public") or data["mode"] not in ("vod", "record"):
        raise ValueError("Eksik veya geçersiz ayar.")
    cfg.update(channel=channel, title=title, description=str(data["description"]),
               privacy=data["privacy"], mode=data["mode"], keep_files=bool(data["keep_files"]), backup_dir=str(data["backup_dir"]).strip().strip('"'))
    if cfg["backup_dir"] and not os.path.isdir(cfg["backup_dir"]):
        raise ValueError("Yedek klasörü bulunamadı.")
    for key in ("capture_chat", "original_names", "adaptive_network", "video_encoder"):
        if key in data:
            cfg[key] = data[key]
    for key in ("min_free_gb", "max_storage_gb", "download_mbps", "upload_mbps"):
        if key in data:
            cfg[key] = float(data[key])
    if "playlist_id" in data:
        cfg["playlist_id"] = str(data["playlist_id"]).strip()
    if "max_downloads" in data:
        value = str(data["max_downloads"])
        if value not in ("1","2","3","4"):
            raise ValueError("Eş zamanlı indirme sayısı 1 ile 4 arasında olmalı.")
        cfg["max_downloads"] = int(value)
    if "archive_pages" in data:
        cfg["archive_pages"] = int(data["archive_pages"])
    if "manual_vods" in data:
        cfg["manual_vods"] = [v.strip() for v in data["manual_vods"].splitlines() if v.strip()]
    if "channel_settings" in data:
        cfg["channel_settings"] = json.loads(data["channel_settings"] or "{}")
    automation.validate_settings(cfg)
    extras.channels(cfg)
    cover_path(automation.channel_config(cfg))
    for profile in cfg.get("channel_settings", {}):
        cover_path(automation.channel_config(cfg, profile))
    next_episode = max(1, int(data["next"]))
    temp = BASE / "config.json.tmp"
    temp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temp.replace(BASE / "config.json")
    if str(data["next"]) != str(data.get("next_was")):  # sadece elle değiştirildiyse
        (BASE / "bolum.txt").write_text(str(next_episode))
    # Aktif yüklemeyi kesme. Yeni ayarlar bir sonraki başlatmada okunur.

def local_files(*, before=None, folder_name=None):
    root = (BASE / config()["data_dir"]).resolve()
    files = []
    if before is None and folder_name is None:
        rows = durable.snapshot(root, reverse=True, skip_history=True)
    else:
        rows, cursor = panel_data.file_batch(root, before, folder_name)
    for folder, m in rows:
        try:
            if folder.resolve().parent != root:
                continue
            for path in sorted(folder.iterdir()):
                if not (path.name == "indiriliyor.part" or path.match("ham_*.ts") or path.match("video_*.mp4") or path.match("klip_*.mp4") or path.match("sohbet_*.mp4") or path.name in m.get("retained_names", {}).values()):
                    continue
                if not path.is_file() or path.resolve().parent != folder:
                    continue
                size = path.stat().st_size
                files.append(dict(key=path.relative_to(root).as_posix(), name=path.name,
                                  title=m["title"], date=m["date"], size=size, state=m["state"], editable=task_tools.editable(m,path.name)))
        except (OSError, KeyError, ValueError):
            continue
    return files if before is None else {"files":files, "cursor":str(cursor) if cursor else ""}


def reveal(data):
    root = (BASE / config()["data_dir"]).resolve()
    key = data.get("key")
    if key is None:
        if not root.is_dir():
            raise ValueError("Kayıt klasörü henüz oluşmadı.")
        args = [str(root)]
    else:
        if not isinstance(key, str) or not any(f["key"] == key for f in local_files(folder_name=key.partition("/")[0])):
            raise ValueError("Dosya taşınmış veya silinmiş. Listeyi yenileyin.")
        args = ["/select,", str(root / key)]
    subprocess.Popen(["explorer.exe", *args])


def enqueue(data):
    cfg = active_config(config())
    require_login()
    if running("worker") and getattr(jobs["worker"], "profiles", [cfg])[0] != cfg:
        raise ValueError("Ayarlar değişti. Sıraya eklemeden önce izlemeyi yeniden başlatın.")
    if cfg["mode"] != "vod":
        raise ValueError("Önce VOD yöntemini seçip kaydedin.")
    if data.get("channel") != cfg["channel"] or data.get("privacy") != cfg["privacy"]:
        raise ValueError("Kanal veya görünürlük değişti. Seçimleri kontrol edin.")
    kickyt.select_vods(cfg, BASE / cfg["data_dir"], data.get("ids"))


def action(name, data):
    if (name in ("start","latest","queue","restart-expired") or
            name=="login" and data.get("mode")=="monitor" or
            name=="resume-monitor" and data.get("enabled") is True or
            name=="upload-pause" and data.get("paused") is False and kickyt.TOKEN.exists()):
        require_login()
        guard_target(data)
    if (name=="p2/clip" and data.get("private_upload") or
            name=="youtube-test" and data.get("mode")=="private") and kickyt.TOKEN.exists():
        guard_target(data, public=False)
    if name=="restart-expired":
        if data.get("confirm") is not True or any(running(n) for n in jobs):
            raise ValueError("İzlemeyi durdurun ve YouTube Studio kontrolünü onaylayın.")
        return kickyt.restart_expired(BASE / config()["data_dir"],data.get("key"),data.get("revision"))
    if name == "playlist-options":
        import playlist_picker
        require_login()
        return playlist_picker.options(data)
    if name in ("health", "upload-pause", "queue-backup", "queue-restore", "reconcile", "diagnostics"):
        root = BASE / config()["data_dir"]
        if name == "diagnostics":
            return panel_data.diagnostics(root, BASE)
        if name == "health":
            require_login()
            info = kickyt.youtube_health(playlist=active_config(config()).get("playlist_id"))
            return {"longUploadsStatus": info["longUploadsStatus"], "account": info["account"]}
        if name == "upload-pause":
            if type(data.get("paused")) is not bool:
                raise ValueError("Duraklatma tercihi geçersiz.")
            transfer.set_upload_paused(root, data["paused"])
            return {"ok":True}
        if any(running(n) for n in jobs) or extras._export_lock.locked():
            raise ValueError("Önce izlemeyi durdurup işlemlerin bitmesini bekleyin.")
        if name == "queue-restore":
            if data.get("confirm") is not True:
                raise ValueError("Kurtarma için onay verin.")
            with durable.worker_lock(root):
                durable.recover(root)
            return {"ok": True}
        if name == "queue-backup":
            with durable.worker_lock(root):
                if not durable.backup_queue(root):
                    raise ValueError("Yedeklenecek görev veritabanı bulunamadı.")
            return {"ok":True}
        require_login()
        return durable.reconcile(root, data.get("key"), data.get("video_id"), data.get("revision"))
    if name in ("task-history", "task-retry", "task-priority", "task-metrics", "task-eco"):
        if name == "task-retry" and (any(running(n) for n in jobs) or extras._export_lock.locked()):
            raise ValueError("Görevi onarmadan önce izlemeyi durdurup işlemlerin bitmesini bekleyin.")
        return task_tools.action(name, data, BASE / config()["data_dir"])
    if name in ("pause-downloads", "resume-monitor"):
        enabled = data.get("enabled")
        if type(enabled) is not bool:
            raise ValueError("Geçersiz tercih.")
        if name == "pause-downloads":
            transfer.set_paused(BASE / config()["data_dir"], enabled)
        else:
            updater.set_resume(enabled)
        return {"ok": True}
    if name == "prune-backups":
        status = updater.status()
        if data.get("confirm") is not True or any(running(n) for n in jobs) or extras._export_lock.locked() or status["busy"] or status["ready"] or not status["supported"]:
            raise ValueError("Yedek temizliği için onay ve boşta bir uygulama gerekli.")
        return {"ok": True, "removed": updater.prune_backups()}
    if name == "overlay":
        with transfer.awake():
            return overlay.action(data, config())
    if name == "update-check":
        updater.check()
        return {"ok": True}
    if name == "update-auto":
        if type(data.get("enabled")) is not bool:
            raise ValueError("Geçersiz güncelleme ayarı.")
        updater.set_auto(data["enabled"])
        return {"ok": True}
    if name == "youtube-test":
        if data.get("mode") == "verify":
            start("youtube_test", ["--verify"])
        elif data.get("mode") == "private" and data.get("confirm") is True:
            start("youtube_test", ["--upload-private"])
        else:
            raise ValueError("Gizli deneme onayı eksik.")
        return {"ok": True}
    if name in ("auth", "secret") and (running("worker") or running("auth") or running("youtube_test")):
        raise ValueError("Hesap değişikliği için izlemeyi durdurun ve giriş işleminin bitmesini bekleyin.")
    if name in ("start", "latest") and not config()["channel"]:
        raise ValueError("Önce Kick kanalını kaydedin.")
    if name == "p2/clip":
        with transfer.awake():
            return p2_ui.action("clip", data, config())
    if name.startswith("p2/"):
        return p2_ui.action(name[3:], data, config())
    if name == "login":
        if data["mode"] == "monitor":
            require_login()
            if not config()["channel"]:
                raise ValueError("Otomatik izleme için kanalı kaydedin.")
        desktop.set_login(data["mode"])
    elif name == "save":
        save(data)
    elif name == "reveal":
        reveal(data)
    elif name == "queue":
        if running("worker") and jobs["worker"].args[-1] == "son":
            raise ValueError("Tek seferlik işlem tamamlanınca tekrar deneyin.")
        enqueue(data)
        if not running("worker") and data.get("start") is True:
            start("worker", [])
    elif name == "start":
        start("worker", [])
    elif name == "latest":
        if running("worker"):
            raise ValueError("Önce otomatik izlemeyi durdur.")
        start("worker", ["son"])
    elif name == "stop":
        stop("worker")
    elif name == "auth":
        if not kickyt.SECRETS.exists():
            raise ValueError("Önce client_secret.json yükle.")
        start("auth", ["auth"])
    elif name == "thumb":
        raw = base64.b64decode(data["data"])
        if not (raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n") or len(raw) > 2_000_000:
            raise ValueError("Kapak JPG/PNG ve en fazla 2 MB olmalı.")
        cover_path(active_config(config())).write_bytes(raw)
    elif name == "secret":
        raw = base64.b64decode(data["data"])
        payload = json.loads(raw)
        installed = payload.get("installed") if isinstance(payload, dict) else None
        if not isinstance(installed, dict) or not all(installed.get(key) for key in ("client_id", "client_secret", "auth_uri", "token_uri")):
            raise ValueError("Bu 'Desktop app' türünde bir client_secret dosyası değil.")
        with durable.worker_lock(BASE / config()["data_dir"]):
            import local_vault
            local_vault.replace(kickyt.SECRETS, json.dumps(payload))
    else:
        raise ValueError("Bilinmeyen işlem.")

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, kind="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local(self):  # başka sitelerin panele erişmesini engeller
        return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def do_GET(self):
        path = self.path.split("?")[0]
        if not self.local():
            return self.send(403, {})
        if path == "/files":
            raw = parse_qs(urlsplit(self.path).query).get("before", [None])[0]
            if raw is not None:
                if not (raw.isascii() and raw.isdigit() and len(raw)<=19 and int(raw)<2**63):
                    return self.send(400, {"error":"Geçersiz dosya sayfası."})
                return self.send(200, local_files(before=int(raw)))
            return self.send(200, local_files())
        if path == "/archive":
            return self.send(200, archive.snapshot(active_config(config())))
        if path == "/":
            return self.send(200, panel_bytes(), "text/html; charset=utf-8")
        if path == "/state":
            raw = parse_qs(urlsplit(self.path).query).get("page", ["1"])[0]
            page = int(raw) if raw.isascii() and raw.isdigit() and len(raw)<=9 else 1
            try:
                return self.send(200, state(page))
            except panel_data.sqlite3.DatabaseError:
                return self.send(503, {"error":"Kuyruk okunamadı. İzlemeyi yeniden başlatıp kurtarmayı deneyin."})
        image = cover_path(active_config(config()))
        if path == "/thumb" and image.is_file():
            return self.send(200, image.read_bytes(), "image/jpeg")
        self.send(404, {})

    def do_POST(self):
        if not self.local() or self.headers.get("X-Kickyt") != "1":
            return self.send(403, {})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= 4_000_000:
                raise ValueError("Dosya çok büyük.")
            data = json.loads(self.rfile.read(size) or b"{}")
            name = self.path.strip("/")
            if name in ("p2/clip", "overlay"):
                result = action(name, data)
            else:
                with lock:
                    result = action(name, data)
            self.send(200, result or {"ok": True})
        except Exception as e:
            self.send(400, {"error": safe_logs.clean(e)})

def main():
    global PORT, TRAY
    if sys.argv[1:2] == ["--version"]:
        print(updater.VERSION)
        return
    if sys.argv[1:2] == ["--apply-update"]:
        return updater.apply_pending()
    if sys.argv[1:2] == ["--youtube-check"]:
        import youtube_check
        return youtube_check.main(sys.argv[2:])
    if sys.argv[1:2] == ["--worker"]:
        del sys.argv[1]
        return kickyt.main()
    if sys.argv[1:2] == ["--streamlink"]:
        from streamlink_cli.main import main as streamlink
        del sys.argv[1]
        return streamlink()
    if sys.argv[1:2] == ["--smoke-test"]:
        import pystray, curl_cffi, googleapiclient.discovery, google_auth_oauthlib.flow
        import windows_smoke
        windows_smoke.probe_ui(sys.modules[__name__])
        if not all(marker in panel_bytes() for marker in (b"p2mount", b"ownedLists")):
            raise RuntimeError("Panel eksik.")
        return

    if not desktop.acquire_panel(BASE):
        if "--background" not in sys.argv:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, "KickYT açık. Sistem tepsisinden paneli açın.", "KickYT", 64)
        return
    try:
        updater.startup()
    except RuntimeError as error:
        if os.name == "nt" and "--background" not in sys.argv:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(error), "KickYT", 16)
        raise SystemExit(str(error)) from error
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as exc:
        import errno
        if exc.errno != errno.EADDRINUSE:
            raise
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        PORT = server.server_port
    url = f"http://127.0.0.1:{PORT}"
    print(f"Panel: {url}  (kapatmak için Ctrl+C)")
    background = "--background" in sys.argv
    TRAY = os.name == "nt" and "--no-browser" not in sys.argv
    if "--monitor" in sys.argv and not token_problem() and config()["channel"]:
        try:
            guard_target({"expected_account":kickyt.account_id()})
        except ValueError:
            background = False
        else:
            start("worker", [])
    if not background and "--no-browser" not in sys.argv:
        webbrowser.open(url)

    def toggle():
        with lock:
            if running("worker"):
                stop("worker")
            else:
                try:
                    action("start", {"expected_account":kickyt.account_id()})
                except ValueError:
                    webbrowser.open(url)

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        if TRAY:
            try:
                desktop.run_tray(url, lambda: running("worker"), toggle, threading.Event())
                return
            except Exception as exc:
                TRAY = False
                print(f"Sistem tepsisi başlatılamadı: {exc}")
                webbrowser.open(url)
        thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        overlay.cancel()
        server.server_close()
        with lock:
            if not any(running(name) for name in jobs) and not extras._export_lock.locked():
                updater.on_idle_exit()
            stop("worker")
            stop("auth")
            stop("youtube_test")


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    sys.exit(main())
