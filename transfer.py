"""Process-independent VOD pause, per-stream pacing and thread-scoped sleep guard."""
from contextlib import contextmanager
from contextvars import ContextVar
import logging
import math
import os
import time

_MIB = 1024 * 1024
_QUANTUM = _MIB // 4  # YouTube resumable upload alignment
_MAX_CHUNK = 8 * _MIB
_PAUSE = ".downloads-paused"
_UPLOAD_PAUSE = ".uploads-paused"
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 1
log = logging.getLogger("kickyt")


def validate(cfg):
    if type(cfg.get("max_downloads", 1)) is not int or not 1 <= cfg.get("max_downloads", 1) <= 4:
        raise ValueError("Eşzamanlı indirme sayısı 1 ile 4 arasında olmalı.")
    for key in ("download_mbps", "upload_mbps"):
        value = cfg.get(key, 0)
        if type(value) not in (float, int) or not (value == 0 or 0.25 <= value <= 10000):
            raise ValueError("Hız sınırı 0 veya 0,25 ile 10.000 Mbit/sn arasında olmalı.")
    if type(cfg.get("adaptive_network", True)) is not bool:
        raise ValueError("Uyarlanabilir ağ tercihi geçersiz.")


def _rate(cfg, key):
    validate(cfg)
    return int(cfg.get(key, 0) * 125000)


def upload_paused(root):
    return paused(root, _UPLOAD_PAUSE)


def set_upload_paused(root, enabled):
    set_paused(root, enabled, _UPLOAD_PAUSE)


def paused(root, marker_name=_PAUSE):
    try:
        (root / marker_name).lstat()
        return True
    except FileNotFoundError:
        return False


def set_paused(root, enabled, marker_name=_PAUSE):
    if type(enabled) is not bool:
        raise ValueError("Duraklatma tercihi geçersiz.")
    marker = root / marker_name
    if enabled:
        root.mkdir(parents=True, exist_ok=True)
        try:
            with marker.open("xb"):
                pass
        except FileExistsError:
            if not marker.is_file() or marker.is_symlink():
                raise ValueError("Geçersiz duraklatma dosyası.")
    else:
        marker.unlink(missing_ok=True)


def _execution_state(flags):
    if os.name != "nt":
        return 0
    import ctypes
    api = ctypes.windll.kernel32.SetThreadExecutionState
    api.argtypes = [ctypes.c_uint32]
    api.restype = ctypes.c_uint32
    state = api(flags)
    if not state:
        log.warning("Windows uyku engeli değiştirilemedi.")
    return state


@contextmanager
def awake():
    """Prevent idle system sleep on this thread alone without forcing the display on."""
    previous = _execution_state(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
    try:
        yield
    finally:
        if previous:
            _execution_state(previous | _ES_CONTINUOUS)


class _Pacer:
    def __init__(self, rate):
        self.rate = rate
        self.until = None

    def charge(self, size):
        if not self.rate or not size:
            return
        now = time.monotonic()
        # No stockpiling credits during long network stalls or pauses.
        elapsed = size / self.rate
        base = now if self.until is None else max(self.until, now - min(.01, elapsed))
        self.until = base + elapsed
        if self.until > now:
            time.sleep(self.until - now)


class _UploadStream:
    def __init__(self, source, rate):
        self.source = source
        self.pacer = _Pacer(rate)

    def seek(self, *args):
        return self.source.seek(*args)

    def tell(self):
        return self.source.tell()

    def read(self, n=-1):
        data = self.source.read(n)
        self.pacer.charge(len(data))
        return data


def upload_stream(source, cfg):
    rate = _rate(cfg, "upload_mbps")
    return _UploadStream(source, rate) if rate else source


def _aligned(rate):
    # Aim at about 4s per request. The last chunk may end before this boundary.
    return max(_QUANTUM, min(_MAX_CHUNK, int(rate * 4 // _QUANTUM) * _QUANTUM))


def chunk_size(cfg):
    rate = _rate(cfg, "upload_mbps")
    return _aligned(rate) if rate else _MAX_CHUNK


def upload_media(source, cfg):
    from googleapiclient.http import MediaIoBaseUpload

    class AdaptiveUpload(MediaIoBaseUpload):
        replayable = False

        def has_stream(self):
            # Google stream slices cannot be rewound by AuthorizedHttp on 401.
            # getbytes uses our paced source and buffers at most one 8 MiB chunk.
            return not self.replayable

        def chunksize(self):
            return self.current

        def observe(self, elapsed, count):
            # Only adjust after a confirmed successful request. Never change a
            # request length between a Content-Range header and its stream.
            if self.adaptive and elapsed > 0 and count > 0:
                target = _aligned(count / elapsed)
                self.current = min(self.ceiling, self.current * 2, target)

    item = AdaptiveUpload(upload_stream(source, cfg), mimetype="video/mp4",
                          chunksize=chunk_size(cfg), resumable=True)
    item.adaptive = cfg.get("adaptive_network", True)
    item.current = item.ceiling = chunk_size(cfg)
    return item


def next_chunk(request):
    from google_auth_httplib2 import AuthorizedHttp
    if isinstance(getattr(request, "http", None), AuthorizedHttp):
        request.resumable.replayable = True
    before = request.resumable_progress
    start = time.monotonic()
    with awake():
        status, response = request.next_chunk()
    observe = getattr(request.resumable, "observe", None)
    if observe is not None and status is not None:
        observe(time.monotonic() - start, request.resumable_progress - before)
    return status, response


class Receiver:
    """Single ordered HLS stream. Keep the connection hot and bound each response."""
    def __init__(self, root, cfg):
        self.root = root
        self.pacer = _Pacer(_rate(cfg, "download_mbps"))
        self.adaptive = cfg.get("adaptive_network", True)
        self.speed = 0
        self.session = None
        self.last_check = -1

    def wait(self):
        while paused(self.root):
            time.sleep(.35)

    def pause_requested(self):
        now = time.monotonic()
        if now < self.last_check + .25:
            return False
        self.last_check = now
        return paused(self.root)

    def timeout(self, limit):
        budget = 90
        if self.adaptive and self.speed:
            budget = max(45, min(600, math.ceil(20 + limit * 1.5 / self.speed)))
        if self.pacer.rate:
            budget = max(budget, 90 + math.ceil(limit / self.pacer.rate))
        return budget

    def observe(self, count, elapsed):
        if self.adaptive and count >= 65536 and elapsed > 0:
            measured = count / elapsed
            self.speed = measured if not self.speed else self.speed * .75 + measured * .25

    def fetch(self, requests, url, **kwargs):
        if self.session is None:
            self.session = requests.Session()
        return self.session.get(url, discard_cookies=True, **kwargs)


receiver = ContextVar("kickyt_receiver", default=None)


@contextmanager
def receiving(root, cfg):
    control = Receiver(root, cfg)
    token = receiver.set(control)
    try:
        yield control
    finally:
        receiver.reset(token)
        if control.session is not None:
            control.session.close()
