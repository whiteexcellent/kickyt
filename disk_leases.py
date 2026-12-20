"""Shared admission for concurrent transfers in the single locked worker."""
from contextlib import contextmanager
from threading import RLock

import automation

_lock = RLock()
_active = {}


def _growing(folder):
    files = [folder / "indiriliyor.part", *folder.glob("ham_*.ts"),
             *folder.glob("video_*.mp4"), *(folder / ".remux").glob("video_*.mp4")]
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except FileNotFoundError:
            pass
    return total


def check(folder, need, cfg):
    # Bytes already materialized reduce free space and must not count twice.
    with _lock:
        held = sum(max(0, target - _growing(other))
                   for other, target in _active.items() if other != folder)
        automation.require_space(folder, need + held, cfg)


@contextmanager
def reserve(folder, need, cfg):
    with _lock:
        if folder in _active:
            raise RuntimeError("Görevin disk alanı zaten ayrılmış.")
        check(folder, need, cfg)
        _active[folder] = _growing(folder) + need
    try:
        yield
    finally:
        with _lock:
            _active.pop(folder, None)
