"""Offline long-timeline check: no Kick/YouTube credentials, HTTP or uploads."""
import argparse
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import math
import json
import multiprocessing
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit

import durable
import kickyt
import media


def _fixture(folder, seconds, source):
    if source is None:
        inputs = ["-f", "lavfi", "-i", "color=c=blue:s=32x32:r=1",
                  "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-t", str(seconds),
                  "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1",
                  "-g", str(min(60, seconds // 2)), "-c:a", "aac", "-b:a", "12k"]
        required, interval = 1_000_000_000, min(60, seconds // 2)
    else:
        source = Path(source).resolve(strict=True)
        if not source.is_file() or source.suffix.lower() != ".mp4":
            raise ValueError("Yerel MP4 kaydı gerekli.")
        inputs = ["-protocol_whitelist", "file", "-f", "mov", "-i", str(source),
                  "-map", "0:v:0", "-map", "0:a:0", "-c", "copy"]
        required, interval = source.stat().st_size * 4 + 1_000_000_000, 5
    if shutil.disk_usage(folder).free < required:
        raise RuntimeError(f"Test için {required} bayt boş alan gerekli.")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", *inputs, "-f", "hls",
                    "-hls_list_size", "0", "-hls_time", str(interval), "list.m3u8"],
                   cwd=folder, check=True, timeout=7200 if source else 300)


def _transfer(folder, cut, size):
    d = folder / "vod_offline"
    requested = []
    def fetch(url):
        name = urlsplit(url).path.lstrip("/")
        if name != "list.m3u8":
            if not re.fullmatch(r"list[0-9]+\.ts", name):
                raise ValueError("Geçersiz parça adı.")
            if cut and len(requested) == cut:
                os._exit(71)  # Simulate an abrupt exit in the dedicated subprocess only.
            requested.append(name)
        return (folder / name).read_bytes(), url

    cfg = dict(kickyt.DEFAULTS, channel="offline", min_free_gb=0)
    info = {"data": {"recording_url": "https://fixture.invalid/list.m3u8"}}
    with durable.worker_lock(folder), patch.object(kickyt, "kick_json", return_value=info), \
            patch.object(kickyt, "download_size", return_value=size * 2), patch.object(media, "_get", fetch):
        durable.recover(folder)
        kickyt.download(d, cfg)
    return requested


def _av(path, strict=False):
    """Read MP4 stream timings and frame inventory. Playback sync still needs human QA."""
    output = subprocess.check_output([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
        "-show_entries", "stream=codec_type,codec_name,width,height,avg_frame_rate,start_time,duration,nb_frames",
        "-of", "json", str(path)], timeout=240)
    streams = json.loads(output)["streams"]
    try:
        video = next(s for s in streams if s["codec_type"] == "video")
        audio = next(s for s in streams if s["codec_type"] == "audio")
        fps = float(Fraction(video["avg_frame_rate"]))
        frames = int(video["nb_frames"])
        v0, a0 = float(video["start_time"]), float(audio["start_time"])
        vd, ad = float(video["duration"]), float(audio["duration"])
        width, height = int(video["width"]), int(video["height"])
    except (KeyError, StopIteration, ValueError, TypeError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError("Görüntü ve ses ölçülemedi.") from exc
    if (not all(math.isfinite(n) for n in (fps, v0, a0, vd, ad))
            or min(fps, frames, vd, ad, width, height) <= 0):
        raise ValueError("Geçersiz medya süreleri.")
    start_gap, end_gap = abs(v0 - a0), abs((v0 + vd) - (a0 + ad))
    if strict:
        if (width, height) != (1920, 1080) or not 59.9 <= fps <= 60.1:
            raise ValueError("1920 × 1080 ve 59,9–60,1 FPS gerekli.")
        if (video["codec_name"], audio["codec_name"]) != ("h264", "aac"):
            raise ValueError("H.264 ve AAC gerekli.")
        if max(start_gap, end_gap) > 0.25:
            raise ValueError("Ses ve görüntü uçları arasında 250 ms üzerinde fark var.")
    return dict(width=width, height=height, fps=round(fps, 5), frames=frames,
                video_codec=video["codec_name"], audio_codec=audio["codec_name"],
                video_s=round(vd, 4), audio_s=round(ad, 4),
                start_gap_ms=round(start_gap*1000, 2), end_gap_ms=round(end_gap*1000, 2))


def _exercise(folder, seconds, synthetic, *, strict=False, original=None):
    lines = (folder / "list.m3u8").read_text().splitlines()
    names = [name for name in lines if re.fullmatch(r"list[0-9]+\.ts", name)]
    if len(names) < 2:
        raise ValueError("En az iki HLS parçası gerekli.")
    cut = len(names) // 2
    size = sum((folder / name).stat().st_size for name in names)
    d = kickyt.queue_vod(folder, dict(id="offline", _channel_id=1, duration=seconds,
                                      _end=datetime.now(timezone.utc)))
    worker = multiprocessing.get_context("spawn").Process(target=_transfer, args=(folder, cut, size))
    worker.start()
    try:
        worker.join(7200 if not synthetic else 180)
    finally:
        if worker.is_alive():
            worker.kill()
            worker.join()
    if worker.exitcode != 71 or kickyt.read_meta(d)["state"] != "download":
        raise RuntimeError("Kesinti beklenen noktada oluşmadı.")
    journal = (d / ".hls.jsonl").read_text().splitlines()[1:]
    if len(journal) != cut:
        raise RuntimeError("Kaydedilen kontrol noktası sayısı yanlış.")
    requested = _transfer(folder, 0, size)
    if requested != names[cut:] or kickyt.read_meta(d)["state"] != "ended":
        raise RuntimeError("İndirme doğru parçadan sürdürülmedi.")
    expected = hashlib.sha256()
    for name in names:
        expected.update((folder / name).read_bytes())
    if media._digest(d / "ham_1.ts") != expected.hexdigest():
        raise RuntimeError("Ham kayıt ve kaynak parçalar farklı.")
    if not kickyt.merge(d, 4):
        raise RuntimeError("Birleştirme başarısız.")
    files = sorted(d.glob("video_*.mp4"))
    streams = [media._probe(p) for p in files]
    duration = sum(t for t, _ in streams)
    media._duration(duration, seconds)
    if not all(audio for _, audio in streams):
        raise RuntimeError("Ses kanalı eksik.")
    parts = [_av(path, strict) for path in files]
    frames = sum(part["frames"] for part in parts)
    if original and frames != original["frames"]:
        raise RuntimeError("Girdi ve çıktıların toplam kare sayısı farklı.")
    if synthetic and (frames != seconds or len(files) != (seconds + 14399) // 14400):
        raise RuntimeError("Kare veya MP4 sayısı hatalı.")
    return dict(kind="synthetic" if synthetic else "local-mp4", segments=len(names),
                before_exit=cut, after_restart=len(requested), raw_bytes=size,
                input_streams=original, output_streams=parts, strict_1080p60=strict,
                repeated_segments=0, full_decode=True,
                raw_sha256=expected.hexdigest(), mp4_count=len(files), frames=frames,
                total_seconds=round(duration, 3), part_seconds=[round(t, 3) for t, _ in streams])


def run(source=None, *, seconds=28800, temp_dir=None, require_1080p60=False):
    start = time.monotonic()
    original = None
    if require_1080p60 and source is None:
        raise ValueError("--require-1080p60 için --source gerekli.")
    if source is not None:
        source = Path(source).resolve(strict=True)
        if source.suffix.lower() != ".mp4" or not source.is_file():
            raise ValueError("Yerel MP4 kaydı gerekli.")
        seconds, audio = media._probe(source)
        if not audio or not 28800 <= seconds <= 43201:
            raise ValueError("Sesli, 8–12 saatlik bir MP4 gerekli.")
        original = _av(source, require_1080p60)
        if require_1080p60 and not 28800 <= original["video_s"] <= 43201:
            raise ValueError("Görüntü süresi 8–12 saat olmalı.")
    with tempfile.TemporaryDirectory(dir=temp_dir) as tmp:
        folder = Path(tmp).resolve()
        _fixture(folder, seconds, source)
        result = _exercise(folder, seconds, source is None, strict=require_1080p60, original=original)
    result["wall_seconds"] = round(time.monotonic() - start, 2)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="İzinli yerel 8–12 saatlik H.264/AAC MP4")
    parser.add_argument("--temp-dir", type=Path, help="Test için boş alanı olan klasör")
    parser.add_argument("--require-1080p60", action="store_true", help="Kaynak ve çıktılarda 1080p60 ve ses/görüntü uç farkını doğrula.")
    args = parser.parse_args()
    print(json.dumps(run(args.source, temp_dir=args.temp_dir, require_1080p60=args.require_1080p60), indent=2))
