import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import durable
import updater as u


class Updates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(u.recovery, "_registration"))
        self.base = Path(temp.name)
        self.staged = self.base / ".kickyt-update-abcdefgh"
        self.staged.mkdir()
        self.zip = self.staged / u.ASSET
        with zipfile.ZipFile(self.zip, "w") as package:
            package.writestr("KickYT/KickYT.exe", b"new")
            package.writestr("KickYT/_internal/panel.html", b"new panel")
            package.writestr("KickYT/_internal/KickYT-Recovery.exe", b"helper")
        self.old = "0.1.0"
        self.download = f"{u.WEB}/download/v{u.VERSION}/{u.ASSET}"
        self.asset = {"name": u.ASSET, "size": self.zip.stat().st_size, "state": "uploaded",
                      "browser_download_url": self.download,
                      "digest": "sha256:" + hashlib.sha256(self.zip.read_bytes()).hexdigest()}
        self.info = {"draft": False, "prerelease": False, "tag_name": "v" + u.VERSION,
                     "html_url": u.WEB + "/tag/v" + u.VERSION, "assets": [self.asset]}
        self.release = u._release(self.info, self.old)
        self.exe = self.base / "KickYT.exe"
        self.exe.write_bytes(b"old")
        self.panel = self.base / "_internal/panel.html"
        self.panel.parent.mkdir()
        self.panel.write_bytes(b"old panel")
        self.userdata = self.base / "custom/data"
        self.userdata.mkdir(parents=True)
        (self.base / "config.json").write_text(json.dumps({"data_dir": "custom/data"}))
        (self.userdata / "recording.mp4").write_bytes(b"preserve")
        (self.base / "token.json").write_bytes(b"preserve")
        for name in ("_pending", "_busy", "_message", "_cancelled"):
            p = patch.object(u, name, getattr(u, name))
            p.start()
            self.addCleanup(p.stop)

    def test_reject_foreign_or_unverified_assets(self):
        for fields in ({"prerelease": True}, {"draft": True}, {"html_url": "https://example.org"},
                       {"assets": []}, {"assets": [self.asset, self.asset]},
                       {"assets": [dict(self.asset, digest=None)]},
                       {"assets": [dict(self.asset, browser_download_url="https://example.org")]}):
            with self.subTest(fields), self.assertRaises(ValueError):
                u._release(dict(self.info, **fields), self.old)
        with self.assertRaises(ValueError):
            u._Redirect().redirect_request(u.Request(self.download), None, 302, "", {}, "https://untrusted.invalid")

    def test_no_downgrade(self):
        self.assertIsNone(u._release(self.info))
        self.assertIsNone(u._release(self.info, "999.0.0"))
        self.assertGreater(u._version("1.10.1"), u._version("1.2.1"))
        with self.assertRaises(ValueError):
            u._version("1.2.0-rc")

    def test_archive_checks(self):
        u._verify(self.zip, self.release)
        with zipfile.ZipFile(self.zip, "a") as package:
            package.writestr("KickYT/_internal/../../token.json", b"unsafe")
        with self.assertRaises(ValueError):
            u._verify(self.zip, self.release)
        with self.assertRaises(ValueError):
            u._extract(self.zip, self.staged)
        self.assertEqual((self.base / "token.json").read_bytes(), b"preserve")

    def test_digest_mismatch(self):
        raw = bytearray(self.zip.read_bytes())
        raw[0] ^= 1
        self.zip.write_bytes(raw)
        with self.assertRaises(ValueError):
            u._verify(self.zip, self.release)

    def test_source_and_nonstaged_helper_never_install(self):
        with patch.object(u, "_supported", return_value=False), patch.object(u, "_latest") as api:
            u.startup()
            with self.assertRaises(ValueError):
                u.check()
            self.assertEqual(u.apply_pending(), 1)
            api.assert_not_called()
        with patch.object(u, "_supported", return_value=True), patch.object(u, "BASE", self.base):
            self.assertEqual(u.apply_pending(), 1)

    def test_worker_lock_and_nonstandard_paths(self):
        with patch.object(u, "_supported", return_value=True), patch.object(u, "BASE", self.base), \
                patch.object(u, "_pending", (self.zip, self.release)), patch.object(u.subprocess, "Popen") as spawn:
            with durable.worker_lock(self.userdata):
                self.assertFalse(u.on_idle_exit())
            (self.base / "config.json").write_text('{"data_dir":"_internal/custom"}')
            self.assertFalse(u.on_idle_exit())
            spawn.assert_not_called()

    def test_smoke_failure_restores_binary_and_library(self):
        candidate = u._extract(self.zip, self.staged)
        with patch.object(u, "_run", return_value=self.old.encode()), \
                patch.object(u, "_smoke", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            u._install(self.base, candidate, self.old)
        self.assertEqual(self.exe.read_bytes(), b"old")
        self.assertEqual(self.panel.read_bytes(), b"old panel")
        self.assertEqual((self.base / "token.json").read_bytes(), b"preserve")
        self.assertEqual((self.userdata / "recording.mp4").read_bytes(), b"preserve")

    def test_staged_application_rechecks_digest_and_restarts(self):
        candidate = u._extract(self.zip, self.staged)
        args = ["KickYT.exe", "--apply-update", "42", self.old, self.release.digest]
        with patch.object(u, "_supported", return_value=True), patch.object(u, "BASE", candidate), \
                patch.object(u.sys, "argv", args), patch.object(u, "_wait", return_value=True), \
                patch.object(u, "_authenticate") as verify_signature, patch.object(u, "_open") as latest, \
                patch.object(u, "_run", return_value=self.old.encode()), \
                patch.object(u, "_smoke"), patch.object(u, "_restart") as restart:
            response = latest.return_value.__enter__.return_value
            response.read.return_value = json.dumps(self.info).encode()
            response.status = 200
            with durable.worker_lock(self.userdata):
                self.assertEqual(u.apply_pending(), 1)
            latest.assert_not_called()
            args[-1] = "0"*64
            self.assertEqual(u.apply_pending(), 1)
            restart.assert_not_called()
            args[-1] = self.release.digest
            self.assertEqual(u.apply_pending(), 0)
            restart.assert_called_once_with(self.base)
            latest.assert_called_with(u.API)
            verify_signature.assert_called_once_with(self.release)
        self.assertEqual(self.exe.read_bytes(), b"new")
        self.assertEqual(self.panel.read_bytes(), b"new panel")
        self.assertEqual((self.userdata / "recording.mp4").read_bytes(), b"preserve")
        self.assertEqual((self.base / "token.json").read_bytes(), b"preserve")
        self.assertEqual(next(self.base.glob(".kickyt-backup-*/KickYT.exe")).read_bytes(), b"old")

    def test_automatic_by_default_and_persisted_opt_out(self):
        with patch.object(u, "BASE", self.base), patch.object(u, "_supported", return_value=True), patch.object(u, "check") as check:
            u.startup()
            check.assert_called_once()
            self.assertTrue(u.status()["automatic"])
            u.set_auto(False)
            u.startup()
            check.assert_called_once()
            self.assertFalse(u.status()["automatic"])
            u.set_auto(True)
            self.assertTrue(u.status()["automatic"])
            self.assertEqual(check.call_count, 2)

    def test_stale_cleanup_requires_ownership_and_preserves_data(self):
        with patch.object(u, "BASE", self.base), patch.object(u, "_supported", return_value=True), patch.object(u, "check"):
            u.startup()
            self.assertTrue(self.zip.exists())
            (self.staged / ".kickyt-owned").write_text(self.staged.name)
            config = self.base / "config.json"
            config.write_text(json.dumps({"data_dir": str(self.staged / "user")}))
            u.startup()
            self.assertTrue(self.zip.exists())
            config.write_text("{}")
            u._extract(self.zip, self.staged)
            u.startup()
            self.assertFalse(self.staged.exists())
            self.assertEqual(self.exe.read_bytes(), b"old")

    def test_opt_out_cancels_staged_and_inflight_install(self):
        with patch.object(u, "BASE", self.base), patch.object(u, "_supported", return_value=True), \
                patch.object(u, "_latest", return_value=self.release), \
                patch.object(u, "_download", side_effect=lambda *_: u.set_auto(False)):
            u._check()
            self.assertFalse(u.status()["ready"])
            u._pending = self.zip, self.release
            u.set_auto(False)
            self.assertFalse(u.on_idle_exit())

    def test_power_loss_and_second_interruption_restore_even_without_runtime(self):
        import subprocess
        import sys
        candidate = u._extract(self.zip, self.staged)
        script = """
import os, sys, updater as u
from pathlib import Path
base, candidate = map(Path, sys.argv[1:3])
phase = sys.argv[3]
u._run = lambda *_: b"0.1.0"
u._smoke = lambda *_: os._exit(72)
u.recovery._registration = lambda *_: None
rename = Path.rename
def cut(src, dest):
    result = rename(src, dest)
    if phase == 'missing' and src == base / '_internal':
        os._exit(72)
    if phase == 'mixed' and dest == base / '_internal':
        os._exit(72)
    return result
Path.rename = cut
u._install(base, candidate, "0.1.0")
"""
        for phase in ("missing", "mixed", "swapped"):
            with self.subTest(phase=phase):
                process = subprocess.run([sys.executable, "-c", script, str(self.base), str(candidate), phase],
                                         cwd=Path(u.__file__).parent, timeout=20)
                self.assertEqual(process.returncode, 72)
                pending = self.base / u.recovery.JOURNAL
                record = u.recovery._read(pending)
                backup = self.base / record["backup"]
                if phase == "missing":
                    self.assertFalse(self.panel.parent.exists())
                if phase == "swapped":
                    self.assertEqual(self.exe.read_bytes(), b"new")
                    with patch.object(u.recovery, "finish", side_effect=OSError), self.assertRaises(OSError):
                        u.recovery._recover(backup)
                    self.assertTrue(pending.exists())
                u.recovery._recover(backup)
                u.recovery._recover(backup)
                self.assertFalse(pending.exists())
                self.assertEqual(self.exe.read_bytes(), b"old")
                self.assertEqual(self.panel.read_bytes(), b"old panel")
                self.assertEqual((self.base / "token.json").read_bytes(), b"preserve")
                self.assertEqual((self.userdata / "recording.mp4").read_bytes(), b"preserve")

    def test_recovery_refuses_bad_backup_or_busy_worker(self):
        candidate = u._extract(self.zip, self.staged)
        backup = Path(tempfile.mkdtemp(prefix=u.recovery.PREFIX, dir=self.base))
        u.recovery.prepare(self.base, candidate, backup)
        (self.base / "_internal").rename(backup / "_internal")
        with durable.worker_lock(self.userdata), self.assertRaises(RuntimeError):
            u.recovery._recover(backup)
        (backup / "_internal" / "panel.html").write_text("changed")
        with self.assertRaises(RuntimeError):
            u.recovery._recover(backup)
        self.assertTrue((self.base / u.recovery.JOURNAL).exists())

    def test_manual_backup_pruning_retains_latest_and_changed_files(self):
        candidate = u._extract(self.zip, self.staged)
        with patch.object(u, "_run", return_value=self.old.encode()), patch.object(u, "_smoke"), \
                patch.object(u, "_supported", return_value=True), patch.object(u, "BASE", self.base):
            altered, extra, stale, latest = [u._install(self.base, candidate, self.old) for _ in range(4)]
            (altered / "_internal" / "personal.dat").write_text("preserve")
            (extra / "personal.mp4").write_text("preserve")
            unowned = self.base / ".kickyt-backup-old00000"
            unowned.mkdir()
            self.assertEqual(u.status()["backups"], 4)
            with durable.worker_lock(self.userdata), self.assertRaises(RuntimeError):
                u.prune_backups()
            with patch.object(u, "_pending", True), self.assertRaises(RuntimeError):
                u.prune_backups()
            self.assertEqual(u.prune_backups(), 1)
            self.assertFalse(stale.exists())
            self.assertTrue((latest / "_internal/panel.html").is_file())
            self.assertTrue((extra / "personal.mp4").exists())
            self.assertTrue((altered / "_internal/personal.dat").exists())
            self.assertTrue(unowned.exists())
            self.assertEqual(u.prune_backups(), 0)

    def test_resume_only_when_enabled_and_successful(self):
        with patch.object(u, "BASE", self.base), patch.object(u, "_supported", return_value=True), \
                patch.object(u.subprocess, "Popen") as launch:
            u._restart(self.base)
            self.assertNotIn("--monitor", launch.call_args.args[0])
            u.set_resume(True)
            self.assertTrue(u.status()["resume_monitor"])
            u._restart(self.base)
            self.assertIn("--monitor", launch.call_args.args[0])
            u._restart(self.base, restored=True)
            self.assertNotIn("--monitor", launch.call_args.args[0])
            u.set_resume(False)
            self.assertFalse(u.status()["resume_monitor"])
            with self.assertRaises(ValueError):
                u.set_resume("yes")
