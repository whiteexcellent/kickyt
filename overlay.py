"""Optional local Kick replay chat burn-in. Never changes the upload manifest."""
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import threading
import unicodedata

import automation
import extras
import p2_ui

MAX_FILE = 32 * 1024**2
MAX_MESSAGES = 100_000
_cancel = threading.Event()
_active = threading.Event()
_idle = threading.Event()
_idle.set()


def cancel():
    if _active.is_set():
        _cancel.set()
        # HTTP handlers are daemons. Give FFmpeg time to exit before UI shutdown.
        _idle.wait(timeout=5)


def _number(value):
    if type(value) not in (float, int) or not -604800 <= value <= 604800:
        raise ValueError("Saniye değeri geçersiz.")
    return float(value)


def _date(value):
    if not isinstance(value, str):
        raise ValueError("Sohbet için saat dilimi içeren yayın başlangıcını girin.")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Yayın ve sohbet tarihlerini ISO 8601 biçiminde girin.") from None
    if parsed.tzinfo is None:
        raise ValueError("Tarihe saat dilimi ekleyin. Örnek 2026-01-01T12:00:00+03:00")
    return parsed


def _text(value, columns):
    if not isinstance(value, str) or len(value) > 8192:
        raise ValueError("Sohbet adı ve mesajı 8192 karakteri geçmeyen metin olmalı.")
    # No ASS escape or override codes from user input. Bound display width.
    value = re.sub(r"\[emote:\d+:([^\]]{1,64})\]", r"\1", value)
    value = value.translate(str.maketrans({"\\": "＼", "{": "｛", "}": "｝"}))
    value = " ".join(value.split())
    result = []
    for c in value:
        if unicodedata.category(c).startswith("C"):
            continue
        columns -= 2 if unicodedata.east_asian_width(c) in "WF" else 1
        if columns < 0:
            result.append("…")
            break
        result.append(c)
    if not result:
        raise ValueError("Boş sohbet adı veya mesajı.")
    return "".join(result)


def parse(raw, duration, shift=0, start=""):
    shift = _number(shift)
    if not isinstance(raw, (str, bytes)) or len(raw) > MAX_FILE:
        raise ValueError("Sohbet dosyası en fazla 32 MiB olabilir.")
    try:
        obj = json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw.lstrip("\ufeff"))
    except (RecursionError, ValueError):
        raise ValueError("Sohbet dosyası geçerli bir UTF-8 JSON olmalı.") from None
    if isinstance(obj, dict):
        start = start or obj.get("started_at")
        obj = obj.get("data", obj)
    if isinstance(obj, dict):
        start = start or obj.get("started_at")
        obj = obj.get("messages")
    if not isinstance(obj, list) or not 1 <= len(obj) <= MAX_MESSAGES:
        raise ValueError("1 ile 100.000 mesaj arasında bir JSON listesi gerekli.")
    origin = _date(start) if start else None
    rows, seen = [], set()
    for i, msg in enumerate(obj, 1):
        if not isinstance(msg, dict):
            raise ValueError(f"{i}. mesaj geçersiz.")
        if msg.get("deleted_at") or msg.get("is_deleted"):
            continue
        mid = msg.get("id")
        if isinstance(mid, (int, str)) and mid:
            if str(mid) in seen:
                continue
            seen.add(str(mid))
        if "offset_ms" in msg:
            ms = msg["offset_ms"]
            if type(ms) not in (int, float) or not 0 <= ms <= 604800000:
                raise ValueError(f"{i}. mesajın milisaniye değeri geçersiz.")
            t = ms / 1000
        elif "offset_seconds" in msg or "content_offset_seconds" in msg:
            t = _number(msg.get("offset_seconds", msg.get("content_offset_seconds")))
        elif "created_at" in msg:
            if origin is None:
                raise ValueError("Saat bilgili mesajlar için yayın başlangıcını girin.")
            t = (_date(msg["created_at"]) - origin).total_seconds()
        else:
            raise ValueError(f"{i}. mesaj için zaman bilgisi yok.")
        t += shift
        if not 0 <= t < duration:
            continue
        sender = msg.get("sender") or {}
        if not isinstance(sender, dict):
            raise ValueError(f"{i}. mesajın kullanıcı bilgisi geçersiz.")
        user = _text(sender.get("username") or msg.get("username"), 18)
        body = _text(msg.get("content", msg.get("message")), 46)
        rows.append((int(t * 100), user, body))
    if not rows:
        raise ValueError("Bu zaman aralığında mesaj yok. Başlangıcı ve kaydırmayı kontrol edin.")
    return sorted(rows, key=lambda row: row[0])


