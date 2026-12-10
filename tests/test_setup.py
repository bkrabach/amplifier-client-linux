import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from amplifier_desktop.setup import Setup
from amplifier_desktop.startup import Startup, CONTENT


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.launcher = self.root / "amplifier-setup"
        self.launcher.write_text("#!/bin/sh\nexit 0\n")
        self.launcher.chmod(0o700)
        self.setup = Setup(self.launcher)

    def test_exact_owner_flags_and_confirmation_exit(self):
        body = {"schemaVersion": 1, "ok": True, "status": "confirmation-required", "sharedFolderPrivacy": {"mode": 509}}
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 2, json.dumps(body).encode(), b"")) as run:
            self.assertEqual(self.setup.run(), body)
            self.assertEqual(run.call_args.args[0], [str(self.launcher), "--yes", "--json", "--no-open", "--native-client"])
            self.setup.run(make_private=True)
            self.assertEqual(run.call_args.args[0][-1], "--make-shared-private")
            self.assertNotIn("timeout", run.call_args.kwargs)

    def test_unknown_and_failure_are_returned_without_retry(self):
        for code, ok, status in [(2, True, "unknown"), (1, False, "failed")]:
            body = {"schemaVersion": 1, "ok": ok, "status": status}
            with patch("subprocess.run", return_value=subprocess.CompletedProcess([], code, json.dumps(body).encode(), b"")) as run:
                self.assertEqual(self.setup.run()["status"], status)
                self.assertEqual(run.call_count, 1)

    def test_explicit_external_repair_keeps_saved_target_and_stopped_choice(self):
        body = {"schemaVersion": 1, "ok": False, "status": "unknown"}
        home = self.root / "saved data"
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1, json.dumps(body).encode(), b"")) as run:
            self.assertEqual(self.setup.run(repair=True, home=home, no_start=True), body)
            self.assertEqual(run.call_args.args[0], [str(self.launcher), "--yes", "--json", "--no-open", "--native-client",
                             "--repair", "--adopt-existing", "--existing-home", str(home), "--no-start"])
            self.assertEqual(run.call_count, 1)
            self.assertNotIn("timeout", run.call_args.kwargs)
        with patch("subprocess.run") as run, self.assertRaises(ValueError):
            self.setup.run(repair=True, home="relative")
        run.assert_not_called()

    def test_success_requires_explicit_native_completion(self):
        for native, accepted in [(None, False), (False, False), (True, True)]:
            value = {"schemaVersion": 1, "ok": True, "status": "ready", "nativeClient": native}
            with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, json.dumps(value).encode(), b"")):
                if accepted:
                    self.assertEqual(self.setup.run(), value)
                else:
                    with self.assertRaisesRegex(ValueError, "native app setup"):
                        self.setup.run()

    def test_malformed_or_excessive_output_never_becomes_ready(self):
        for code, body in [(0, b"private raw failure"), (0, b"x" * 131073),
                           (1, b'{"schemaVersion":1,"ok":true}'),
                           (0, b'{"schemaVersion":2,"ok":true}')]:
            with patch("subprocess.run", return_value=subprocess.CompletedProcess([], code, body, b"private stderr")):
                with self.assertRaises(ValueError) as error:
                    self.setup.run()
                self.assertNotIn("private", str(error.exception))

    def test_symlink_and_writable_bootstrap_refused(self):
        other = self.root / "alias"
        other.symlink_to(self.launcher)
        with patch("subprocess.run") as run:
            with self.assertRaises(ValueError):
                Setup(other).run()
            self.launcher.chmod(0o777)
            with self.assertRaises(ValueError):
                self.setup.run()
            run.assert_not_called()

    def test_concurrent_setup_never_dispatches(self):
        self.setup._lock.acquire()
        self.addCleanup(self.setup._lock.release)
        with patch("subprocess.run") as run, self.assertRaisesRegex(ValueError, "already running"):
            self.setup.run()
        run.assert_not_called()


class StartupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.startup = Startup(Path(self.temp.name))

    def test_new_default_enabled_background_entry_and_explicit_choice_preserved(self):
        self.assertIsNone(self.startup.enabled())
        self.startup.set(True, new_default=True)
        self.assertTrue(self.startup.enabled())
        self.assertIn("--background", self.startup.path.read_text())
        self.assertEqual(self.startup.path.stat().st_mode & 0o777, 0o600)
        self.startup.set(False)
        self.startup.set(True, new_default=True)
        self.assertFalse(self.startup.enabled())

    def test_foreign_entry_and_alias_are_kept(self):
        self.startup.path.parent.mkdir()
        self.startup.path.write_text("desktop managed choice")
        self.startup.set(True, new_default=True)
        self.assertEqual(self.startup.path.read_text(), "desktop managed choice")
        with self.assertRaises(ValueError):
            self.startup.set(False)
        self.startup.path.unlink()
        self.startup.path.symlink_to(self.startup.path.parent / "absent")
        self.startup.set(True, new_default=True)
        with self.assertRaises(ValueError):
            self.startup.set(False)
        self.assertTrue(self.startup.path.is_symlink())

    def test_other_writable_parent_never_receives_entry(self):
        self.startup.path.parent.mkdir()
        self.startup.path.parent.chmod(0o777)
        with self.assertRaises(ValueError):
            self.startup.set(True)
        self.assertFalse(self.startup.path.exists())
