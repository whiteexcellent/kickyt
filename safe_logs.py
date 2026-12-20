"""Bound desktop worker logs and strip OAuth and signed media URLs."""
import logging
from logging.handlers import RotatingFileHandler
import re

def clean(value):
    text = re.sub(r"https?://[^\s<>'\"]+\?[^\s<>'\"]+", "[gizli adres]", str(value), flags=re.I)
    text = re.sub(r'(?i)\bbearer\s+\S+', 'Bearer ***', text)
    return re.sub(r"""(?i)(\b(?:access_token|refresh_token|client_secret|upload_id|authorization|code)\b['"]?\s*[:=]\s*['"]?)[^'"&\s,}]+""",r"\1***",text)

class SafeFormatter(logging.Formatter):
    def format(self, record):
        return clean(super().format(record))

def handler(path):
    return RotatingFileHandler(path, maxBytes=2*1024**2, backupCount=3, encoding='utf-8')

def redact_handlers():
    for sink in logging.getLogger().handlers:
        sink.setFormatter(SafeFormatter("%(asctime)s %(levelname)s %(message)s"))

def drain(pipe, path):
    sink = handler(path)
    sink.setFormatter(SafeFormatter("%(message)s"))
    try:
        with pipe:
            while line := pipe.readline(16384):
                if not isinstance(line, bytes):
                    break
                sink.handle(logging.LogRecord("worker",logging.INFO,"",0,line.decode("utf8","replace").rstrip(),(),None))
    finally:
        sink.close()
