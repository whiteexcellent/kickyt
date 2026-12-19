import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import windows_smoke as smoke
import windows_media as media
import updater


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dist = Path(tmp.name)
        self.root = self.dist / "KickYT"
        for name in smoke.REQUIRED | {"_internal/deps/.metadata", "_internal/library.dll"}:
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"fixture")

    def test_panel_probe_uses_real_local_http_and_restores_port(self):
        import ui
        original = ui.PORT
        with patch.object(ui, "BASE", self.dist), \
                patch.object(ui.kickyt, "TOKEN", self.dist / "token.json"), \
                patch.object(ui.kickyt, "SECRETS", self.dist / "client_secret.json"):
            smoke.probe_ui(ui)
            self.assertEqual(ui.PORT, original)
            with patch.object(ui, "panel_bytes", return_value=b"p2mount"), self.assertRaises(RuntimeError):
                smoke.probe_ui(ui)
            self.assertEqual(ui.PORT, original)

    def test_stable_tag_only(self):
        smoke.require_tag("v1.2.3", "1.2.3")
        for tag in ["main", "v1.2.4", "v1.2.3-rc1", "v01.2.3", "v1.2.3\n"]:
            with self.assertRaises(ValueError):
                smoke.require_tag(tag, "1.2.3")

    def test_reject_profile_or_incomplete_build(self):
        for name in ("token.json", "config.json", "_internal/client_secret.json", "worker.out"):
            path = self.root / name
            path.write_bytes(b"data")
            with self.assertRaises(ValueError):
                smoke.bundle(self.root, self.dist / smoke.ASSET)
            path.unlink()
        (self.root / "_internal/overlay.html").unlink()
        with self.assertRaises(ValueError):
            smoke.bundle(self.root, self.dist / smoke.ASSET)

    def test_packaged_smoke_and_checksum(self):
        calls = []
        def fake(args, **kwargs):
            self.assertTrue(Path(args[0]).is_file())
            self.assertNotEqual(Path(args[0]).parent, self.root)
            calls.append(args[1:])
            return subprocess.CompletedProcess(args, 1, b"", b"config.json")
        with patch.object(subprocess, "run", side_effect=fake), \
                patch.object(subprocess, "check_output", return_value=updater.VERSION.encode()):
            smoke.package(self.dist)
        self.assertEqual(calls, [["--self-test"], ["--recover"], ["--smoke-test"], ["--streamlink", "--version"], ["--worker"]])
        package = self.dist / smoke.ASSET
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        self.assertEqual((self.dist / (smoke.ASSET + ".sha256")).read_bytes(),
                         f"{digest}  {smoke.ASSET}\n".encode())
        with ZipFile(package) as z:
            self.assertIsNone(z.testzip())
            self.assertIn("KickYT/_internal/deps/.metadata", z.namelist())
        with self.assertRaises(FileExistsError):
            smoke.package(self.dist)

    def test_version_or_worker_failure_blocks_export(self):
        with patch.object(subprocess, "check_output", return_value=b"wrong"), self.assertRaises(RuntimeError):
            smoke.package(self.dist)
        with patch.object(subprocess, "check_output", return_value=updater.VERSION.encode()), \
                patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"", b"")), \
                self.assertRaises(RuntimeError):
            smoke.package(self.dist)
        self.assertEqual(list(self.dist.iterdir()), [self.root])


class MediaDistributionTests(unittest.TestCase):
    def test_archive_pin_and_selective_extract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "tools.zip"
            target = root / "tools"
            with ZipFile(archive, "w") as z:
                for tool in media.TOOLS:
                    z.writestr(f"{media.PREFIX}/bin/{tool}", b"binary")
                z.writestr(f"{media.PREFIX}/LICENSE", b"license")
                z.writestr(f"{media.PREFIX}/README.txt", b"readme")
                z.writestr(f"{media.PREFIX}/bin/ffplay.exe", b"unrelated")
                z.writestr("../bad.exe", b"bad")
            with self.assertRaises(ValueError):
                media.install(archive, target)
            self.assertFalse(target.exists())
            with patch.object(media, "SHA256", media.digest(archive)):
                media.install(archive, target)
                with self.assertRaises(FileExistsError):
                    media.install(archive, target)
            self.assertTrue(media.REQUIRED.issubset({p.name for p in target.iterdir()}))
            self.assertFalse((root / "bad.exe").exists())
            self.assertFalse((target / "ffplay.exe").exists())
            self.assertEqual((target / "FFmpeg-LICENSE.txt").read_bytes(), b"license")
            (target / "ffmpeg.exe").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "değişti"):
                smoke._check_tools(target)

    def test_license_required_and_temporary_files_cleaned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "tools.zip"
            with ZipFile(archive, "w") as z:
                for tool in media.TOOLS:
                    z.writestr(f"{media.PREFIX}/bin/{tool}", b"binary")
            with patch.object(media, "SHA256", media.digest(archive)), self.assertRaises(ValueError):
                media.install(archive, root / "tools")
            self.assertEqual(list(root.iterdir()), [archive])

    def test_runtime_path_without_global_dependency(self):
        import runpy
        import os
        import sys
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, "_MEIPASS", tmp, create=True), \
                patch.dict(os.environ, {"PATH": "original"}):
            hook = Path(__file__).with_name("windows_media_hook.py")
            with self.assertRaises(RuntimeError):
                runpy.run_path(str(hook))
            target = Path(tmp) / "tools"
            target.mkdir()
            for tool in media.TOOLS:
                (target / tool).touch()
            for _ in range(2):
                runpy.run_path(str(hook))
            self.assertEqual(os.environ["PATH"], str(target) + os.pathsep + "original")