def _clock(t):
    return f"{t//360000}:{t//6000%60:02d}:{t//100%60:02d}.{t%100:02d}"


def _write_ass(path, rows, side, duration):
    if side not in ("left", "right"):
        raise ValueError("Geçersiz sohbet konumu.")
    alignment = 1 if side == "left" else 3
    count = 0
    with path.open("x", encoding="utf-8") as out:
        out.write(f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Chat,Arial,29,&H00FFFFFF,&H00FFFFFF,&H500E1011,&H500E1011,0,0,0,0,100,100,0,0,3,5,0,{alignment},50,50,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""")
        # Each lane is occupied for at most 7 seconds or until reused.
        for i, (begin, name, body) in enumerate(rows):
            end = min(begin + 700, math.ceil(duration * 100))
            if i+5 < len(rows):
                end = min(end, rows[i+5][0])
            if begin >= end:
                continue
            margin = 255 - 45 * (i % 5)
            out.write(f"Dialogue: 0,{_clock(begin)},{_clock(end)},Chat,,0,0,{margin},,"
                      f"{{\\b1\\c&H6BFA69&}}{name}{{\\rChat}}  {body}\n")
            count += 1
    return count


def _content(source, data, duration=None):
    if data.get("sidecar") is True:
        path = source.with_suffix(".chat.json")
        if not path.exists() and not path.is_symlink():
            import chat_capture
            import kickyt
            meta = kickyt.read_meta(source.parent)
            for old, actual in meta.get("retained_names", {}).items():
                if actual == source.name and re.fullmatch(r"video_[0-9]+[.]mp4", old):
                    path = source.with_name(old).with_suffix(".chat.json")
                    break
            if not path.exists() and not path.is_symlink():
                return chat_capture.stored(source, meta, duration or extras._duration(source))
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve() != path
                or info.st_size > MAX_FILE):
            raise ValueError("Sohbet için en çok 32 MiB boyutunda normal bir dosya seçin.")
        with path.open("rb") as f:
            return f.read(MAX_FILE + 1)
    return data.get("chat")


def _encode(source, temp, profile):
    extras.encode_video(profile, temp / "out.mp4", lambda codec: _run_encoder(source, temp, profile, codec))


def _run_encoder(source, temp, profile, codec):
    if _cancel.is_set():
        raise RuntimeError("Sohbetli çıktı iptal edildi.")
    # All filter arguments are fixed. The user's file path only appears in -i.
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-n",
               "-threads", "2", "-protocol_whitelist", "file", "-f", "mov", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?",
               "-filter_threads", "2", "-vf", "ass=chat.ass", *codec, "-c:a", "copy",
               "-movflags", "+faststart", "out.mp4"]
    proc = subprocess.Popen(command, cwd=temp)
    try:
        while proc.poll() is None:
            if _cancel.wait(0.25):
                raise RuntimeError("Sohbetli çıktı iptal edildi.")
            automation.require_space(source.parent, 32_000_000, profile)
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, command)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def action(data, cfg):
    if data.get("cancel") is True:
        cancel()
        return {"ok": True}
    source, profile = p2_ui._source(cfg, data.get("key"))
    if not extras._export_lock.acquire(blocking=False):
        raise RuntimeError("Bir video dışa aktarılıyor. Bitmesini bekleyin.")
    _idle.clear()
    _cancel.clear()
    _active.set()
    try:
        duration = extras._duration(source)
        rows = parse(_content(source, data, duration), duration, data.get("shift", 0), data.get("start"))
        automation.require_space(source.parent, source.stat().st_size + 32_000_000, profile)
        with tempfile.TemporaryDirectory(dir=source.parent, prefix=".overlay-") as folder:
            temp = Path(folder)
            count = _write_ass(temp / "chat.ass", rows, data.get("side", "right"), duration)
            del rows
            if _cancel.is_set():
                raise RuntimeError("Sohbetli çıktı iptal edildi.")
            _encode(source, temp, profile)
            video = temp / "out.mp4"
            if abs(extras._duration(video) - duration) > 0.15:
                raise RuntimeError("Sohbetli çıktı süresi doğrulanamadı.")
            automation.require_space(source.parent, 0, profile)
            if _cancel.is_set():
                raise RuntimeError("Sohbetli çıktı iptal edildi.")
            target = source.with_name(f"sohbet_{source.stem}_{temp.name[9:]}.mp4")
            if os.name == "nt":
                video.rename(target)  # Windows rejects existing destinations
            else:
                os.link(video, target)
            return {"ok": True, "file": target.name, "count": count}
    finally:
        _active.clear()
        _idle.set()
        extras._export_lock.release()
