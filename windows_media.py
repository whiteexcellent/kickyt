"""Build-time only. Fetch one immutable upstream Windows archive and retain its notices."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from urllib.request import Request, urlopen
from zipfile import ZipFile

VERSION = "8.1.1"
PREFIX = f"ffmpeg-{VERSION}-essentials_build"
URL = f"https://github.com/GyanD/codexffmpeg/releases/download/{VERSION}/{PREFIX}.zip"
MANIFEST = ("https://github.com/microsoft/winget-pkgs/blob/master/manifests/g/Gyan/"
            f"FFmpeg/Essentials/{VERSION}/Gyan.FFmpeg.Essentials.installer.yaml")
SHA256 = "6f58ce889f59c311410f7d2b18895b33c03456463486f3b1ebc93d97a0f54541"
TOOLS = ("ffmpeg.exe", "ffprobe.exe")
REQUIRED = {*TOOLS, "FFmpeg-LICENSE.txt", "FFmpeg-SOURCE.txt", "SHA256SUMS.txt"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install(archive, target):
    if digest(archive) != SHA256:
        raise ValueError("FFmpeg ZIP özeti eşleşmedi.")
    if target.exists():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp, ZipFile(archive) as source:
        stage = Path(tmp) / "tools"
        stage.mkdir()
        # Never extract unlisted paths from the ZIP.
        for tool in TOOLS:
            member = source.getinfo(f"{PREFIX}/bin/{tool}")
            if not 0 < member.file_size <= 400 * 1024**2:
                raise ValueError("FFmpeg dosya boyutu geçersiz.")
            with source.open(member) as inp, (stage / tool).open("xb") as out:
                shutil.copyfileobj(inp, out, 1024**2)
        notices = {s.filename.split("/")[-1].lower(): s for s in source.infolist()
                   if s.filename.startswith(PREFIX + "/") and s.filename.count("/") == 1
                   and 0 < s.file_size <= 2 * 1024**2}
        license_file = next((notices[key] for key in ("license", "license.txt", "copying.gplv3")
                             if key in notices), None)
        if not license_file:
            raise ValueError("FFmpeg lisansı bulunamadı.")
        (stage / "FFmpeg-LICENSE.txt").write_bytes(source.read(license_file))
        for key in ("readme", "readme.txt", "readme.md"):
            if key in notices:
                (stage / "FFmpeg-README.txt").write_bytes(source.read(notices[key]))
                break
        (stage / "FFmpeg-SOURCE.txt").write_text(
            f"FFmpeg {VERSION} Essentials for Windows x64 by Gyan Doshi.\n"
            "Unmodified ffmpeg.exe and ffprobe.exe, distributed as separate command-line programs.\n"
            "Copyright (c) the FFmpeg developers and contributors. See FFmpeg-LICENSE.txt.\n"
            f"Distribution: {URL}\nSHA-256: {SHA256}\nChecksum reference: {MANIFEST}\n"
            f"FFmpeg source: https://ffmpeg.org/releases/ffmpeg-{VERSION}.tar.xz\n"
            "Build details, libraries and sources: https://www.gyan.dev/ffmpeg/builds/\n"
            "To display the build configuration run ffmpeg.exe -buildconf.\n",
            encoding="utf-8")
        (stage / "SHA256SUMS.txt").write_text(
            "".join(f"{digest(stage / t)}  {t}\n" for t in TOOLS), encoding="ascii")
        stage.rename(target)


def _youtube_schema(document):
    """Keep the service routes used by the desktop client and their transitive models."""
    if document.get("id") != "youtube:v3":
        raise ValueError("Beklenmeyen YouTube API tanımı.")
    routes = {"channels": ("list",), "playlists": ("list",), "playlistItems": ("list", "insert"),
              "videos": ("list", "insert"), "thumbnails": ("set",)}
    resources = document["resources"]
    selected = {}
    for name, methods in routes.items():
        resource = resources[name]
        selected[name] = dict(resource, methods={k: resource["methods"][k] for k in methods})
    schemas = document["schemas"]
    used = {}
    pending = [selected, document["parameters"]]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            ref = value.get("$ref")
            if ref and ref not in used:
                used[ref] = schemas[ref]
                pending.append(used[ref])
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return dict(document, resources=selected, schemas=used)


def trim_discovery(runtime):
    """The bundled API client only uses the static YouTube v3 discovery document."""
    folder = runtime / "googleapiclient/discovery_cache/documents"
    if not (folder / "youtube.v3.json").is_file():
        raise ValueError("YouTube API tanımı pakette yok.")
    path = folder / "youtube.v3.json"
    original = path.read_bytes()
    compact = json.dumps(_youtube_schema(json.loads(original)), separators=(",", ":")).encode()
    removed = max(0, len(original) - len(compact))
    if removed:
        path.write_bytes(compact)
    for doc in folder.glob("*.json"):
        if doc.name != "youtube.v3.json":
            removed += doc.stat().st_size
            doc.unlink()
    print(f"Removed {removed} bytes of unused Google API discovery schemas.")


def install_trust(runtime):
    # A plain filename also works with Windows tools that expand %VAR% paths.
    from importlib.resources import files
    root = files("sigstore._store").joinpath("https%3A%2F%2Ftuf-repo-cdn.sigstore.dev", "trusted_root.json")
    with (runtime / "sigstore-production.json").open("xb") as dst:
        dst.write(root.read_bytes())


def main():
    runtime = Path("dist/KickYT/_internal")
    trim_discovery(runtime)
    install_trust(runtime)
    target = Path("dist/KickYT/_internal/tools")
    cached = os.getenv("KICKYT_FFMPEG_ZIP")
    if cached:
        return install(Path(cached), target)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "ffmpeg.zip"
        with urlopen(Request(URL, headers={"User-Agent": "KickYT-Windows-build"}), timeout=180) as r, \
                archive.open("xb") as out:
            if not r.geturl().startswith("https://") or r.status != 200:
                raise RuntimeError("FFmpeg indirilemedi.")
            while chunk := r.read(1024**2):
                if out.tell() + len(chunk) > 300 * 1024**2:
                    raise RuntimeError("FFmpeg ZIP boyutu sınırı aşıldı.")
                out.write(chunk)
        install(archive, target)


if __name__ == "__main__":
    main()
