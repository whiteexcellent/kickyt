"""Standalone recovery helper. In particular this never imports the app runtime."""
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

import durable

HELPER = "KickYT-Recovery.exe"
JOURNAL = ".kickyt-update.pending"
RECEIPT = ".kickyt-verified.json"
PREFIX = ".kickyt-backup-"
BACKUP = re.compile(r"\.kickyt-backup-[a-z0-9_]{8}")
_RUN_ONCE = r"Software\Microsoft\Windows\CurrentVersion\RunOnce"


def _guard(path, folder=False):
    info = path.lstat()
    if ((not stat.S_ISDIR(info.st_mode) if folder else not stat.S_ISREG(info.st_mode))
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not folder and info.st_nlink != 1)):
        raise RuntimeError("Güncelleme yolu güvenli değil.")


def digest(path):
    _guard(path)
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def tree(root):
    """Include every file, name and empty directory. Never recurse through junctions."""
    _guard(root, True)
    h = hashlib.sha256()
    def walk(d):
        for item in sorted(d.iterdir(), key=lambda p: p.name):
            folder = item.is_dir()
            _guard(item, folder)
            h.update(item.relative_to(root).as_posix().encode("utf8") + b"\0")
            if folder:
                h.update(b"dir\0")
                walk(item)
            else:
                h.update(digest(item).encode() + b"\0")
    walk(root)
    return h.hexdigest()


def copy_sync(source, target):
    _guard(source)
    with source.open("rb") as src, target.open("xb") as dst:
        while chunk := src.read(1024 * 1024):
            dst.write(chunk)
        dst.flush()
        os.fsync(dst.fileno())


def _write(path, record):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        out.write(json.dumps(record, sort_keys=True).encode())
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(path)


def _registration(backup, enable):
    if sys.platform != "win32":
        return
    import winreg
    name = "!KickYT-" + hashlib.sha256(str(backup).encode()).hexdigest()[:24]
    command = subprocess.list2cmdline([str(backup / HELPER), "--recover"])
    if len(command) > 259:
        raise ValueError("Güncelleme için daha kısa bir kurulum yolu gerekli.")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_ONCE, 0,
                            winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
        if enable:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)
        else:
            with suppress(FileNotFoundError):
                if winreg.QueryValueEx(key, name)[0] == command:
                    winreg.DeleteValue(key, name)
        winreg.FlushKey(key)


def prepare(base, incoming, backup):
    """Persist the transaction and external fallback before the first rename."""
    if os.path.lexists(base / JOURNAL):
        raise RuntimeError("Yarım kalan güncelleme var.")
    copy_sync(base / "KickYT.exe", backup / "KickYT.exe")
    copy_sync(incoming / "_internal" / HELPER, backup / HELPER)
    record = dict(backup=backup.name, created=time.time_ns(),
                  old=digest(backup / "KickYT.exe"), old_lib=tree(base / "_internal"),
                  new=digest(incoming / "KickYT.exe"), new_lib=tree(incoming / "_internal"),
                  helper=digest(backup / HELPER))
    _registration(backup, True)
    try:
        _write(base / JOURNAL, record)
    except BaseException:
        _registration(backup, False)
        raise


def _read(path):
    _guard(path)
    if path.stat().st_size > 4096:
        raise ValueError("Güncelleme bilgisi beklenenden büyük.")
    record = json.loads(path.read_bytes())
    if (not isinstance(record, dict) or not BACKUP.fullmatch(str(record.get("backup")))
            or type(record.get("created")) is not int or record["created"] <= 0
            or any(not re.fullmatch("[a-f0-9]{64}", str(record.get(k)))
                   for k in ("old", "old_lib", "new", "new_lib", "helper"))):
        raise ValueError("Güncelleme kaydı geçersiz.")
    return record


def finish(backup, committed, *, disarm=True):
    # Rename is the transaction's commit point. A missing journal never authorizes rollback.
    name = RECEIPT if committed else ".kickyt-rolled-back.json"
    (backup.parent / JOURNAL).rename(backup / name)
    if disarm:
        with suppress(OSError):
            _registration(backup, False)


