"""Offline Windows release gates. Package tests run from a clean temporary folder."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import stat
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile

ASSET = "KickYT-windows-x64.zip"
REQUIRED = {"KickYT.exe", "_internal/panel.html", "_internal/playlist_picker.html", "_internal/p2.html", "_internal/overlay.html",
            "_internal/sigstore-production.json", "_internal/task_tools.html", "_internal/KickYT-Recovery.exe",
            "_internal/tools/ffmpeg.exe", "_internal/tools/ffprobe.exe",
            "_internal/tools/FFmpeg-LICENSE.txt", "_internal/tools/FFmpeg-SOURCE.txt",
            "_internal/tools/SHA256SUMS.txt"}


def require_tag(tag, version):
    if not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", tag) or tag != "v" + version:
        raise ValueError("Sürüm etiketi version.py ile eşleşen vX.Y.Z biçiminde olmalı.")


def prerequisites():
    import sysconfig
    if sysconfig.get_platform() != "win-amd64" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Windows x64 ve Python 3.12 gerekli.")


def _check_tools(folder):
    expected = (folder / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines()
    if len(expected) != 2:
        raise ValueError("FFmpeg özet listesi eksik.")
    for tool, entry in zip(("ffmpeg", "ffprobe"), expected):
        path = folder / (tool + ".exe")
        with path.open("rb") as stream:
            if entry != hashlib.file_digest(stream, "sha256").hexdigest() + "  " + path.name:
                raise ValueError("Paket içindeki medya aracı değişti.")
        if Path(shutil.which(tool) or ".").resolve() != path.resolve():
            raise RuntimeError("Paket dışındaki medya aracı seçildi.")
        subprocess.run([tool, "-version"], timeout=20, check=True, stdout=subprocess.DEVNULL)
    for flag, key in (("-encoders", "libx264"), ("-filters", "subtitles"), ("-filters", "ass")):
        result = subprocess.check_output(["ffmpeg", "-hide_banner", flag], timeout=20)
        if key.encode() not in result.split():
            raise RuntimeError("FFmpeg bileşeni eksik: " + key)


def probe_ui(ui):
    """Exercise bundled discovery data and the actual HTTP handler in a clean install."""
    if getattr(sys, "frozen", False):
        import updater
        updater._verifier()
        _check_tools(Path(sys._MEIPASS) / "tools")
    from google.auth.credentials import AnonymousCredentials
    from googleapiclient.discovery import build
    api = build("youtube", "v3", credentials=AnonymousCredentials(), static_discovery=True)
    try:
        api.videos().list(part="status", id="local")
        api.channels().list(part="status", mine=True)
        api.playlists().list(part="snippet", mine=True)
        api.playlistItems().list(part="id", playlistId="local")
        api.playlistItems().insert(part="snippet", body={})
        api.videos().insert(part="snippet,status", body={})
        api.thumbnails().set(videoId="local")
    finally:
        api.close()
    old_port = ui.PORT
    with ui.ThreadingHTTPServer(("127.0.0.1", 0), ui.Handler) as server:
        ui.PORT = server.server_port
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            for path in ("/", "/state"):
                connection = http.client.HTTPConnection("127.0.0.1", ui.PORT, timeout=8)
                try:
                    connection.request("GET", path)
                    response = connection.getresponse()
                    body = response.read()
                    if response.status != 200:
                        raise RuntimeError("Panel HTTP hatası: " + path)
                    if path == "/":
                        if any(marker not in body for marker in (b"p2mount", b"overlayForm")):
                            raise RuntimeError("Paketlenmiş panel bileşeni eksik.")
                    else:
                        state = json.loads(body)
                        if state["running"] or state["auth_running"]:
                            raise RuntimeError("Test sırasında beklenmedik işlem.")
                finally:
                    connection.close()
        finally:
            server.shutdown()
            worker.join(timeout=5)
            ui.PORT = old_port


def bundle(source, output):
    """Only ship the pristine PyInstaller runtime, not local logs, jobs or config."""
    files = {}
    for path in source.rglob("*"):
        attrs = path.lstat()
        rel = path.relative_to(source).as_posix()
        if path.is_symlink() or getattr(attrs, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Bağlantı paketlenemez: " + rel)
        if path.is_dir():
            continue
        if not path.is_file() or (rel != "KickYT.exe" and not rel.startswith("_internal/")):
            raise ValueError("Paket kökünde beklenmeyen dosya: " + rel)
        if path.name.lower() in {"token.json", "client_secret.json", "kickyt.sqlite3", "covers.sqlite3"}:
            raise ValueError("Özel uygulama verisi paketlenemez.")
        files[rel] = path
    if not REQUIRED.issubset(files):
        raise ValueError("Paket dosyaları eksik.")
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, path in sorted(files.items()):
            archive.write(path, "KickYT/" + name)


def package(dist):
    import updater
    output = dist / ASSET
    checksum = dist / (ASSET + ".sha256")
    if output.exists() or checksum.exists():
        raise FileExistsError("Eski ZIP ve özet dosyasını taşıyın.")
    with tempfile.TemporaryDirectory(prefix="KickYT QA ", dir=dist) as folder:
        temp = Path(folder)
        archive = temp / ASSET
        bundle(dist / "KickYT", archive)
        if archive.stat().st_size > updater.MAX_ZIP:
            raise ValueError("Güncelleme boyutu aşıldı.")
        app = updater._extract(archive, temp) / "KickYT.exe"
        env = os.environ.copy()
        if os.name == "nt":
            env["PATH"] = os.path.join(os.environ["SystemRoot"], "System32")
        version = subprocess.check_output([str(app), "--version"], cwd=temp, timeout=45, env=env)
        if version.strip() != updater.VERSION.encode("ascii"):
            raise RuntimeError("EXE sürümü uyuşmuyor.")
        for command in ("--self-test", "--recover"):
            subprocess.run([str(app.parent / "_internal/KickYT-Recovery.exe"), command],
                           cwd=temp, env=env, timeout=90, check=True)
        for args in (["--smoke-test"], ["--streamlink", "--version"]):
            subprocess.run([str(app), *args], cwd=temp, env=env, timeout=90, check=True)
        # An empty install must never start an upload. Ensure worker dispatch
        # reaches the configuration check instead of spawning a second UI.
        result = subprocess.run([str(app), "--worker"], cwd=temp, env=env, timeout=45, capture_output=True)
        if result.returncode == 0 or b"config.json" not in result.stdout + result.stderr:
            raise RuntimeError("Worker ayar kontrolü başarısız.")
        with archive.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        archive.rename(output)
        with checksum.open("x", encoding="ascii", newline="\n") as f:
            f.write(f"{digest}  {ASSET}\n")
        print(f"SHA-256 {digest}  {ASSET}")


if __name__ == "__main__":
    if sys.argv[1:] == ["tag"]:
        from version import VERSION
        require_tag(os.environ["GITHUB_REF_NAME"], VERSION)
    elif sys.argv[1:] == ["prerequisites"]:
        prerequisites()
    elif sys.argv[1:] == ["package"]:
        package(Path("dist").resolve())
    else:
        raise SystemExit("Usage: windows_smoke.py tag | prerequisites | package")
