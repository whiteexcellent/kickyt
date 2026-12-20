"""Crash-safe downloads of closed, unencrypted MPEG-TS HLS VODs and MP4 remux."""
from fractions import Fraction
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import time
from urllib.parse import urljoin, urlsplit

import transfer


PLAYLIST_LIMIT = 8 * 1024**2
SEGMENT_LIMIT = 64 * 1024**2
CURL_WRITEFUNC_ERROR = 0xffffffff


class _Paused(Exception):
    """Internal cancellation of an uncommitted HTTP response."""


def _fetch(url):
    control = transfer.receiver.get()
    while True:
        if control is not None:
            control.wait()
        try:
            with transfer.awake():
                return _get(url)
        except _Paused:
            if control is None:
                raise


def _get(url):
    """Use a synchronous libcurl sink, without a background unbounded chunk queue."""
    from curl_cffi import requests
    if urlsplit(url).scheme != "https":
        raise ValueError("HLS için HTTPS gerekli.")
    body = bytearray()
    overflow = interrupted = False
    control = transfer.receiver.get()

    def accept(chunk):
        nonlocal overflow, interrupted
        # Only MPEG-TS segments can start with a sync byte. All other bodies
        # (including playlists, error pages and unknown formats) use the small cap.
        limit = SEGMENT_LIMIT if (body or chunk)[:1] == b"\x47" else PLAYLIST_LIMIT
        if overflow or len(body) + len(chunk) > limit:
            overflow = True
            return CURL_WRITEFUNC_ERROR
        if control is not None:
            if interrupted or control.pause_requested():
                interrupted = True
                return CURL_WRITEFUNC_ERROR
            control.pacer.charge(len(chunk))
        body.extend(chunk)
        return len(chunk)

    try:
        options = dict(impersonate="chrome", content_callback=accept)
        started = time.monotonic()
        if control is not None:
            response = control.fetch(requests, url, timeout=(15, control.timeout(SEGMENT_LIMIT)), **options)
        else:
            response = requests.get(url, timeout=90, **options)
    except Exception:
        # The request exception may contain a signed URL.
        if not overflow and not interrupted:
            raise RuntimeError("HLS bağlantısı kesildi.") from None
    if interrupted:
        raise _Paused()
    if overflow:
        raise RuntimeError("HLS yanıtı boyut sınırını aştı.")
    if response.status_code != 200 or urlsplit(response.url).scheme != "https":
        raise RuntimeError(f"HLS HTTP {response.status_code}")
    if control is not None:
        control.observe(len(body), time.monotonic() - started)
    return body, response.url


