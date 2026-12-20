"""Offline queue admission, retained media paths, and local task diagnostics."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time
import unicodedata

import automation
import durable
import metrics

_FOLDER = re.compile(r"[\w-]+")
_INTERNAL = re.compile(r"video_[0-9]+\.mp4", re.I)
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\..*)?", re.I)


def _title(title):
    title = unicodedata.normalize("NFC", str(title))
    title = "".join(" " if unicodedata.category(c).startswith("C") else c for c in title)
    title = " ".join(re.sub(r'[<>:"/\\|?*]', " ", title).split()).strip(" .")
    title = re.sub(r"\.mp4$", "", title, flags=re.I).strip(" .") or "Yayın"
    if _RESERVED.fullmatch(title) or _INTERNAL.fullmatch(title + ".mp4"):
        title = "Yayın - " + title
    return title


def retained_plan(d, meta):
    """Plan only before the durable cleanup commit. Never overwrite other outputs."""
    title = _title(meta["title"])
    used = {p.name.casefold() for p in d.iterdir()}
    parts = sorted(meta["manifest"], key=lambda name: int(name[6:-4]))
    plan = {}
    # Leave room for clip and overlay suffixes and Windows' common path limit.
    limit = min(155, 223 - len(str(d.resolve()).encode("utf-16-le")) // 2)
    if limit < 32:
        raise ValueError("Kayıt klasörünün yolu çok uzun.")
    for i, internal in enumerate(parts, 1):
        part = f" - Kısım {i:02d}" if len(parts) > 1 else ""
        for n in range(1, 10001):
            suffix = part + (f" ({n})" if n > 1 else "") + ".mp4"
            stem = title.encode()[:limit - len(suffix.encode())].decode(errors="ignore").rstrip(" .")
            name = stem + suffix
            if _RESERVED.fullmatch(name) or _INTERNAL.fullmatch(name):
                name = "Yayın" + suffix
            if name.casefold() not in used:
                used.add(name.casefold())
                plan[internal] = name
                break
        else:
            raise RuntimeError("Boş bir yayın adı bulunamadı.")
    return plan


def _valid_filename(name):
    return (isinstance(name, str) and name.endswith(".mp4") and len(name.encode()) <= 255
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name) and not name.startswith((".", " "))
            and not _RESERVED.fullmatch(name))


def publish_retained(d, meta):
    """Resume a no-clobber move after either a rename or an interrupted link/unlink."""
    plan = meta["retained_names"]
    if (not meta["retain_local"] or not isinstance(plan, dict) or set(plan) != set(meta["manifest"])
            or any(not _valid_filename(n) or _INTERNAL.fullmatch(n) for n in plan.values())
            or len({n.casefold() for n in plan.values()}) != len(plan)):
        raise ValueError("Saklanan dosya adları geçersiz.")
    for key, name in plan.items():
        src, dst = d / key, d / name
        if src.is_symlink() or dst.is_symlink():
            raise ValueError("Saklanan dosya yolu güvenli değil.")
        if dst.exists() and src.exists() and not src.samefile(dst):
            raise FileExistsError("Aynı adlı farklı bir dosya var. Üzerine yazılmadı.")
        if durable._hash(src if src.exists() else dst) != meta["manifest"][key]:
            raise ValueError("Saklanan MP4 özeti değişti. Kaynaklar korundu.")
        if src.exists() and not dst.exists():
            if os.name == "nt":
                src.rename(dst)
            else:
                os.link(src, dst)
        if src.exists():
            if not src.samefile(dst):
                raise ValueError("Saklanan dosya doğrulanamadı.")
            src.unlink()


def editable(meta, name):
    if meta.get("state") != "done" or not _valid_filename(name):
        return False
    names = meta.get("retained_names")
    return name in names.values() if isinstance(names, dict) else bool(_INTERNAL.fullmatch(name))


def _folder(root, name):
    if not isinstance(name, str) or not _FOLDER.fullmatch(name):
        raise ValueError("Görev adı geçersiz.")
    d = root / name
    if (not d.is_dir() or d.is_symlink() or d.is_junction() or d.resolve() != d
            or (d / "meta.json").is_symlink()):
        raise ValueError("Görev klasörü geçersiz.")
    return d


def source_path(root, key):
    import kickyt
    if not isinstance(key, str) or key.count("/") != 1:
        raise ValueError("Geçersiz video seçimi.")
    folder, name = key.split("/")
    if not _valid_filename(name):
        raise ValueError("Geçersiz video adı.")
    d = _folder(Path(root).resolve(), folder)
    path = d / name
    if not path.is_file() or path.resolve() != path or path.is_symlink():
        raise ValueError("Kayıt bulunamadı.")
    meta = kickyt.read_meta(d)
    if not editable(meta, name):
        raise ValueError("Sadece tamamlanmış kayıtlar düzenlenebilir.")
    return path, meta


def admit(cfg, waiting):
    """Pick an admissible job by priority, then age. Selection never contacts the provider."""
    if not waiting:
        return
    root = waiting[0][0].parent
    free = shutil.disk_usage(root).free - automation._gb(cfg, "min_free_gb", 1)
    quota = automation._gb(cfg, "max_storage_gb", 0)
    if quota:
        free = min(free, quota - automation._usage(root))
    probe = None
    for d, meta in sorted(waiting, key=lambda pair: (-pair[1].get("priority", 0), pair[1].get("end_ts", 0))):
        if (d.parent != root or meta.get("selected_privacy") != cfg["privacy"]
                or meta.get("selected_channel") != cfg["channel"] or meta["state"] != "queued"):
            continue
        if meta.get("retry_at", 0) > time.time():
            continue
        part = d / "indiriliyor.part"
        existing = part.stat().st_size if part.is_file() and not part.is_symlink() else 0
        # Match the worker's offline 8 Mbps fallback. The real preflight checks the actual variant again.
        estimate = meta.get("admission_estimate") or int(meta.get("duration", 0) * 2_100_000) + 1_000_000_000
        need = max(0, estimate - existing)
        if need > free:
            # An unknown bitrate is not a reason to wait forever. If no other job
            # fits, allow ONE short candidate through the worker's exact preflight.
            # The worker persists required_total on DiskFull before reading media.
            if (not meta.get("admission_estimate") and free > 0 and free + existing >= 1_000_000_000
                    and (probe is None or need < probe[0])):
                probe = need, d, meta
            if meta.get("waiting_bytes") != need:
                meta.update(waiting_bytes=need, error=f"Disk alanı veya kota bekleniyor. Yaklaşık {need/1e9:.2f} GB gerekli.")
                durable.write_meta(d, meta)
            continue
        if meta.pop("waiting_bytes", None) is not None:
            meta.pop("error", None)
        meta["state"] = "download"
        durable.write_meta(d, meta)
        return
    if probe:
        _, d, meta = probe
        meta.pop("waiting_bytes", None)
        meta.pop("error", None)
        meta["state"] = "download"
        durable.write_meta(d, meta)


def record(db, d, meta, rev, previous):
    """Write only state transitions and significant events, in the job transaction."""
    db.execute("""CREATE TABLE IF NOT EXISTS task_events(
        folder TEXT NOT NULL, revision INTEGER NOT NULL, ts REAL NOT NULL,
        state TEXT NOT NULL, kind TEXT NOT NULL, bytes INTEGER NOT NULL,
        PRIMARY KEY(folder,revision)) WITHOUT ROWID""")
    state = meta["state"]
    if state == "skipped":
        return
    kind = "state"
    if meta.get("priority") != previous.get("priority"):
        kind = "priority"
    elif meta.get("manual_retry") != previous.get("manual_retry"):
        kind = "retry"
    elif meta.get("waiting_bytes") and not previous.get("waiting_bytes"):
        kind = "disk"
    elif meta.get("error") and (meta.get("error") != previous.get("error")
                                or meta.get("upload_retry_at") != previous.get("upload_retry_at")):
        kind = "error"
    elif state == previous.get("state"):
        if len(meta.get("uploaded") or {}) == len(previous.get("uploaded") or {}):
            return
        kind = "receipt"
    size = 0
    if kind == "state" and state in ("ended", "merged"):
        try:
            size = sum(p.stat().st_size for p in d.glob("ham_*.ts" if state == "ended" else "video_*.mp4")
                       if not p.is_symlink() and p.is_file())
        except OSError:
            size = 0
    db.execute("INSERT INTO task_events VALUES(?,?,?,?,?,?)",
               (d.name, rev, time.time(), state, kind, size))


def _retry_state(m):
    state = m.get("state")
    if state == "needs_review":
        prior = m.get("review_phase")
        if (prior in ("verifying", "cleanup") and not m.get("legacy_receipts")
                and durable._valid_ledger(dict(m, state=prior))):
            return prior
        return None
    if not (m.get("error") or m.get("retry_at") or m.get("upload_retry_at")):
        return None
    if state in ("queued", "download", "ended") and not any(
            m.get(k) for k in ("in_flight", "uploaded", "sessions", "manifest")):
        return state
    if state in ("merged", "verifying", "backup", "cleanup") and durable._valid_ledger(m):
        if m.get("in_flight") and not m.get("sessions", {}).get(m["in_flight"], {}).get("uri"):
            return None
        return state
    return None


def _advice(m):
    # Never return raw exception details (they can contain session addresses).
    if m.get("waiting_bytes"):
        return "Diskte yer açın veya depolama kotasını artırın. Uygun görevler sıraya otomatik alınır."
    if m["state"] == "needs_review" and m.get("in_flight"):
        return "YouTube Studio’da hedef kanalı ve videoyu doğrulayın. Kimliği eşleştirmeden tekrar yüklemeyin."
    if not (m.get("error") or m["state"] == "needs_review"):
        return ""
    reason = str(m.get("error") or "").lower()
    if "15 dakika" in reason or "uzun video" in reason:
        return "Kanal iznini panelden kontrol edin. Gerekirse youtube.com/verify üzerinden kanalı doğrulayın."
    if "kota" in reason or "istek sınırı" in reason or "günlük yükleme" in reason:
        return "YouTube sınırının kalkmasını bekleyin. Yeniden denemek kanal kotasını sıfırlamaz."
    if "oturum" in reason or "yeniden giriş" in reason or "hesabı değişti" in reason:
        return "İzlemeyi durdurun. İlk YouTube kanalıyla giriş yapıp izinleri kontrol edin."
    phase = m.get("review_phase", m["state"])
    return {
        "restored":"Kuyruk yedekten kurtarıldı. Studio geçmişini ve yerel dosyaları karşılaştırın.",
        "download":"Ağ bağlantısını ve yayının hâlâ erişilebilir olduğunu kontrol edin.",
        "ended":"Ham kaydı koruyun. Boş alanı, FFmpeg ve FFprobe kurulumunu kontrol edin.",
        "merged":"YouTube oturumunu, kanalın uzun video iznini ve günlük yükleme sınırını kontrol edin.",
        "backup":"Yedek diskin bağlı ve yazılabilir olduğunu kontrol edin.",
        "verifying":"YouTube Studio’da kanal, görünürlük ve işleme durumunu kontrol edin.",
        "cleanup":"Dosyaları ve yedeği geri yükleyin. Doğrulama başarısızsa yerel kayıt korunur.",
    }.get(phase, "Görev kaydını ve kaynak dosyaları kontrol edin. Belirsiz yüklemeyi tekrarlamayın.")


def _history(root, key, page):
    if not (root / durable.DATABASE).is_file():
        return {"tasks": [], "more": False}
    with closing(sqlite3.connect((root / durable.DATABASE).as_uri()+"?mode=ro", uri=True)) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_events'").fetchone()
        if not exists:
            return {"tasks": [], "more": False}
        if key:
            _folder(root, key)
            rows = db.execute("SELECT folder,payload FROM jobs WHERE folder=?", (key,)).fetchall()
        else:
            rows = db.execute("""SELECT folder,payload FROM jobs WHERE state != 'skipped'
                ORDER BY COALESCE((SELECT ts FROM task_events WHERE folder=jobs.folder
                     ORDER BY revision DESC LIMIT 1),0) DESC, folder LIMIT 21 OFFSET ?""", (page*20,)).fetchall()
        tasks = []
        for name, payload in rows[:20]:
            m = json.loads(payload)
            events = db.execute("""SELECT ts,state,kind,bytes FROM task_events WHERE folder=?
                                   ORDER BY revision""", (name,)).fetchall()
            start = events[0][0] if events else None
            end = events[-1][0] if events and m["state"] == "done" else time.time()
            seconds = {}
            sizes = {}
            for i, (stamp, state, _, size) in enumerate(events):
                until = events[i+1][0] if i+1 < len(events) else end
                seconds[state] = seconds.get(state, 0) + max(0, until-stamp)
                if size:
                    sizes[state] = size
            tasks.append(dict(key=name, title=m.get("title") or name, channel=m.get("selected_channel"),
                              state=m["state"], revision=m.get("_revision"), retry=bool(_retry_state(m)),
                              waiting_bytes=m.get("waiting_bytes"), start=start,
                              priority=bool(m.get("priority")), advice=_advice(m),
                              next_attempt=max((m[k] for k in ("upload_retry_at","retry_at","verify_after")
                                                if type(m.get(k)) in (int,float) and time.time()<m[k]<253402300800),default=None),
                              elapsed=max(0,end-start) if start else None, seconds=seconds,
                              raw_bytes=sizes.get("ended"), output_bytes=sizes.get("merged"),
                              count=len(events), events=events[-100:]))
        return {"tasks": tasks, "more": len(rows)>20}


def action(name, data, root):
    root = Path(root).resolve()
    if name == "task-metrics":
        return metrics.snapshot(root)
    if name == "task-eco":
        metrics.set_eco(root, data.get("enabled"))
        return {"ok": True}
    if name == "task-priority":
        d = _folder(root, data.get("key"))
        meta = durable.read_meta(d)
        if (type(data.get("revision")) != int or data["revision"] != meta.get("_revision")
                or meta["state"] != "queued" or type(data.get("enabled")) != bool):
            raise ValueError("Kuyruk değişti. Geçmişi yenileyin.")
        # Only queued jobs are mutable. CAS prevents an overlapping worker
        # admission from being rolled back to queued by the dashboard.
        meta["priority"] = time.time_ns() if data["enabled"] else 0
        durable.write_meta(d, meta)
        return {"ok": True}
    if name == "task-history":
        page = data.get("page", 0)
        if type(page) != int or not 0 <= page <= 100000:
            raise ValueError("Geçersiz sayfa.")
        return _history(root, data.get("key"), page)
    if name != "task-retry":
        raise ValueError("Geçersiz işlem.")
    d = _folder(root, data.get("key"))
    with durable.worker_lock(root):
        meta = durable.read_meta(d)
        if type(data.get("revision")) != int or data["revision"] != meta.get("_revision"):
            raise ValueError("Görev değişti. Geçmişi yenileyin.")
        stage = _retry_state(meta)
        if not stage:
            raise ValueError("Bu görev otomatik onarıma uygun değil. YouTube Studio ve kayıtları kontrol edin.")
        for key in ("error", "retry_at", "upload_retry_at", "verify_after", "verification_started",
                    "waiting_bytes", "review_phase"):
            meta.pop(key, None)
        meta.update(state=stage, manual_retry=meta.get("manual_retry", 0)+1)
        durable.write_meta(d, meta)
    return {"ok":True}
