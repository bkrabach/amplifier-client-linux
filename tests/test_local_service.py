import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from amplifier_desktop.local_service import LocalService


class LocalServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.launcher = self.root / "bin/amplifier"
        self.launcher.parent.mkdir()
        self.launcher.write_text("#!/bin/sh\nexit 0\n")
        self.launcher.chmod(0o700)
        self.record()
        self.service = LocalService(self.root)

    def record(self, **changes):
        value = {"schemaVersion": 1, "kind": "packaged-posix-host", "phase": "complete",
                 "root": str(self.root), "home": str(self.root / "app"),
                 "launcher": str(self.launcher),
                 "launcherSha256": hashlib.sha256(self.launcher.read_bytes()).hexdigest(), **changes}
        path = self.root / "consumer-installation.json"
        path.write_text(json.dumps(value))
        path.chmod(0o600)
        return path

    def state(self, ready=True, **changes):
        value = {"schemaVersion": 1, "ok": ready, "root": str(self.root),
                 "home": str(self.root / "app"),
                 "launcher": str(self.service.launcher),
                 "service": {"registered": True, "ready": ready,
                             "health": {"service": "running" if ready else "stopped"}},
                 "network": {"origin": "https://localhost:8765"}}
        value.update(changes)
        return value

    def test_start_reuses_confirmed_running_service(self):
        with patch.object(self.service, "_command", return_value=self.state()) as command:
            self.assertTrue(self.service.start()["ok"])
        command.assert_called_once_with(["--consumer-setup-observe"], read_only=True)

    def test_start_stopped_service_through_canonical_owner_then_observe(self):
        with patch.object(self.service, "_command", side_effect=[self.state(False), {}, self.state()]) as command:
            self.assertTrue(self.service.start()["ok"])
        self.assertEqual([call.args[0] for call in command.call_args_list],
                         [["--consumer-setup-observe"], ["service", "start", "--json"],
                          ["--consumer-setup-observe"]])

    def test_unknown_registration_never_starts(self):
        state = self.state(False)
        state["service"]["registered"] = False
        with patch.object(self.service, "_command", return_value=state) as command:
            with self.assertRaises(ValueError):
                self.service.start()
        self.assertEqual(command.call_count, 1)
        self.assertFalse(self.service.managed)

    def test_uncertain_start_retains_local_quit_responsibility(self):
        with patch.object(self.service, "_command", side_effect=[self.state(False), ValueError("outcome unknown")]):
            with self.assertRaisesRegex(ValueError, "unknown"):
                self.service.start()
        self.assertTrue(self.service.managed)

    def test_another_installation_is_not_accepted(self):
        for changes in [{"root": "/another"}, {"launcher": "/another/bin/amplifier-unified"},
                        {"schemaVersion": 2}, {"ok": "true"}]:
            with self.subTest(changes=changes), patch.object(self.service, "_command", return_value=self.state(**changes)):
                with self.assertRaises(ValueError):
                    self.service.observe()

    def test_ok_alone_does_not_authorize_running_claim(self):
        value = self.state()
        value["service"]["ready"] = False
        with patch.object(self.service, "_command", return_value=value), self.assertRaises(ValueError):
            self.service.start()

    def test_stop_uses_exit_status_then_passive_observation(self):
        with patch.object(self.service, "_command", side_effect=[self.state(), None, self.state(False)]) as command:
            self.assertFalse(self.service.stop()["ok"])
        self.assertEqual(command.call_args_list[1].args[0], ["service", "stop"])
        self.assertEqual(command.call_args_list[1].kwargs, {"structured": False})

    def test_stop_does_not_claim_success_while_still_running(self):
        with patch.object(self.service, "_command", side_effect=[self.state(), None, self.state()]) as command:
            with self.assertRaisesRegex(ValueError, "not confirmed"):
                self.service.stop()
        self.assertEqual(command.call_count, 3)

    def test_already_stopped_no_second_stop(self):
        with patch.object(self.service, "_command", return_value=self.state(False)) as command:
            self.service.stop()
        self.assertTrue(all(call.args[0] == ["--consumer-setup-observe"] for call in command.call_args_list))

    def test_restart_must_confirm_health(self):
        with patch.object(self.service, "_command", side_effect=[self.state(), {}, self.state(False)]):
            with self.assertRaisesRegex(ValueError, "not confirmed"):
                self.service.restart()

    def test_http_mode_requires_exact_loopback_and_explicit_observation(self):
        valid = self.state(network={"origin": "http://127.0.0.1:8451", "mode": "retained-loopback-http"})
        with patch.object(self.service, "_command", return_value=valid):
            self.assertEqual(self.service.observe()["network"]["origin"], "http://127.0.0.1:8451")
        for network in [{"origin": "http://127.0.0.1:8451"},
                        {"origin": "http://host.example", "mode": "retained-loopback-http"}]:
            with patch.object(self.service, "_command", return_value=self.state(network=network)):
                with self.assertRaises(ValueError):
                    self.service.observe()

    def test_issued_effects_wait_for_completion_without_outer_timeout(self):
        for action in ("start", "stop", "restart", "check", "update"):
            process = Mock(returncode=0)
            process.communicate.return_value = (b'{"ok":true}', b'')
            before = self.state(action != "start")
            after = self.state(action != "stop")
            with self.subTest(action=action), patch.object(self.service, "_observe", side_effect=[before, after]), \
                    patch("subprocess.Popen", return_value=process) as spawn:
                if action in {"check", "update"}:
                    self.assertTrue(self.service.maintenance(action)["ok"])
                else:
                    self.assertEqual(getattr(self.service, action)(), after)
                spawn.assert_called_once()
                process.communicate.assert_called_once_with()
                process.kill.assert_not_called()
                process.terminate.assert_not_called()
                self.assertIsNone(self.service._pending)

    def test_read_timeout_retains_child_and_blocks_effect_until_read_settles(self):
        process = Mock()
        process.communicate.side_effect = subprocess.TimeoutExpired("fixture", 120)
        process.poll.return_value = None
        with patch("subprocess.Popen", return_value=process) as spawn:
            with self.assertRaisesRegex(ValueError, "not finished"):
                self.service.observe()
            with self.assertRaisesRegex(ValueError, "still running"):
                self.service.stop()
        spawn.assert_called_once()
        process.communicate.assert_called_once_with(timeout=120)
        process.kill.assert_not_called()
        process.terminate.assert_not_called()
        process.poll.return_value = 0
        process.communicate.side_effect = None
        process.communicate.return_value = (b'{}', b'')
        completed = Mock(returncode=0)
        completed.communicate.return_value = (json.dumps(self.state(False)).encode(), b'')
        with patch("subprocess.Popen", return_value=completed) as spawn:
            self.assertFalse(self.service.stop()["ok"])
        # The old read was drained; the confirmed stopped state needs no Stop.
        self.assertEqual(spawn.call_count, 2)
        self.assertTrue(all(call.args[0] == [str(self.launcher), "--consumer-setup-observe"]
                            for call in spawn.call_args_list))
        self.assertIsNone(self.service._pending)

    def test_explicit_status_read_keeps_its_timeout(self):
        process = Mock(returncode=0)
        process.communicate.return_value = (b'{"ok":true}', b'')
        with patch.object(self.service, "_observe", return_value=self.state()), \
                patch("subprocess.Popen", return_value=process):
            self.assertTrue(self.service.maintenance("status")["ok"])
        process.communicate.assert_called_once_with(timeout=120)

    def test_passive_health_and_maintenance_share_one_locked_observation(self):
        healthy, status = self.state(), {"ok": True, "maintenance": {"updates": {}}}
        def command(args, **kwargs):
            self.assertTrue(self.service._lock.locked())
            self.assertTrue(kwargs["read_only"])
            return healthy if args == ["--consumer-setup-observe"] else status
        with patch.object(self.service, "_command", side_effect=command) as run:
            self.assertEqual(self.service.observe_maintenance(), (healthy, status))
        self.assertEqual([call.args[0] for call in run.call_args_list],
                         [["--consumer-setup-observe"], ["service", "status", "--json"]])

    def test_passive_status_failure_keeps_health_and_stopped_health_needs_no_status(self):
        healthy = self.state()
        for failure in (ValueError("unknown"), OSError("unavailable"), {"ok": "true"}):
            with self.subTest(failure=failure), \
                    patch.object(self.service, "_command", side_effect=[healthy, failure]) as run:
                self.assertEqual(self.service.observe_maintenance(), (healthy, None))
                self.assertEqual(run.call_count, 2)
        stopped = self.state(False)
        with patch.object(self.service, "_command", return_value=stopped) as run:
            self.assertEqual(self.service.observe_maintenance(), (stopped, None))
        run.assert_called_once_with(["--consumer-setup-observe"], read_only=True)

    def test_passive_read_does_not_cache_authority_for_later_update(self):
        with patch.object(self.service, "_command", side_effect=[self.state(), {"ok": True}, self.state(False)]) as run:
            self.service.observe_maintenance()
            with self.assertRaisesRegex(ValueError, "Start Amplifier"):
                self.service.maintenance("update")
        self.assertEqual([call.args[0] for call in run.call_args_list],
                         [["--consumer-setup-observe"], ["service", "status", "--json"], ["--consumer-setup-observe"]])

    def test_launcher_not_writable_by_other_users(self):
        self.service.launcher.chmod(0o777)
        with patch("subprocess.Popen") as spawn, self.assertRaises(ValueError):
            self.service.observe()
        spawn.assert_not_called()

    def test_actual_launcher_argv_and_empty_stop_output(self):
        self.service.launcher.write_text("#!/bin/sh\n[ \"$1\" = service ] && [ \"$2\" = stop ] && [ \"$#\" = 2 ]\n")
        self.record()
        self.service._command(["service", "stop"], structured=False)

    def test_current_and_legacy_names_come_only_from_record(self):
        self.assertEqual(self.service.launcher, self.launcher)
        old = self.launcher.with_name("amplifier-unified")
        old.write_bytes(self.launcher.read_bytes())
        old.chmod(0o700)
        # Both names may exist. Only the private record selects one.
        self.record(launcher=str(old))
        self.assertEqual(self.service.launcher, old)
        old.unlink()
        with patch("subprocess.Popen") as run, self.assertRaises(OSError):
            self.service.observe()
        run.assert_not_called()
        self.assertTrue(self.launcher.exists())

    def test_missing_foreign_or_changed_record_never_tries_another_command(self):
        for changes in [{"launcher": "/usr/bin/python3"}, {"root": "/another"},
                        {"phase": "prepared"}, {"launcherSha256": "0" * 64}]:
            with self.subTest(changes=changes):
                self.record(**changes)
                with patch("subprocess.Popen") as run, self.assertRaises(ValueError):
                    self.service.observe()
                run.assert_not_called()
        self.record().unlink()
        self.assertFalse(self.service.available())
        self.assertIsNotNone(self.service.issue)

    def test_record_alias_and_public_permissions_refuse_without_repair(self):
        path = self.record()
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.service.observe()
        path.unlink()
        path.symlink_to(self.launcher)
        with self.assertRaises(OSError):
            self.service.observe()
        self.assertTrue(path.is_symlink())

    def test_default_roots_are_discovered_without_choosing_between_installations(self):
        with patch("pathlib.Path.home", return_value=self.root):
            service = LocalService()
            self.assertEqual(service.root, self.root / ".local/share/amplifier")
            self.assertFalse(service.available())
            self.assertIsNone(service.issue)
            legacy = self.root / ".local/share/amplifier-unified"
            legacy.mkdir(parents=True)
            self.assertEqual(service.root, legacy)
            (legacy.parent / "amplifier").mkdir()
            self.assertFalse(service.available())
            self.assertIn("More than one", service.issue)

    def test_maintenance_is_one_canonical_request_and_preserves_unknown_receipt(self):
        unknown = {"ok": False, "status": "unknown", "accepted": None, "completed": False,
                   "id": "original-request", "message": "Read service status before trying again."}
        for action, command in [("check", ["update", "--check", "--json"]),
                                ("update", ["update", "--json"]),
                                ("status", ["service", "status", "--json"])]:
            with self.subTest(action=action), patch.object(self.service, "_command", side_effect=[self.state(), unknown]) as run:
                self.assertEqual(self.service.maintenance(action), unknown)
                self.assertEqual([call.args[0] for call in run.call_args_list], [["--consumer-setup-observe"], command])

    def test_stopped_updates_need_start_and_repair_is_not_a_service_update(self):
        for action in ("check", "update"):
            with patch.object(self.service, "_command", return_value=self.state(False)) as run:
                with self.assertRaisesRegex(ValueError, "Start Amplifier"):
                    self.service.maintenance(action)
                self.assertEqual(run.call_count, 1)
        with patch.object(self.service, "_command") as run, self.assertRaises(ValueError):
            self.service.maintenance("repair")
        run.assert_not_called()

    def test_bound_identity_changes_are_refused_before_lifecycle_effect(self):
        original = self.state()
        self.service.expected_binding = self.service.binding(original)
        for changes in [{"home": str(self.root / "other")},
                        {"network": {"origin": "https://elsewhere.example"}},
                        {"network": {"origin": "https://localhost:8765", "caFingerprint": "new-root"}}]:
            for command in (self.service.start, self.service.stop, self.service.restart):
                with self.subTest(changes=changes, command=command.__name__), \
                        patch.object(self.service, "_command", return_value=self.state(**changes)) as run:
                    with self.assertRaisesRegex(ValueError, "installation changed"):
                        command()
                    run.assert_called_once_with(["--consumer-setup-observe"], read_only=True)


if __name__ == "__main__":
    unittest.main()
