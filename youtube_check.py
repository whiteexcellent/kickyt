"""One private, synthetic transfer per installation. No arguments means offline."""
import argparse
from contextlib import closing
import json
import logging
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time

import durable
import kickyt


class CheckError(Exception):
    """Only fixed, non-sensitive messages belong in this exception."""


def _account():
    try:
        token = json.loads(kickyt.TOKEN.read_text(encoding="utf-8"))
        required = ("kickyt_account", "refresh_token", "client_id", "client_secret")
        if (not isinstance(token, dict) or not isinstance(token.get("scopes"), list)
                or not all(isinstance(token.get(k), str) and token[k].strip() for k in required)
                or not all(scope in token["scopes"] for scope in kickyt.SCOPES)):
            raise ValueError
        if kickyt.SECRETS.exists():
            installed = json.loads(kickyt.SECRETS.read_text(encoding="utf-8"))["installed"]
            if installed["client_id"] != token["client_id"]:
                raise ValueError
        return token["kickyt_account"]
    except (OSError, ValueError, KeyError, TypeError):
        raise CheckError("YouTube oturumu eksik veya geçersiz. Panelden yeniden giriş yapın.") from None


def _sample(folder):
    path = folder / "sample.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-n",
        "-f", "lavfi", "-i", "testsrc2=s=640x360:r=60",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", "4", "-threads", "2", "-c:v", "libx264", "-preset", "veryfast",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(path)
    ], check=True, timeout=90, capture_output=True)
    if not 0 < path.stat().st_size < 8 * 1024**2:
        raise CheckError("Deneme dosyası beklenen boyutta değil.")
    return path


def _status(yt, account, video):
    response = yt.videos().list(
        part="snippet,status,processingDetails", id=video,
        fields="items(id,snippet/channelId,status(privacyStatus,uploadStatus),processingDetails/processingStatus)"
    ).execute()
    items = response.get("items", [])
    if not items:
        return False
    if len(items) != 1 or items[0].get("id") != video or items[0].get("snippet", {}).get("channelId") != account:
        raise CheckError("Video kimliği veya sahibi doğrulanamadı. YouTube Studio'yu kontrol edin.")
    status = items[0].get("status", {})
    if status.get("privacyStatus") != "private":
        raise CheckError("Gizlilik doğrulanamadı. YouTube Studio'da görünürlüğü hemen kontrol edin.")
    uploaded = status.get("uploadStatus")
    processed = items[0].get("processingDetails", {}).get("processingStatus")
    if uploaded in ("failed", "rejected", "deleted") or processed in ("failed", "terminated"):
        raise CheckError("YouTube videoyu işleyemedi. YouTube Studio'yu kontrol edin.")
    return uploaded == "processed" and processed == "succeeded"


def _check(db, upload, attempts=13):
    account = _account()
    db.execute("PRAGMA synchronous=FULL")
    db.execute("""CREATE TABLE IF NOT EXISTS receipt(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), owner TEXT NOT NULL,
        video TEXT, confirmed_at INTEGER)""")
    row = db.execute("SELECT owner, video FROM receipt").fetchone()
    if row and row[0] != account:
        raise CheckError("İlk denemede kullanılan YouTube hesabıyla yeniden giriş yapın.")
    if row and not row[1]:
        raise CheckError("Önceki yüklemenin sonucu belirsiz. Tekrar gönderilmedi. Studio'yu kontrol edin.")
    if not row and not upload:
        raise CheckError("Doğrulanacak yükleme bulunamadı.")
    yt = kickyt.youtube_client()
    channels = yt.channels().list(part="id", mine=True).execute().get("items", [])
    if len(channels) != 1 or channels[0].get("id") != account:
        raise CheckError("Bağlı YouTube kanalı kayıtlı hesapla eşleşmiyor.")
    if not row:
        with tempfile.TemporaryDirectory() as work:
            sample = _sample(Path(work))
            # Commit intent before the first insert. A crash without receipt never authorizes a replay.
            with db:
                db.execute("INSERT INTO receipt(singleton,owner) VALUES(1,?)", (account,))
            cfg = {"privacy": "private", "category_id": "22", "tags": [], "_durable_upload": True,
                   "_upload_retry_limit": 3}
            video = kickyt.upload_file(yt, sample, "KickYT gizli aktarım denemesi", cfg,
                                       "Dört saniyelik sentetik ses ve görüntü testi.")
            if not isinstance(video, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", video):
                raise CheckError("YouTube kimliği alınamadı. Studio'yu kontrol edin.")
            with db:
                db.execute("UPDATE receipt SET video=? WHERE singleton=1", (video,))
    else:
        video = row[1]
    for i in range(attempts):
        if i:
            time.sleep(10)
        if _status(yt, account, video):
            with db:
                db.execute("UPDATE receipt SET confirmed_at=? WHERE singleton=1", (int(time.time()),))
            return True
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description="KickYT gizli aktarım kontrolü", allow_abbrev=False)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--upload-private", action="store_true", help="Bir adet gerçek, gizli deneme videosu yükle.")
    options.add_argument("--verify", action="store_true", help="Mevcut denemenin sonucunu YouTube'dan oku.")
    args = parser.parse_args(argv)
    # This standalone CLI must not echo HTTP errors containing signed upload URLs.
    previous = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        if not (args.upload_private or args.verify):
            _account()
            if not shutil.which("ffmpeg"):
                raise CheckError("FFmpeg bulunamadı.")
            print("Yerel ön kontrol geçti. YouTube bağlantısı denenmedi ve video yüklenmedi.")
            return 0
        config = kickyt.BASE / "config.json"
        cfg = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
        root = kickyt.BASE / cfg.get("data_dir", kickyt.DEFAULTS["data_dir"])
        ledger = kickyt.BASE / "youtube-check.sqlite3"
        if args.verify and not ledger.is_file():
            raise CheckError("Doğrulanacak deneme bulunamadı.")
        with durable.worker_lock(root), closing(sqlite3.connect(ledger)) as db:
            if _check(db, args.upload_private, 1 if args.verify else 13):
                print("Doğrulandı. Video doğru kanalda, gizli ve YouTube işlemesi tamamlandı.")
                return 0
            print("İşleme henüz doğrulanmadı. Daha sonra --verify ile tekrar kontrol edin.")
            return 2
    except CheckError as error:
        print(str(error))
        return 1
    except Exception as error:
        print(f"Deneme doğrulanamadı ({type(error).__name__}). İzlemeyi durdurun ve Studio'yu kontrol edin.")
        return 1
    finally:
        logging.disable(previous)


if __name__ == "__main__":
    raise SystemExit(main())
