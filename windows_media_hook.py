"""PyInstaller runtime hook. Do not write environment changes outside this process."""
import os
import sys


def _media_path():
    root = os.path.join(sys._MEIPASS, "tools")
    if not all(os.path.isfile(os.path.join(root, f)) for f in ("ffmpeg.exe", "ffprobe.exe")):
        raise RuntimeError("KickYT media tools missing. Restore the complete application folder.")
    prefix = root + os.pathsep
    if not os.environ.get("PATH", "").startswith(prefix):
        os.environ["PATH"] = prefix + os.environ.get("PATH", "")


_media_path()
del _media_path
