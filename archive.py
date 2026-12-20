"""Read-only Kick archive and duration-based VOD progress."""
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import kickyt
import panel_data
import automation

lock = threading.Lock()
cache = {}


def bitrate(master, quality):
    variants = {}
    for line in master.splitlines():
        if not line.startswith("#EXT-X-STREAM-INF:"):
            continue
        attrs = dict(re.findall(r'([\w-]+)="?([^",]+)', line.split(":", 1)[1]))
        rate = int(attrs.get("AVERAGE-BANDWIDTH") or attrs["BANDWIDTH"])
        name = attrs.get("VIDEO") or attrs["RESOLUTION"].split("x")[-1] + "p"
        variants[name] = rate
    if quality in ("best", "worst"):
        quality = (max if quality == "best" else min)(variants, key=variants.get)
    for name, rate in variants.items():
        if name == quality or name == quality + "30":
            return name, rate
    raise ValueError("Kalite bulunamadı")


@lru_cache(maxsize=512)
def estimate(channel_id, video_id, quality):
    from curl_cffi import requests
    info = kickyt.kick_json(f"https://web.kick.com/api/v1/channels/{channel_id}/videos/{video_id}")["data"]
    url = info["recording_url"]
    if not url or not url.startswith("https://"):
        raise ValueError("Oynatma adresi yok")
    response = requests.get(url, impersonate="chrome", timeout=20)
    response.raise_for_status()
    return bitrate(response.text, quality)


def load(cfg, entry):
    try:
        videos = kickyt.finished_vods({**cfg, "grace_minutes": 0})
        rows = [dict(id=str(v["id"]), title=v.get("title") or "Yayın",
                     date=v["_end"].astimezone().strftime("%d.%m.%Y %H:%M"),
                     seconds=int(v.get("duration") or 0), pending=True)
                for v in reversed(videos)]
        with lock:
            entry.update(rows=rows, error=None)
        def resolve(row):
            try:
                quality, rate = estimate(videos[0]["_channel_id"], row["id"], cfg["quality"])
                with lock:
                    row.update(quality=quality, size=round(rate * row["seconds"] / 8) or None)
            except Exception:
                pass
            finally:
                with lock:
                    row["pending"] = False
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(resolve, rows))
    except Exception:
        with lock:
            entry["error"] = "Kick arşivi alınamadı. Bir dakika sonra tekrar denenecek."
    finally:
        with lock:
            entry.update(loading=False, expires=time.monotonic() + (60 if entry.get("error") else 300))


def probe(path, duration):
    size = path.stat().st_size
    return _probe(path, duration, size, path.stat().st_mtime_ns)


@lru_cache(maxsize=64)
def _probe(path, duration, size, mtime):
    result = {"bytes": size, "percent": None}
    if size and duration:
        try:
            output = subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "csv=p=0", str(path)], timeout=4, stderr=subprocess.DEVNULL)
            seconds = float(output)
            if seconds >= 0:
                result.update(elapsed=int(seconds), percent=min(99.9, int(seconds * 1000 / duration) / 10))
        except (ValueError, subprocess.SubprocessError, OSError):
            pass
    return result


def snapshot(cfg):
    if not cfg["channel"]:
        return dict(channel="", loading=False, error=None, rows=[], local={})
    cfg = automation.channel_config(cfg)
    key = (cfg["channel"], cfg["quality"], cfg.get("archive_pages", 20),
           tuple(map(str, cfg.get("manual_vods", []))))
    with lock:
        for old in list(cache):
            if not cache[old].get("loading") and time.monotonic() >= cache[old]["expires"]:
                del cache[old]
        entry = cache.setdefault(key, {"rows": [], "expires": 0})
        if not entry.get("loading") and time.monotonic() >= entry["expires"]:
            entry["loading"] = True
            threading.Thread(target=load, args=(cfg, entry), daemon=True).start()
        result = dict(channel=key[0], loading=entry["loading"], error=entry.get("error"),
                      rows=[r.copy() for r in entry["rows"]])
    local = {}
    for folder, m in panel_data.archive_jobs(kickyt.BASE / cfg["data_dir"], result["rows"]):
        if not folder.name.startswith("vod_"):
            continue
        try:
            if m.get("selected_channel", key[0]).lower() != key[0]:
                continue
            item = dict(state=m["state"], title=m["title"], seconds=m.get("duration"), date=m["date"])
            if item["state"] == "download":
                part = folder / "indiriliyor.part"
                if part.exists():
                    item.update(probe(part, item["seconds"]))
            local[str(m["id"])] = item
        except (OSError, ValueError, KeyError):
            continue
    result["local"] = local
    return result
