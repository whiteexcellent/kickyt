"""Panel commands for optional monitoring and local editing."""
import json
import hashlib
from datetime import datetime
import media
import tempfile
from pathlib import Path

import extras
import kickyt


def _settings(data, cfg):
    channels = extras.additional_channels(cfg["channel"], data["channels"])
    window = extras.validate_schedule(data["schedule"])
    if type(data["notifications"]) is not bool:
        raise ValueError("Bildirim ayarı geçersiz.")
    path = kickyt.BASE / "config.json"
    if not cfg["channel"] or not path.is_file():
        raise ValueError("Önce ana kanal ayarlarını kaydedin.")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if data.get("channel") != raw["channel"] or raw["channel"] != cfg["channel"]:
        raise ValueError("Ana kanal değişti. Sayfayı yenileyin.")
    raw.update(channels=channels, schedule=window, notifications=data["notifications"])
    if "live_channels" in data:
        live = extras.additional_channels(cfg["channel"], data["live_channels"])
        if set(live) - set(channels):
            raise ValueError("Canlı kayıt kanalları ek kanal listesinde de olmalı.")
        profiles = raw.setdefault("channel_settings", {})
        for name in channels:
            key = next((k for k in profiles if k.lower() == name), name)
            profiles.setdefault(key, {})["mode"] = "record" if name in live else "vod"
    extras.channels({**kickyt.DEFAULTS, **raw})
    payload = json.dumps(raw, ensure_ascii=False, indent=2)
    output = tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False,
                                         dir=path.parent, suffix=".tmp")
    temp = Path(output.name)
    try:
        with output:
            output.write(payload)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _source(cfg, key):
    import task_tools
    root = (kickyt.BASE / cfg.get("data_dir", "kayitlar")).resolve()
    path, meta = task_tools.source_path(root, key)
    from automation import channel_config
    # Older completed jobs may predate the selected_channel field. Only use
    # global limits in that case, never an unrelated primary channel's limits.
    channel = meta.get("selected_channel")
    return path, channel_config(cfg, channel) if channel else cfg


def _upload_identity(source, profile, data, cfg):
    account = kickyt.account_id()
    if not account:
        raise ValueError("Önce YouTube hesabıyla giriş yapın.")
    if profile["channel"] not in {p["channel"] for p in extras.channels(cfg)}:
        raise ValueError("Kaynak kanalı önce izleme listesine ekleyin.")
    stat = source.stat()
    attributes = [source.parent.name, source.name, stat.st_size, stat.st_mtime_ns, account,
                  float(data["start"]), float(data["end"]), data.get("mute", False), data.get("normalize", False)]
    digest = hashlib.sha256(json.dumps(attributes).encode()).hexdigest()
    folder = source.parent.parent / ("clip_" + digest[:32])
    if folder.exists() or folder.is_symlink():
        raise ValueError("Aynı kesit için görev zaten var. Görev geçmişini kontrol edin.")
    return folder, account


def _queue_private(clip, folder, account, profile, source):
    details = media.quality(clip)
    media.upload_limits(details["duration"], clip.stat().st_size)
    settings = kickyt.job_settings(dict(profile, privacy="private", keep_files=True,
        capture_chat=False, original_names=False, title="{title}", description="", thumbnail="", playlist_id=""))
    if settings["youtube_account"] != account:
        raise ValueError("YouTube hesabı değişti. Klip yalnızca yerelde saklandı.")
    folder.mkdir()  # exclusive even for simultaneous requests with the same source and cut
    dest = folder / "video_00.mp4"
    clip.rename(dest)
    kickyt.write_meta(folder, dict(settings, state="merged", title="Kesit · " + source.stem,
        date=datetime.now().strftime("%d.%m.%Y"), duration=details["duration"], uploaded={}))
    return {"ok": True, "file": folder.name + "/" + dest.name, "queued": True}


def action(name, data, cfg):
    if name == "settings":
        _settings(data, cfg)
        return {"ok": True}
    if name == "quality":
        path, _ = _source(cfg, data.get("key"))
        return dict(media.quality(path), video_duration=extras._duration(path))
    if name == "clip":
        path, profile = _source(cfg, data.get("key"))
        private = data.get("private_upload", False)
        if type(private) is not bool or (private and data.get("confirm") is not True):
            raise ValueError("Kesiti gizli yüklemek için onay gerekli.")
        if private:
            folder, account = _upload_identity(path, profile, data, cfg)
        clip = extras.export_clip(path, data["start"], data["end"], data.get("mute", False), profile,
                                  normalize=data.get("normalize", False))
        if private:
            return _queue_private(clip, folder, account, profile, path)
        return {"ok": True, "file": clip.name}
    raise ValueError("Bilinmeyen işlem.")
