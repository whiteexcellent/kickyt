"""Bounded, durable YouTube API backoff shared by all worker threads."""
from datetime import datetime, time as clock, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import math
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_lock = threading.RLock()


class Deferred(RuntimeError):
    safe_rejection = True

    def __init__(self, message, until):
        super().__init__(message)
        self.until = until


def _reset(now):
    try:
        zone = ZoneInfo("America/Los_Angeles")
    except ZoneInfoNotFoundError:
        # Windows without tzdata. 08:00 UTC is never earlier than midnight PT.
        zone = timezone(timedelta(hours=-8))
    today = datetime.fromtimestamp(now, zone).date()
    return datetime.combine(today + timedelta(days=1), clock(), tzinfo=zone).timestamp()


def _header(resp, now):
    value = str(resp.get("retry-after") or resp.get("Retry-After") or "").strip()
    try:
        if value.isdigit():
            return now + min(7 * 86400, int(value))
        return min(now + 7 * 86400, parsedate_to_datetime(value).timestamp())
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def _reason(error):
    try:
        return json.loads(error.content)["error"]["errors"][0]["reason"]
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return ""


def check(base):
    with _lock:
        try:
            data = json.loads((base / "youtube-wait.json").read_text(encoding="utf-8"))
            until = float(data["until"])
            if math.isfinite(until) and time.time() < until:
                raise Deferred("YouTube kotası veya istek sınırı nedeniyle bekleniyor. "
                               + time.strftime("%d.%m.%Y %H:%M", time.localtime(until)), until)
        except (FileNotFoundError, ValueError, KeyError, TypeError, OverflowError):
            pass


def defer(base, error):
    """Return a sanitized retry decision, or None for non-quota failures."""
    if isinstance(error, Deferred):
        return error
    resp = getattr(error, "resp", None)
    if resp is None or not hasattr(resp, "get"):
        return None
    code = getattr(resp, "status", 0)
    now = time.time()
    reason = _reason(error)
    after = _header(resp, now)
    if reason in ("quotaExceeded", "dailyLimitExceeded", "dailyLimitExceededUnreg"):
        until = max(after, _reset(now))
    elif reason == "uploadLimitExceeded":
        until = max(after, now + 86400)
    elif code == 429 or reason in ("rateLimitExceeded", "userRateLimitExceeded"):
        until = after if after > now else now + 120
    elif code in (403, 500, 502, 503, 504) and after > now:
        until = after
    else:
        return None
    with _lock:
        try:
            check(base)
        except Deferred as prior:
            if prior.until >= until:
                return prior
        marker = base / "youtube-wait.json"
        tmp = marker.with_suffix(".tmp")
        tmp.write_text(json.dumps({"until": until}), encoding="utf-8")
        tmp.replace(marker)
        return Deferred("YouTube kotası veya istek sınırı nedeniyle bekleniyor. "
                        + time.strftime("%d.%m.%Y %H:%M", time.localtime(until)), until)