def _safe(path, folder=False):
    """Reject reparse points (including junctions), links and non-regular files."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or
            (not stat.S_ISDIR(info.st_mode) if folder else
             not stat.S_ISREG(info.st_mode) or info.st_nlink != 1)):
        raise RuntimeError(f"Güvenli olmayan medya yolu: {path.name}")


def _playlist(url, quality, depth=0):
    if depth > 2:
        raise ValueError("HLS yönlendirme sınırı aşıldı.")
    body, base = _fetch(url)
    if len(body) > PLAYLIST_LIMIT or body.count(b"\n") > 150_000:
        raise ValueError("HLS listesi çok uzun.")
    lines = [s.strip() for s in body.decode("utf-8-sig").splitlines() if s.strip()]
    del body
    if not lines or lines[0] != "#EXTM3U":
        raise ValueError("Geçersiz HLS listesi.")
    variants = []
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF:"):
            attrs = dict(re.findall(r'([\w-]+)="?([^",]+)', line.split(":", 1)[1]))
            height = attrs.get("RESOLUTION", "x").split("x")[-1]
            fps = round(float(attrs.get("FRAME-RATE", 0)))
            names = {attrs.get("VIDEO"), f"{height}p", f"{height}p{fps}"}
            rate = int(attrs.get("AVERAGE-BANDWIDTH") or attrs["BANDWIDTH"])
            if quality in ("best", "worst") or quality in names:
                variants.append((rate, urljoin(base, lines[i+1])))
    if variants:
        _, child = (min if quality == "worst" else max)(variants)
        return _playlist(child, quality, depth+1)
    if any(line.startswith("#EXT-X-STREAM-INF:") for line in lines):
        raise ValueError("İstenen kalite bulunamadı.")
    if "#EXT-X-ENDLIST" not in lines:
        raise ValueError("VOD listesi henüz tamamlanmadı.")
    segments, duration, sequence = [], None, 0
    for line in lines:
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            sequence = int(line.split(":")[1])
        if line == "#EXT-X-KEY:METHOD=NONE" or line.startswith("#EXT-X-DISCONTINUITY-SEQUENCE:"):
            continue
        if line == "#EXT-X-DISCONTINUITY" and not segments:
            continue
        if line.startswith(("#EXT-X-GAP", "#EXT-X-MAP:", "#EXT-X-BYTERANGE:",
                            "#EXT-X-SKIP:", "#EXT-X-KEY:", "#EXT-X-DISCONTINUITY")):
            raise ValueError("Eksik veya desteklenmeyen HLS biçimi: " + line.split(":")[0])
        if line.startswith("#EXTINF:"):
            if duration is not None:
                raise ValueError("HLS parça adresi eksik.")
            duration = float(line.split(":")[1].split(",")[0])
        elif not line.startswith("#"):
            if duration is None or not math.isfinite(duration) or duration <= 0:
                raise ValueError("HLS parça süresi geçersiz.")
            segments.append((duration, urljoin(base, line)))
            duration = None
    if not segments or duration is not None:
        raise ValueError("Eksik HLS listesi.")
    return sequence, segments


def _sync(f):
    f.flush()
    os.fsync(f.fileno())


def _record(f, value):
    f.write(json.dumps(value).encode() + b"\n")
    _sync(f)


def _resume(log, stream, identity, count, published):
    """Replay only durable rows. Ignore an interrupted final write and its uncommitted bytes."""
    first = log.readline(4096)
    if not first.endswith(b"\n"):
        if published or os.fstat(stream.fileno()).st_size:
            raise RuntimeError("Kayıtlı indirme doğrulanamadı. Dosyalar korundu.")
        log.seek(0)
        log.truncate()
        _record(log, identity)
    elif json.loads(first) != identity:
        raise RuntimeError("HLS listesi değişti. Önceki indirme korundu.")
    n = 0
    buffer = None
    while True:
        pos = log.tell()
        line = log.readline(256)
        if not line.endswith(b"\n"):
            if published:
                if line:
                    raise RuntimeError("Eksik kontrol noktası.")
            else:
                log.seek(pos)
                log.truncate()
            break
        length, digest = json.loads(line)
        if n >= count or type(length) is not int or not 0 < length <= SEGMENT_LIMIT:
            raise RuntimeError("Geçersiz indirme kontrol noktası.")
        offset = stream.tell()
        remaining = length
        actual = hashlib.sha256()
        if buffer is None:
            buffer = memoryview(bytearray(1024**2))
        while remaining:
            size = stream.readinto(buffer[:remaining])
            if not size:
                break
            actual.update(buffer[:size])
            remaining -= size
        if remaining or actual.hexdigest() != digest:
            if published:
                raise RuntimeError("Ham kaydın doğrulama özeti uyuşmuyor.")
            stream.seek(offset)
            log.seek(pos)
            log.truncate()
            _sync(log)
            break
        n += 1
    if published:
        if n != count or stream.read(1):
            raise RuntimeError("Ham kayıt eksik veya değişmiş.")
    else:
        stream.truncate()
    return n


class LiveGapError(RuntimeError):
    """An unsafe timeline must not be published automatically."""


MAX_SECONDS = 12 * 3600
MAX_BYTES = 256_000_000_000


def upload_limits(seconds, size):
    if not math.isfinite(seconds) or not 0 < seconds <= MAX_SECONDS or not 0 < size <= MAX_BYTES:
        raise ValueError("YouTube sınırı aşıldı. 12 saat ve 256 GB sınırları içinde parçalara bölün.")


def _segment_seconds(part_hours, total, size):
    # Leave room for a late keyframe and bitrate variation. Check every real output below.
    return max(1, int(min(part_hours * 3600, MAX_SECONDS - 300, .93 * MAX_BYTES * total / size)))


def _live_gaps(paths, inputs):
    for path, nxt, summary in zip(paths, paths[1:], inputs):
        start = int(path.stem.split("_")[1])
        delta = int(nxt.stem.split("_")[1]) - start - summary["duration"]
        if abs(delta) > 5:
            issue = "boşluk" if delta > 0 else "çakışma"
            raise LiveGapError(f"Canlı kayıtta yaklaşık {abs(delta):.1f} sn {issue} olabilir. "
                               "Ham dosyalar korundu. Zaman çizelgesini kontrol edin.")


def _packet_gaps(lines):
    previous = None
    for line in lines:
        field = line.partition(b",")[0].strip()
        if not field or field == b"N/A":
            continue
        try:
            stamp = float(field)
        except ValueError:
            raise LiveGapError("Canlı kayıt zaman çizelgesi okunamadı.") from None
        if not math.isfinite(stamp) or (previous is not None and not -.25 <= stamp - previous <= 2):
            raise LiveGapError("Canlı kayıtta kopma veya zaman sıçraması saptandı. Ham dosyalar korundu.")
        previous = stamp
    if previous is None:
        raise LiveGapError("Canlı kayıtta görüntü zaman damgası yok. Ham dosyalar korundu.")


def _check_live_timeline(path):
    # Stream decode timestamps so long recordings do not allocate a per-frame list.
    args = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
            "packet=dts_time", "-of", "csv=p=0", str(path)]
    with subprocess.Popen(args, stdout=subprocess.PIPE) as process:
        try:
            _packet_gaps(process.stdout)
        except BaseException:
            process.kill()
            raise
        if process.wait():
            raise LiveGapError("Canlı kayıt paketleri doğrulanamadı. Ham dosyalar korundu.")


def quality(path):
    output = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
        "stream=codec_type,codec_name,width,height,sample_rate,channels,avg_frame_rate,r_frame_rate,duration,start_time:"
        "format=duration,bit_rate", "-of", "json", str(path)], timeout=120)
    info = json.loads(output)
    duration = float(info["format"]["duration"])
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if not video or not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("Geçersiz video: " + path.name)
    for stream in (video, audio):
        if stream and "duration" in stream:
            _duration(duration, float(stream["duration"]))
    try:
        rate = video.get("avg_frame_rate")
        fps = float(Fraction(video["r_frame_rate"] if rate in (None, "0/0") else rate))
        width, height = int(video["width"]), int(video["height"])
        bitrate = int(info["format"]["bit_rate"])
        if min(fps, width, height, bitrate) <= 0 or not math.isfinite(fps):
            raise ValueError
    except (ValueError, KeyError, ZeroDivisionError, OverflowError) as exc:
        raise RuntimeError("Çözünürlük, FPS veya bit hızı doğrulanamadı.") from exc
    offset = drift = sample_rate = channels = None
    if audio:
        if not all("start_time" in x for x in (audio, video)):
            raise RuntimeError("Ses ve görüntü zaman damgaları eksik.")
        offset = float(audio["start_time"]) - float(video["start_time"])
        if not math.isfinite(offset) or abs(offset) > .25:
            raise RuntimeError("Ses ve görüntü başlangıçları uyuşmuyor.")
        if not all("duration" in x for x in (audio, video)):
            raise RuntimeError("Ses ve görüntü bitiş zamanları doğrulanamadı.")
        drift = offset + float(audio["duration"]) - float(video["duration"])
        if not math.isfinite(drift) or abs(drift) > .5:
            raise RuntimeError("Ses ve görüntü bitişleri uyuşmuyor.")
        try:
            sample_rate, channels = int(audio["sample_rate"]), int(audio["channels"])
            if min(sample_rate, channels) <= 0 or not audio.get("codec_name"):
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError("Ses biçimi, örnekleme hızı veya kanal sayısı doğrulanamadı.") from exc
    return dict(duration=duration, width=width, height=height, fps=fps, bitrate=bitrate,
                audio=bool(audio), codec=video.get("codec_name"), av_offset=offset, av_end_offset=drift,
                audio_codec=audio.get("codec_name") if audio else None, sample_rate=sample_rate, channels=channels)


def _stream_signature(summary):
    # Stream copy cannot reconcile changes in audio layout on reconnection.
    return tuple(summary[k] for k in ("width", "height", "codec", "audio", "audio_codec", "sample_rate", "channels"))


def _probe(path):
    result = quality(path)
    return result["duration"], result["audio"]


def _duration(actual, expected):
    if not math.isfinite(expected) or expected <= 0 or abs(actual - expected) > 2:
        raise RuntimeError(f"Video süresi uyuşmuyor: {actual:.2f} / {expected:.2f} sn")


def _space(d, required):
    if shutil.disk_usage(d).free < required + 500_000_000:
        raise RuntimeError("Disk alanı yetersiz. Kayıt korundu.")


def _layout_hash(segments):
    """Match the original JSON bytes so pre-update checkpoints still resume."""
    digest = hashlib.sha256(b"[")
    for start in range(0, len(segments), 256):
        if start:
            digest.update(b", ")
        batch = [(duration, urlsplit(url).path)
                 for duration, url in segments[start:start + 256]]
        digest.update(json.dumps(batch)[1:-1].encode("ascii"))
    digest.update(b"]")
    return digest.hexdigest()


def download(d, cfg, meta, playlist):
    with transfer.receiving(d.parent, cfg):
        return _download(d, cfg, meta, playlist)


def _download(d, cfg, meta, playlist):
    import disk_leases
    _safe(d, folder=True)
    for name in (".hls.jsonl", "indiriliyor.part", "ham_1.ts"):
        _safe(d / name)
    sequence, segments = _playlist(playlist, cfg["quality"])
    total = math.fsum(t for t, _ in segments)
    if meta.get("duration"):
        _duration(total, float(meta["duration"]))
    # Rotating query signatures are not part of the segment identity.
    identity = [str(meta.get("channel_id")), str(meta["id"]), cfg["quality"], sequence,
                _layout_hash(segments), len(segments)]
    part, raw = d / "indiriliyor.part", d / "ham_1.ts"
    target = raw if raw.exists() else part
    with (d / ".hls.jsonl").open("a+b") as log, target.open("r+b" if target.exists() else "x+b") as stream:
        log.seek(0)
        with transfer.awake():
            start = _resume(log, stream, identity, len(segments), target == raw)
        import metrics
        meter = metrics.Meter(d, "download", len(segments))
        meter.reset(start, stream.tell())
        for index in range(start, len(segments)):
            url = segments[index][1]
            block, _ = _fetch(url)
            # Every MPEG-TS packet has a sync byte. Reject incomplete segments and HTML responses.
            if not block or len(block) > SEGMENT_LIMIT or len(block) % 188 or block[::188].strip(b"\x47"):
                raise RuntimeError("Bozuk veya desteklenmeyen MPEG-TS parçası.")
            row = json.dumps([len(block), hashlib.sha256(block).hexdigest()]).encode() + b"\n"
            disk_leases.check(d, len(block) + len(row), cfg)
            stream.write(block)
            _sync(stream)
            log.write(row)
            _sync(log)
            meter.update(index + 1, stream.tell())
            del block
    seconds, audio = _probe(target)
    _duration(seconds, total)
    if not audio:
        raise RuntimeError("VOD ses kanalı bulunamadı.")
    if target == part:
        part.replace(raw)


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _check_raw(d):
    journal = d / ".hls.jsonl"
    _safe(journal)
    if not journal.exists():
        if d.name.startswith("vod_"):
            raise RuntimeError("VOD kontrol noktaları bulunamadı. Ham kayıt korundu.")
        return  # live capture has no VOD journal
    raw = d / "ham_1.ts"
    if list(d.glob("ham_*.ts")) != [raw]:
        raise RuntimeError("Beklenmeyen VOD dosyaları.")
    _safe(raw)
    with journal.open("rb") as log, raw.open("rb") as stream:
        identity = json.loads(log.readline(4096))
        if (not isinstance(identity, list) or len(identity) != 6
                or type(identity[-1]) is not int or identity[-1] < 1):
            raise RuntimeError("VOD kontrol noktası geçersiz.")
        log.seek(0)
        _resume(log, stream, identity, identity[-1], True)


def _stage(d, stage):
    _safe(d, folder=True)
    if stage != d / ".remux":
        raise RuntimeError("Geçersiz dönüştürme klasörü.")
    _safe(stage, folder=True)
    marker = stage / ".kickyt-remux"
    if stage.exists():
        files = list(stage.iterdir())
        for path in files:
            _safe(path)
            if path != marker and path.name != "receipt.tmp" and not re.fullmatch(r"video_[0-9]+\.mp4", path.name):
                raise RuntimeError("Dönüştürme klasöründe beklenmeyen dosya.")
        if files and not marker.exists():
            raise RuntimeError("Dönüştürme klasörü doğrulanamadı.")
    return marker


def _publish(d, stage, receipt):
    marker = _stage(d, stage)
    # The durable receipt precedes all renames, so a partial multi-part publication is recoverable.
    names = [f"video_{i:02d}.mp4" for i in range(len(receipt))]
    if not names or set(receipt) != set(names) or any(p.name not in receipt for p in d.glob("video_*.mp4")):
        raise RuntimeError("Beklenmeyen MP4 listesi. Dosyalar korundu.")
    for name in names:
        dest, source = d / name, stage / name
        _safe(dest)
        _safe(source)
        path = dest if dest.exists() else source
        if _digest(path) != receipt[name]:
            raise RuntimeError("MP4 doğrulama özeti uyuşmuyor: " + name)
        if path == source:
            source.replace(dest)
    marker.unlink(missing_ok=True)
    return True


@transfer.awake()
def merge(d, part_hours):
    """Keep sources until the caller has independently confirmed remote processing."""
    receipt, stage = d / ".merge.json", d / ".remux"
    marker = _stage(d, stage)
    _safe(receipt)
    _safe(d / "liste.txt")
    _check_raw(d)
    if receipt.exists():
        return _publish(d, stage, json.loads(receipt.read_text(encoding="utf-8")))
    if any(d.glob("video_*.mp4")):
        raise RuntimeError("Önceki MP4 kaydı bulundu. Üzerine yazılmadı.")
    raws = list(d.glob("ham_*.ts"))
    if not raws:
        return False
    if any(not re.fullmatch(r"ham_\d+\.ts", p.name) or not p.stat().st_size for p in raws):
        raise RuntimeError("Eksik veya geçersiz ham kayıt.")
    raws.sort(key=lambda p: int(p.stem[4:]))
    for raw in raws:
        _safe(raw)
    stage.mkdir(exist_ok=True)
    marker.touch(exist_ok=True)
    _stage(d, stage)
    for p in stage.glob("video_*.mp4"):
        p.unlink()
    import metrics
    size = sum(p.stat().st_size for p in raws)
    _space(d, size)
    inputs = [quality(p) for p in raws]
    if len({_stream_signature(q) for q in inputs}) != 1:
        raise LiveGapError("Ham parçalarda görüntü veya ses kanalı uyuşmuyor.")
    if not (d / ".hls.jsonl").exists():
        _live_gaps(raws, inputs)
        for path in raws:
            _check_live_timeline(path)
    total = math.fsum(q["duration"] for q in inputs)
    listing = d / "liste.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for p in raws), encoding="utf-8")
    segment = _segment_seconds(part_hours, total, size)
    for attempt in range(4):
        metrics.run_ffmpeg(d, "merge", total, [
            "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-f", "concat",
            "-safe", "1", "-i", str(listing), "-map", "0:v:0", "-map", "0:a:0?",
            "-c", "copy", "-f", "segment", "-segment_time", str(segment),
            "-segment_format_options", "movflags=+faststart", "-reset_timestamps", "1",
            str(stage / "video_%02d.mp4")])
        _stage(d, stage)
        videos = sorted(stage.glob("video_*.mp4"), key=lambda p: int(p.stem[6:]))
        outputs = [quality(p) for p in videos]
        if not outputs or any(_stream_signature(q) != _stream_signature(inputs[0]) for q in outputs):
            raise RuntimeError("MP4 ses/görüntü doğrulaması başarısız.")
        try:
            for p, q in zip(videos, outputs):
                upload_limits(q["duration"], p.stat().st_size)
            break
        except ValueError as exc:
            if segment <= 1 or attempt == 3:
                raise LiveGapError("Anahtar kare aralıkları YouTube sınırlarını aşıyor. Ham kayıt korundu.") from exc
            segment //= 2
            for p in videos:
                p.unlink()
    _duration(math.fsum(q["duration"] for q in outputs), total)
    hashes = {}
    for p, q in zip(videos, outputs):
        # Decode both streams to detect damaged frames without producing another media file.
        metrics.run_ffmpeg(d, "decode", q["duration"], ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-filter_threads", "1",
                        "-threads:v", "2", "-threads:a", "1", "-i", str(p),
                        "-map", "0:v:0", "-map", "0:a:0?", "-threads", "1",
                        "-f", "null", "-"])
        with p.open("r+b") as f:
            _sync(f)
        hashes[p.name] = _digest(p)
    tmp = stage / "receipt.tmp"
    with tmp.open("wb") as f:
        _record(f, hashes)
    tmp.replace(receipt)
    listing.unlink(missing_ok=True)
    return _publish(d, stage, hashes)
