#!/usr/bin/env python3
"""kickyt kontrol paneli: python ui.py (sadece bu bilgisayardan erişilir)."""
import atexit, base64, json, os, signal, subprocess, sys, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import kickyt
import archive

BASE = kickyt.BASE
PORT = 8766
jobs = {}  # "worker" (izleme veya son VOD), "auth"
lock = threading.Lock()

def running(name):
    return name in jobs and jobs[name].poll() is None

def start(name, args):
    if running(name):
        return
    with open(BASE / f"{name}.out", "w", encoding="utf-8") as out:
        jobs[name] = subprocess.Popen([sys.executable, str(BASE / "kickyt.py"), *args],
                                      stdout=out, stderr=out, start_new_session=True,
                                      env={**os.environ, "PYTHONIOENCODING": "utf-8"})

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

def tail(path, n=60):
    if not path.exists():
        return ""
    return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])

def state():
    cfg = config()
    counter = BASE / "bolum.txt"
    videos = []
    root = BASE / cfg["data_dir"]
    if root.exists():
        for d in sorted(root.iterdir(), reverse=True):
            if (d / "meta.json").exists():
                m = kickyt.read_meta(d)
                if m["state"] != "skipped":
                    videos.append({k: m.get(k) for k in ("title", "date", "state", "episode", "uploaded", "progress", "error")})
    image = BASE / cfg["thumbnail"]
    return {"config": cfg,
            "next": int(counter.read_text()) if counter.exists() else cfg["first_episode"],
            "running": running("worker"), "auth_running": running("auth"),
            "secret": kickyt.SECRETS.exists(), "token": kickyt.TOKEN.exists(),
            "thumb": int(image.stat().st_mtime) if image.is_file() else 0,
            "single": running("worker") and jobs["worker"].args[-1] == "son", "videos": videos,
            "log": tail(BASE / "worker.out") or tail(BASE / "kickyt.log"),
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
    (BASE / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    if str(data["next"]) != str(data.get("next_was")):  # sadece elle değiştirildiyse
        (BASE / "bolum.txt").write_text(str(max(1, int(data["next"]))))
    # Aktif yüklemeyi kesme. Yeni ayarlar bir sonraki başlatmada okunur.

def local_files():
    root = (BASE / config()["data_dir"]).resolve()
    files = []
    for meta in sorted(root.glob("*/meta.json"), reverse=True):
        try:
            if meta.resolve().parent.parent != root:
                continue
            m = kickyt.read_meta(meta.parent)
            for path in sorted(meta.parent.iterdir()):
                if not (path.name == "indiriliyor.part" or path.match("ham_*.ts") or path.match("video_*.mp4")):
                    continue
                if not path.is_file() or path.resolve().parent != meta.parent:
                    continue
                with path.open("rb") as f:
                    size = f.seek(0, 2)
                files.append(dict(key=path.relative_to(root).as_posix(), name=path.name,
                                  title=m["title"], date=m["date"], size=size, state=m["state"]))
        except (OSError, KeyError, ValueError):
            continue
    return files


def reveal(data):
    root = (BASE / config()["data_dir"]).resolve()
    key = data.get("key")
    if key is None:
        if not root.is_dir():
            raise ValueError("Kayıt klasörü henüz oluşmadı.")
        args = [str(root)]
    else:
        if not any(f["key"] == key for f in local_files()):
            raise ValueError("Dosya taşınmış veya silinmiş. Listeyi yenileyin.")
        args = ["/select,", str(root / key)]
    subprocess.Popen(["explorer.exe", *args])


def enqueue(data):
    cfg = config()
    if not kickyt.TOKEN.exists():
        raise ValueError("Önce YouTube ile giriş yapın.")
    if cfg["mode"] != "vod":
        raise ValueError("Önce VOD yöntemini seçip kaydedin.")
    if data.get("channel") != cfg["channel"] or data.get("privacy") != cfg["privacy"]:
        raise ValueError("Kanal veya görünürlük değişti. Seçimleri kontrol edin.")
    kickyt.select_vods(cfg, BASE / cfg["data_dir"], data.get("ids"))


def action(name, data):
    if name in ("start", "latest") and not config()["channel"]:
        raise ValueError("Önce Kick kanalını kaydedin.")
    if name == "save":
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
        (BASE / config()["thumbnail"]).write_bytes(raw)
    elif name == "secret":
        raw = base64.b64decode(data["data"])
        if "installed" not in json.loads(raw):
            raise ValueError("Bu 'Desktop app' türünde bir client_secret dosyası değil.")
        kickyt.SECRETS.write_bytes(raw)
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
            return self.send(200, local_files())
        if path == "/archive":
            return self.send(200, archive.snapshot(config()))
        if path == "/":
            return self.send(200, (BASE / "panel.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/state":
            return self.send(200, state())
        image = BASE / config()["thumbnail"]
        if path == "/thumb" and image.is_file():
            return self.send(200, image.read_bytes(), "image/jpeg")
        self.send(404, {})

    def do_POST(self):
        if not self.local() or self.headers.get("X-Kickyt") != "1":
            return self.send(403, {})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if size > 4_000_000:
                raise ValueError("Dosya çok büyük.")
            data = json.loads(self.rfile.read(size) or b"{}")
            with lock:
                action(self.path.strip("/"), data)
            self.send(200, {"ok": True})
        except Exception as e:
            self.send(400, {"error": str(e)})

if __name__ == "__main__":
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as exc:
        import errno
        if exc.errno != errno.EADDRINUSE:
            raise
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        PORT = server.server_port
    atexit.register(stop, "worker")
    print(f"Panel: http://127.0.0.1:{PORT}  (kapatmak için Ctrl+C)")
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
