"""Bound desktop worker logs and strip OAuth and signed media URLs."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import time

MAX_RECORD = 16384
RETENTION = 14 * 86400


def clean(value):
    text = re.sub(r"https?://[^\s<>'\"]+\?[^\s<>'\"]+", "[gizli adres]", str(value), flags=re.I)
    text = re.sub(r'(?i)\bbearer\s+\S+', 'Bearer ***', text)
    return re.sub(r"""(?i)(\b(?:access_token|refresh_token|client_secret|upload_id|authorization|code)\b['"]?\s*[:=]\s*['"]?)[^'"&\s,}]+""",r"\1***",text)


class SafeFormatter(logging.Formatter):
    def format(self, record):
        return clean(super().format(record)[:MAX_RECORD])


def _expire(path):
    now = time.time()
    for index in range(4):
        candidate = path if not index else path.with_name(f"{path.name}.{index}")
        try:
            info = candidate.lstat()
            if (now - info.st_mtime > RETENTION and info.st_nlink == 1
                    and not candidate.is_symlink() and candidate.is_file()):
                candidate.unlink()
        except OSError:
            # Another reader or a concurrent rotation must not stop the worker.
            pass


def handler(path):
    _expire(Path(path))
    sink = RotatingFileHandler(path, maxBytes=2*1024**2, backupCount=3, encoding='utf-8')
    sink.setFormatter(SafeFormatter("%(message)s"))
    return sink


def redact_handlers():
    for sink in logging.getLogger().handlers:
        sink.setFormatter(SafeFormatter("%(asctime)s %(levelname)s %(message)s"))


def drain(pipe, path):
    sink = handler(path)
    try:
        with pipe:
            while line := pipe.readline(MAX_RECORD):
                if not isinstance(line, bytes):
                    break
                sink.handle(logging.LogRecord("worker",logging.INFO,"",0,line.decode("utf8","replace").rstrip(),(),None))
                # A continuation can contain the tail of a URL or credential without its key.
                while len(line) == MAX_RECORD and not line.endswith(b"\n"):
                    line = pipe.readline(MAX_RECORD)
    finally:
        sink.close()
