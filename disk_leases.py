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
        held = 0
        floor = cfg.get("min_free_gb", 1)
        quota = cfg.get("max_storage_gb", 0)
        for other, (target, reserve_floor, limit) in _active.items():
            if other != folder:
                held += max(0, target - _growing(other))
                # A concurrent task may have a more restrictive disk budget.
                floor = max(floor, reserve_floor)
                if limit:
                    quota = min(quota or limit, limit)
        automation.require_space(folder, need + held, dict(cfg, min_free_gb=floor, max_storage_gb=quota))
        if folder in _active:
            # Keep a rolling buffer for live streams after the initial estimate is spent.
            target, floor, quota = _active[folder]
            _active[folder] = (max(target, _growing(folder) + need), floor, quota)


@contextmanager
def reserve(folder, need, cfg):
    with _lock:
        if folder in _active:
            raise RuntimeError("Görevin disk alanı zaten ayrılmış.")
        check(folder, need, cfg)
        _active[folder] = (_growing(folder) + need, cfg.get("min_free_gb", 1), cfg.get("max_storage_gb", 0))
    try:
        yield
    finally:
        with _lock:
            _active.pop(folder, None)
