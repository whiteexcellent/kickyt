"""Channel plans, daily local-time windows and non-destructive clip exports."""
import json
import logging
import os
import math
from datetime import datetime
from pathlib import Path
import re
import subprocess
import tempfile
import threading

_TIME = r"(?:[01]\d|2[0-3]):[0-5]\d"
_export_lock = threading.Lock()


def validate_schedule(value):
    if value == "":
        return value
    if not isinstance(value, str) or not re.fullmatch(f"{_TIME}-{_TIME}", value, re.ASCII):
        raise ValueError("Saat aralığı 22:00-07:00 biçiminde olmalı.")
    if value[:5] == value[6:]:
        raise ValueError("Saatler farklı olmalı. Her zaman çalışması için aralığı boş bırakın.")
    return value


def allowed(cfg, now=None):
    """Permit new work at the start minute, exclude the end minute."""
    schedule = validate_schedule(cfg.get("schedule", ""))
    if not schedule:
        return True
    start, end = schedule.split("-")
    clock = (now or datetime.now()).strftime("%H:%M")
    if start < end:
        return start <= clock < end
    return clock >= start or clock < end


def additional_channels(primary, names):
    if not isinstance(names, list):
        raise ValueError("Ek kanallar liste olmalı.")
    result = []
    for name in names:
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", name.strip()):
            raise ValueError("Ek kanal için bağlantı yerine Kick kullanıcı adını girin.")
        slug = name.strip().lower()
        if slug != primary.lower() and slug not in result:
            result.append(slug)
    return result


def channels(cfg):
    """Build each profile from the same unmodified global configuration."""
    from automation import channel_config
    primary = cfg["channel"]
    profiles = [channel_config(cfg, primary)]
    names = additional_channels(primary, cfg.get("channels", []))
    # A change to the primary channel must never silently enable recording elsewhere.
    for name in names:
        profiles.append(channel_config(dict(cfg, mode="vod"), name))
    return profiles


def _duration(path):
    probe = subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=duration", "-of", "json", str(path)], timeout=45)
    streams = json.loads(probe)["streams"]
    if not streams:
        raise ValueError("Dosyada görüntü bulunamadı.")
    length = float(streams[0]["duration"])
    if not math.isfinite(length) or length <= 0:
        raise ValueError("Dosyanın süresi okunamadı.")
    return length


_ENCODERS = {
    "nvenc": ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "19", "-b:v", "0"],
    "qsv": ["-c:v", "h264_qsv", "-global_quality", "20"],
    "amf": ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "18", "-qp_p", "20"],
    "cpu": ["-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "18"],
}
_hardware_failed = set()


def encode_video(profile, target, run):
    """GPU failures may retry inside a private staging folder. Never retry a cancellation or quota error."""
    mode = profile.get("video_encoder", "auto")
    if mode == "auto":
        modes = ["nvenc", "qsv", "amf"] if os.name == "nt" else []
        if os.name != "nt" and Path("/dev/nvidia0").exists():
            modes.append("nvenc")
        modes = [m for m in modes if m not in _hardware_failed] + ["cpu"]
    elif mode in _ENCODERS:
        modes = [mode, "cpu"] if mode != "cpu" else ["cpu"]
    else:
        raise ValueError("Geçersiz video kodlayıcısı.")
    for choice in modes:
        if target.exists() or target.is_symlink():
            raise ValueError("Geçici çıktı zaten mevcut.")
        try:
            run(_ENCODERS[choice])
            logging.getLogger("kickyt").info("Kullanılan video kodlayıcı: %s", choice)
            return choice
        except subprocess.CalledProcessError:
            if choice == "cpu":
                raise
            logging.getLogger("kickyt").warning("%s kullanılamadı, sonraki kodlayıcı deneniyor.", choice)
            if mode == "auto":
                _hardware_failed.add(choice)
            target.unlink(missing_ok=True)


def _encode(command, folder, cfg):
    """Stop and reap FFmpeg before removing the staging directory on any failure."""
    from automation import require_space
    process = subprocess.Popen(command)
    try:
        while True:
            try:
                code = process.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                # The growing staging file already counts towards recorded usage.
                # Keep a write buffer free even when the configured reserve is 0.
                require_space(folder, 32_000_000, cfg)
        if code:
            raise subprocess.CalledProcessError(code, command)
    finally:
        if process.poll() is None:
            try:
                process.kill()
            finally:
                process.wait()


def export_clip(source, start, end, mute=False, cfg=None, *, normalize=False):
    """Re-encode selected frame range, never change the source or upload manifest."""
    source = Path(source)
    if type(mute) is not bool or type(normalize) is not bool or (mute and normalize):
        raise ValueError("Ses seçimi geçersiz.")
    if not all(type(x) in (float, int) and math.isfinite(x) for x in (start, end)) or not 0 <= start < end:
        raise ValueError("Başlangıç ve bitiş saniyelerini kontrol edin.")
    if not _export_lock.acquire(blocking=False):
        raise RuntimeError("Başka bir klip hazırlanıyor.")
    try:
        length = _duration(source)
        if end > length + 0.001:
            raise ValueError("Bitiş zamanı video süresini aşıyor.")
        from automation import require_space
        cfg = cfg or {}
        if normalize:
            import media
            if not media.quality(source)["audio"]:
                raise ValueError("Ses kanalı olmayan klip dengelenemez.")
        estimate = math.ceil(source.stat().st_size * (end - start) / length)
        require_space(source.parent, estimate + 32_000_000, cfg)
        with tempfile.TemporaryDirectory(prefix=".clip-", dir=source.parent) as temp:
            video = Path(temp) / "output.mp4"
            audio = ["-an"] if mute else ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "192k"]
            if normalize:
                # Constrain loudnorm to the selection, never sample outside the clip.
                audio = ["-map", "0:a:0", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                         "-ar", "48000", "-c:a", "aac", "-b:a", "192k"]
            encode_video(cfg, video, lambda codec: _encode([
                "ffmpeg", "-nostdin", "-v", "error", "-n", "-ss", f"{start:.6f}",
                "-t", f"{end - start:.6f}", "-i", str(source), "-map", "0:v:0",
                *codec,
                *audio, "-movflags", "+faststart", str(video),
            ], source.parent, cfg))
            if abs(_duration(video) - (end - start)) > 0.15:
                raise RuntimeError("Klip süresi doğrulanamadı.")
            if normalize or mute:
                import media
                output_info = media.quality(video)
                if output_info["audio"] != normalize:
                    raise RuntimeError("Klip ses seçimi doğrulanamadı.")
            require_space(source.parent, 0, cfg)
            # The upload queue only considers video_*.mp4.
            output = source.with_name(f"klip_{source.stem[:90]}_{Path(temp).name[6:]}.mp4")
            video.rename(output)
            return output
    finally:
        _export_lock.release()
