"""Panel commands for optional monitoring and local editing."""
import json
import re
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
    if not isinstance(key, str) or not re.fullmatch(r"[\w-]+/video_[0-9]+\.mp4", key):
        raise ValueError("Geçersiz video seçimi.")
    root = (kickyt.BASE / cfg["data_dir"]).resolve()
    path = root / key
    if not path.is_file() or path.resolve() != path or path.is_symlink():
        raise ValueError("Kayıt bulunamadı.")
    meta = kickyt.read_meta(path.parent)
    if meta["state"] != "done":
        raise ValueError("Sadece tamamlanmış kayıtlar düzenlenebilir.")
    from automation import channel_config
    # Older completed jobs may predate the selected_channel field. Only use
    # global limits in that case, never an unrelated primary channel's limits.
    channel = meta.get("selected_channel")
    return path, channel_config(cfg, channel) if channel else cfg


def action(name, data, cfg):
    if name == "settings":
        _settings(data, cfg)
        return {"ok": True}
    if name == "clip":
        path, profile = _source(cfg, data.get("key"))
        clip = extras.export_clip(path, data["start"], data["end"], data.get("mute", False), profile)
        return {"ok": True, "file": clip.name}
    raise ValueError("Bilinmeyen işlem.")
