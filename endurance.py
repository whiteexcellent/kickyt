"""Offline long-timeline check: no Kick/YouTube credentials, HTTP or uploads."""
import argparse
from datetime import datetime, timezone
import hashlib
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


def _exercise(folder, seconds, synthetic):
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
    frames = 0
    for path in files:
        frames += int(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0",
                      "-show_entries", "stream=nb_frames", "-of", "csv=p=0", str(path)], timeout=120))
    if synthetic and (frames != seconds or len(files) != (seconds + 14399) // 14400):
        raise RuntimeError("Kare veya MP4 sayısı hatalı.")
    return dict(kind="synthetic" if synthetic else "local-mp4", segments=len(names),
                before_exit=cut, after_restart=len(requested), raw_bytes=size,
                raw_sha256=expected.hexdigest(), mp4_count=len(files), frames=frames,
                total_seconds=round(duration, 3), part_seconds=[round(t, 3) for t, _ in streams])


def run(source=None, *, seconds=28800, temp_dir=None):
    start = time.monotonic()
    if source is not None:
        source = Path(source).resolve(strict=True)
        if source.suffix.lower() != ".mp4" or not source.is_file():
            raise ValueError("Yerel MP4 kaydı gerekli.")
        seconds, audio = media._probe(source)
        if not audio or not 28800 <= seconds <= 43201:
            raise ValueError("Sesli, 8–12 saatlik bir MP4 gerekli.")
    with tempfile.TemporaryDirectory(dir=temp_dir) as tmp:
        folder = Path(tmp).resolve()
        _fixture(folder, seconds, source)
        result = _exercise(folder, seconds, source is None)
    result["wall_seconds"] = round(time.monotonic() - start, 2)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="İzinli yerel 8–12 saatlik H.264/AAC MP4")
    parser.add_argument("--temp-dir", type=Path, help="Test için boş alanı olan klasör")
    args = parser.parse_args()
    print(json.dumps(run(args.source, temp_dir=args.temp_dir), indent=2))