def restore(base, expected, *, disarm=True):
    """Caller holds the worker lock. Replaying after another power loss is safe."""
    record = _read(base / JOURNAL)
    backup = base / record["backup"]
    _guard(backup, True)
    if (backup != expected or digest(backup / HELPER) != record["helper"]
            or digest(backup / "KickYT.exe") != record["old"]):
        raise RuntimeError("Kurtarma kopyası doğrulanamadı.")
    exe, lib = base / "KickYT.exe", base / "_internal"
    saved = backup / "_internal"
    if os.path.lexists(saved):
        if tree(saved) != record["old_lib"]:
            raise RuntimeError("Kurtarma kitaplıkları doğrulanamadı.")
        if os.path.lexists(lib):
            _guard(lib, True)
            # Preserve the interrupted candidate, including any unexpected files.
            quarantine = Path(tempfile.mkdtemp(dir=backup, prefix="interrupted-"))
            lib.rename(quarantine / "_internal")
        saved.rename(lib)
    if tree(lib) != record["old_lib"]:
        raise RuntimeError("Önceki çalışma ortamı korunamadı.")
    if not os.path.lexists(exe) or digest(exe) != record["old"]:
        if os.path.lexists(exe):
            quarantine = Path(tempfile.mkdtemp(dir=backup, prefix="interrupted-"))
            exe.rename(quarantine / "KickYT.exe")
        with tempfile.TemporaryDirectory(dir=backup) as temp:
            prepared = Path(temp) / "KickYT.exe"
            copy_sync(backup / exe.name, prepared)
            if digest(prepared) != record["old"]:
                raise RuntimeError("Kurtarılan uygulama özeti geçersiz.")
            prepared.rename(exe)
    finish(backup, False, disarm=disarm)


def _recover(backup):
    base = backup.parent
    if not BACKUP.fullmatch(backup.name) or not (base / JOURNAL).exists():
        return
    _guard(backup, True)
    cfg = base / "config.json"
    settings = json.loads(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}
    root = (base / settings.get("data_dir", "kayitlar")).resolve()
    if root.is_relative_to(backup.resolve()) or root.is_relative_to((base / "_internal").resolve()):
        raise ValueError("Kayıt klasörü kurtarma alanında olamaz.")
    with durable.worker_lock(root):
        restore(base, backup)


def _self_test():
    """Exercise the frozen helper without touching the registry or a real install."""
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        backup = Path(tempfile.mkdtemp(prefix=PREFIX, dir=base))
        (backup / "_internal").mkdir()
        (backup / "_internal" / "sample").write_bytes(b"old runtime")
        (backup / "KickYT.exe").write_bytes(b"old application")
        (backup / HELPER).write_bytes(b"recovery")
        (base / "KickYT.exe").write_bytes(b"interrupted")
        _write(base / JOURNAL, dict(backup=backup.name, created=time.time_ns(),
                                    old=digest(backup / "KickYT.exe"), old_lib=tree(backup / "_internal"),
                                    new=digest(base / "KickYT.exe"), new_lib="0"*64,
                                    helper=digest(backup / HELPER)))
        with durable.worker_lock(base / "kayitlar"):
            restore(base, backup, disarm=False)
        if ((base / "_internal/sample").read_bytes() != b"old runtime"
                or (base / "KickYT.exe").read_bytes() != b"old application"
                or (base / JOURNAL).exists()):
            raise RuntimeError("Kurtarma testi başarısız.")


def main():
    if sys.argv[1:] == ["--self-test"]:
        _self_test()
        return 0
    exe = Path(sys.executable).resolve()
    if (not getattr(sys, "frozen", False) or exe.name != HELPER
            or sys.argv[1:] not in ([], ["--recover"])):
        return 1
    try:
        for attempt in range(15):
            try:
                _recover(exe.parent)
                return 0
            except PermissionError:
                # A simultaneous login startup may still be releasing DLLs.
                if attempt == 14:
                    raise
                time.sleep(2)
    except Exception:
        print("Kurtarma tamamlanamadı. KickYT işlemlerini kapatıp bu aracı tekrar çalıştırın.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
