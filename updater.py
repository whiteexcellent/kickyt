"""Default-on packaged Windows updates, applied only after the panel exits idle."""
from dataclasses import dataclass
import atexit
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
import zipfile

import program_recovery as recovery
from version import VERSION

BASE = Path(sys.executable).resolve().parent
API = "https://api.github.com/repos/whiteexcellent/kickyt/releases/latest"
WEB = "https://github.com/whiteexcellent/kickyt/releases"
ASSET = "KickYT-windows-x64.zip"
BUNDLE = "KickYT-provenance.sigstore.json"
WORKFLOW = "https://github.com/whiteexcellent/kickyt/.github/workflows/windows.yml"
MAX_ZIP = 512 * 1024**2
MAX_TREE = 1536 * 1024**2
_guard = threading.Lock()
_busy = False
_pending = None
_message = ""
_handed_off = False
_cancelled = False


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    size: int
    digest: str


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", value):
        raise ValueError("Geçersiz sürüm.")
    return tuple(map(int, value.split(".")))


def _release(info, installed=None):
    tag = info.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("Sürüm etiketi geçersiz.")
    if (info.get("draft") is not False or info.get("prerelease") is not False
            or info.get("html_url") != WEB + "/tag/" + tag):
        raise ValueError("Kararlı sürüm doğrulanamadı.")
    if _version(tag[1:]) <= _version(installed or VERSION):
        return None
    [item] = [a for a in info["assets"] if a.get("name") == ASSET]
    url = f"{WEB}/download/{tag}/{ASSET}"
    if (item.get("browser_download_url") != url or item.get("state") != "uploaded"
            or type(item.get("size")) is not int or not 0 < item["size"] <= MAX_ZIP
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", item.get("digest") or "")):
        raise ValueError("GitHub paket özeti doğrulanamadı.")
    return Release(tag[1:], url, item["size"], item["digest"][7:])


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        addr = urlsplit(newurl)
        if (req.full_url != getattr(self, "asset", None) or addr.scheme != "https"
                or addr.netloc != "release-assets.githubusercontent.com"):
            raise ValueError("Beklenmeyen GitHub yönlendirmesi.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    redirect = _Redirect()
    if url != API:
        redirect.asset = url
    return build_opener(redirect).open(Request(url, headers={"User-Agent": f"KickYT/{VERSION}"}), timeout=30)


def _latest(installed=None):
    with _open(API) as response:
        raw = response.read(1024**2 + 1)
        if response.status != 200 or len(raw) > 1024**2:
            raise ValueError("Sürüm bilgisi alınamadı.")
    return _release(json.loads(raw), installed)


def _verify(path, release):
    if path.is_symlink() or path.stat().st_size != release.size:
        raise ValueError("Paket boyutu uyuşmuyor.")
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != release.digest:
            raise ValueError("Paket özeti uyuşmuyor.")


def _verifier():
    # Read the pinned production trust store directly, never from the user's cache.
    from importlib.resources import files, as_file
    from sigstore.models import TrustedRoot
    from sigstore.verify import Verifier
    if getattr(sys, "frozen", False):
        root = Path(sys._MEIPASS) / "sigstore-production.json"
        return Verifier(trusted_root=TrustedRoot.from_file(str(root)))
    root = files("sigstore._store").joinpath("https%3A%2F%2Ftuf-repo-cdn.sigstore.dev", "trusted_root.json")
    with as_file(root) as path:
        return Verifier(trusted_root=TrustedRoot.from_file(str(path)))


def _statement(raw, release):
    from sigstore.models import Bundle
    from sigstore.verify import policy
    identities = [
        policy.Identity(identity=WORKFLOW + "@" + ref, issuer="https://token.actions.githubusercontent.com")
        for ref in ("refs/heads/main", "refs/tags/v" + release.version)
    ]
    content_type, payload = _verifier().verify_dsse(Bundle.from_json(raw), policy.AnyOf(identities))
    if content_type != "application/vnd.in-toto+json":
        raise ValueError("Beklenmeyen imza türü.")
    return json.loads(payload)


def _verify_bundle(raw, release, installer=None):
    """Bind the published version and ZIP to one GitHub Actions signature."""
    _version(release.version)
    if not 0 < len(raw) <= 1024**2:
        raise ValueError("İmza dosyası boyutu geçersiz.")
    statement = _statement(raw, release)
    if (statement.get("_type") != "https://in-toto.io/Statement/v1"
            or statement.get("predicateType") != "https://slsa.dev/provenance/v1"):
        raise ValueError("Paket kaynağı doğrulanamadı.")
    expected = {ASSET: release.digest, "KickYT.version": hashlib.sha256(release.version.encode("ascii")).hexdigest()}
    if installer is not None:
        expected["KickYT-Setup-x64.exe"] = recovery.digest(installer)
    for name, digest in expected.items():
        matches = [item["digest"]["sha256"] for item in statement["subject"] if item["name"] == name]
        if matches != [digest]:
            raise ValueError("İmzalanan sürüm veya paket özeti farklı.")


def _authenticate(release):
    with _open(f"{WEB}/download/v{release.version}/{BUNDLE}") as response:
        if response.status != 200:
            raise ValueError("Sürüm imzası indirilemedi.")
        _verify_bundle(response.read(1024**2 + 1), release)


def _download(path, release):
    _authenticate(release)
    if shutil.disk_usage(path.parent).free < release.size + 512 * 1024**2:
        raise ValueError("Güncelleme için yeterli alan yok.")
    total = 0
    with _open(release.url) as source, path.open("xb") as out:
        if source.status != 200:
            raise ValueError("Paket indirilemedi.")
        while chunk := source.read(512 * 1024):
            total += len(chunk)
            if total > release.size:
                raise ValueError("Paket çok büyük.")
            out.write(chunk)
    _verify(path, release)


def _extract(path, parent):
    """Validate names before writing into an empty, private staging directory."""
    with zipfile.ZipFile(path) as z:
        entries = z.infolist()
        total = sum(entry.file_size for entry in entries)
        if (len(entries) > 30000 or total > MAX_TREE
                or shutil.disk_usage(parent).free < total * 2 + 256 * 1024**2):
            raise ValueError("Güncelleme boyutu veya disk alanı uygun değil.")
        seen = set()
        for entry in entries:
            name = entry.filename
            parts = name.rstrip("/").split("/")
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if (entry.orig_filename != name or name.casefold() in seen
                    or mode not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or not (name in ("KickYT/", "KickYT/KickYT.exe") or name.startswith("KickYT/_internal/"))
                    or any(not part or part.endswith((" ", ".")) or re.search(r'[\\:*?"<>|\x00-\x1f]', part)
                           or re.fullmatch(r"(?:CON|AUX|NUL|PRN|COM[1-9]|LPT[1-9])(?:\..*)?", part, re.I)
                           for part in parts)):
                raise ValueError("Güvensiz güncelleme yolu.")
            seen.add(name.casefold())
        root = parent / "KickYT"
        root.mkdir()
        for entry in entries:
            dest = parent.joinpath(*entry.filename.split("/"))
            if entry.is_dir():
                dest.mkdir(exist_ok=True, parents=True)
                continue
            dest.parent.mkdir(exist_ok=True, parents=True)
            with z.open(entry) as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out, 512 * 1024)
        if not (root / "KickYT.exe").is_file() or not (root / "_internal/panel.html").is_file():
            raise ValueError("Paket içeriği eksik.")
        return root


def _supported():
    return os.name == "nt" and getattr(sys, "frozen", False) and Path(sys.executable).name == "KickYT.exe"


def _automatic():
    return _supported() and not (BASE / ".disable-automatic-updates").exists()


def set_resume(enabled):
    """This preference is separate from login autostart and never enabled by default."""
    if not _supported() or type(enabled) is not bool:
        raise ValueError("İzlemeyi yeniden başlatma seçimi geçersiz.")
    flag = BASE / ".resume-monitor-after-update"
    if enabled:
        if not os.path.lexists(flag):
            flag.touch(exist_ok=False)
        recovery._guard(flag)
    else:
        flag.unlink(missing_ok=True)


def _resume(base):
    flag = base / ".resume-monitor-after-update"
    try:
        recovery._guard(flag)
        return True
    except (OSError, RuntimeError):
        return False


def _backups():
    found = []
    if not _supported():
        return found
    for folder in BASE.glob(recovery.PREFIX + "*"):
        try:
            recovery._guard(folder, True)
            record = recovery._read(folder / recovery.RECEIPT)
            if folder.name == record["backup"]:
                found.append((record["created"], folder, record))
        except (OSError, ValueError, RuntimeError):
            continue
    return sorted(found, reverse=True)


def _intact(folder, record):
    try:
        recovery._guard(folder, True)
        return ({p.name for p in folder.iterdir()} == {
                    "_internal", "KickYT.exe", recovery.HELPER, recovery.RECEIPT}
                and recovery._read(folder / recovery.RECEIPT) == record
                and recovery.digest(folder / "KickYT.exe") == record["old"]
                and recovery.digest(folder / recovery.HELPER) == record["helper"]
                and recovery.tree(folder / "_internal") == record["old_lib"])
    except (OSError, ValueError, RuntimeError):
        return False


def prune_backups():
    """Manual only. Skip unrecognized, altered, linked, active or incomplete folders."""
    import durable
    global _message
    if not _supported():
        raise ValueError("Yedek temizliği Windows paketi içindir.")
    with _guard, durable.worker_lock(_root(BASE)):
        if _busy or _pending or os.path.lexists(BASE / recovery.JOURNAL):
            raise RuntimeError("Güncelleme tamamlanmadan yedek silinemez.")
        kept = False
        removed = 0
        root = _root(BASE)
        for _, folder, record in _backups():
            if root.is_relative_to(folder.resolve()) or not _intact(folder, record):
                continue
            if not kept:
                kept = True
                continue
            # Never recursively remove unknown files at the backup root.
            shutil.rmtree(folder / "_internal")
            for name in ("KickYT.exe", recovery.HELPER, recovery.RECEIPT):
                (folder / name).unlink()
            folder.rmdir()
            removed += 1
        _message = f"{removed} eski program yedeği temizlendi. Son sağlam yedek korundu."
        return removed


def status():
    with _guard:
        return dict(supported=_supported(), version=VERSION, automatic=_automatic(),
                    busy=_busy, ready=_pending is not None, message=_message,
                    resume_monitor=_supported() and _resume(BASE), backups=len(_backups()))


def _clear_stage(stage):
    """Limit cleanup to this updater's own temporary program files."""
    if (stage.parent != BASE or not re.fullmatch(r"\.kickyt-update-[a-z0-9_]{8}", stage.name)
            or stage.is_symlink() or stage.is_junction()):
        return
    owner = stage / ".kickyt-owned"
    try:
        if owner.is_symlink() or owner.read_text(encoding="ascii") != stage.name:
            return
        if _root(BASE).is_relative_to(stage.resolve()):
            return
        (stage / ASSET).unlink(missing_ok=True)
        child = stage / "KickYT"
        if child.is_dir() and not child.is_symlink() and not child.is_junction():
            # Windows keeps the helper executable locked until it exits.
            (child / "KickYT.exe").unlink(missing_ok=True)
            lib = child / "_internal"
            if lib.is_dir() and not lib.is_symlink() and not lib.is_junction():
                shutil.rmtree(lib)
            child.rmdir()
        owner.unlink()
        stage.rmdir()
    except (OSError, ValueError, TypeError, RuntimeError):
        pass


def _discard(stage):
    if not _handed_off:
        _clear_stage(stage)


def _check():
    global _message, _busy, _pending
    stage = None
    try:
        release = _latest()
        if release is None:
            text = "Kararlı sürüm güncel."
        else:
            stage = Path(tempfile.mkdtemp(prefix=".kickyt-update-", dir=BASE))
            (stage / ".kickyt-owned").write_text(stage.name, encoding="ascii")
            atexit.register(_discard, stage)
            package = stage / ASSET
            _download(package, release)
            with _guard:
                if not _cancelled:
                    _pending = (package, release)
            text = f"{release.version} doğrulandı. Boştayken uygulamadan çıkınca kurulur."
    except Exception as exc:
        if stage:
            _clear_stage(stage)
        text = f"Güncelleme doğrulanamadı ({type(exc).__name__}). Mevcut sürüm korunuyor."
    finally:
        with _guard:
            _message = "Kurulum iptal edildi." if _cancelled else text
            _busy = False


def check():
    global _message, _busy, _cancelled
    if not _supported():
        raise ValueError("Otomatik güncelleme Windows EXE paketi içindir.")
    with _guard:
        if _busy or _pending:
            return
        _cancelled = False
        _busy = True
        _message = "GitHub sürümü denetleniyor…"
    threading.Thread(target=_check, daemon=True).start()


def set_auto(enabled):
    global _cancelled, _message, _pending
    if not _supported() or type(enabled) is not bool:
        raise ValueError("Windows güncelleme tercihi geçersiz.")
    flag = BASE / ".disable-automatic-updates"
    if enabled:
        flag.unlink(missing_ok=True)
        check()
    else:
        flag.touch(exist_ok=True)
        with _guard:
            _cancelled = True
            _message = "Otomatik güncelleme kapatıldı. Bekleyen kurulum iptal edildi."
            pending, _pending = _pending, None
        if pending:
            _clear_stage(pending[0].parent)


def startup():
    if _supported():
        if os.path.lexists(BASE / recovery.JOURNAL):
            raise RuntimeError("Yarım kalan güncelleme var. Windows oturumunu yeniden açın.")
        for stage in BASE.glob(".kickyt-update-*"):
            _clear_stage(stage)
    if _automatic():
        check()


def _root(base):
    import kickyt
    config = base / "config.json"
    cfg = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    root = (base / cfg.get("data_dir", kickyt.DEFAULTS["data_dir"])).resolve()
    if root.is_relative_to((base / "_internal").resolve()) or root == (base / "KickYT.exe").resolve():
        raise ValueError("Kayıt klasörü program kitaplıklarının içinde olamaz.")
    return root


def _env():
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def _run(base, arg):
    return subprocess.run([str(base / "KickYT.exe"), arg], cwd=base, env=_env(), check=True, timeout=90,
                          capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()


def _smoke(base, version):
    if _run(base, "--version") != version.encode("ascii"):
        raise RuntimeError("Paket sürümü uyuşmuyor.")
    _run(base, "--smoke-test")


def on_idle_exit():
    """Caller has checked UI, exports, auth and worker state. Never interrupt a transfer."""
    import durable
    global _handed_off
    if not _supported() or not _pending:
        return False
    package, release = _pending
    try:
        with durable.worker_lock(_root(BASE)):
            _verify(package, release)
            candidate = _extract(package, package.parent)
            _smoke(candidate, release.version)
            subprocess.Popen([str(candidate / "KickYT.exe"), "--apply-update", str(os.getpid()), VERSION,
                              release.digest], cwd=candidate, env=_env(),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _handed_off = True
            return True
    except Exception:
        return False


def _snapshot_data(base, previous):
    """Called under the worker lock. Keep user data separate from prunable program backups."""
    import durable
    root = _root(base)
    db = durable.backup_queue(root)
    if db is None and (root / durable.DATABASE).exists():
        raise RuntimeError("Görev veritabanı yedeklenemedi.")
    settings = ("config.json", "youtube-wait.json", "bolum.txt",
                ".disable-automatic-updates", ".resume-monitor-after-update")
    sources = [(base / name, name) for name in settings if os.path.lexists(base / name)]
    # Transfer flags belong to the configured data directory, which may be on
    # a different disk. Preserve their presence without copying auth files.
    for name in (".uploads-paused", ".downloads-paused", ".eco-mode"):
        if os.path.lexists(root / name):
            sources.append((root / name, name))
    if db is not None:
        sources.append((db, durable.DATABASE))
    if not sources:
        return
    with tempfile.TemporaryDirectory(prefix=".kickyt-snapshot-", dir=base) as tmp:
        directory = Path(tmp)
        data = directory / "snapshot"
        data.mkdir()
        recorded = {}
        for path, name in sources:
            recovery.copy_sync(path, data / name)
            recorded[name] = recovery.digest(path)
            if recovery.digest(data / name) != recorded[name]:
                raise RuntimeError("Güncelleme öncesi yedek doğrulanamadı.")
        manifest = {"version": previous, "files": recorded}
        recovery._write(data / "snapshot.json", manifest)
        if json.loads((data / "snapshot.json").read_bytes()) != manifest:
            raise RuntimeError("Yedek dosya listesi doğrulanamadı.")
        if any(recovery.digest(path) != recorded[name] for path, name in sources):
            raise RuntimeError("Yedekleme sırasında ayarlar değişti. Güncellemeyi tekrar deneyin.")
        target = base / (".kickyt-data-" + directory.name.split(".kickyt-snapshot-")[1])
        data.rename(target)
        return target


def _install(base, candidate, previous):
    """Copy just bundled program files. Keep the previous executable and runtime together."""
    if (_version(previous) >= _version(VERSION) or
            _run(base, "--version") != previous.encode("ascii")):
        raise ValueError("Kurulu sürüm değişti.")
    old_lib = base / "_internal"
    exe = base / "KickYT.exe"
    if old_lib.is_symlink() or old_lib.is_junction() or exe.is_symlink() or not old_lib.is_dir() or not exe.is_file():
        raise ValueError("Kurulum yolu geçersiz.")
    if os.path.lexists(base / recovery.JOURNAL):
        raise RuntimeError("Yarım kalan güncelleme kurtarılmalı.")
    _snapshot_data(base, previous)
    backup = Path(tempfile.mkdtemp(prefix=recovery.PREFIX, dir=base))
    with tempfile.TemporaryDirectory(prefix=".kickyt-new-", dir=base) as temp:
        incoming = Path(temp)
        shutil.copytree(candidate / "_internal", incoming / "_internal")
        recovery.copy_sync(candidate / exe.name, incoming / exe.name)
        recovery.prepare(base, incoming, backup)
        try:
            old_lib.rename(backup / "_internal")
            (incoming / "_internal").rename(old_lib)
            (incoming / exe.name).replace(exe)
            _smoke(base, VERSION)
            recovery.finish(backup, True)
        except BaseException:
            if (base / recovery.JOURNAL).exists():
                recovery.restore(base, backup)
            raise
    return backup


def _wait(pid):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 87
    try:
        return kernel.WaitForSingleObject(wintypes.HANDLE(handle), 60000) == 0
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def _restart(base, restored=False):
    args = [str(base / "KickYT.exe"), "--background"]
    if not restored and _resume(base):
        args.append("--monitor")
    subprocess.Popen(args, cwd=base, env=_env(),
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def apply_pending():
    """Only a staged packaged helper may install itself, under the original worker lock."""
    import durable
    if (not _supported() or len(sys.argv) != 5 or BASE.name != "KickYT"
            or not re.fullmatch(r"\.kickyt-update-[a-z0-9_]{8}", BASE.parent.name)):
        return 1
    base = BASE.parent.parent
    try:
        if not _wait(int(sys.argv[2])):
            return 1
        with durable.worker_lock(_root(base)):
            release = _latest(sys.argv[3])
            if not release or release.version != VERSION or release.digest != sys.argv[4]:
                return 1
            if _version(sys.argv[3]) >= _version(VERSION):
                return 1
            package = BASE.parent / ASSET
            _verify(package, release)
            _authenticate(release)
            with tempfile.TemporaryDirectory(dir=BASE.parent) as tmp:
                candidate = _extract(package, Path(tmp))
                try:
                    _install(base, candidate, sys.argv[3])
                except Exception:
                    # Launch only a verified restored installation.
                    _smoke(base, sys.argv[3])
                    _restart(base, restored=True)
                    return 1
            package.unlink(missing_ok=True)
        _restart(base)
        return 0
    except Exception:
        return 1
