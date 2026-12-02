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
        self.service = LocalService(self.root)
        self.service.launcher.parent.mkdir()
        self.service.launcher.write_text("#!/bin/sh\nexit 0\n")
        self.service.launcher.chmod(0o700)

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
        command.assert_called_once_with(["--consumer-setup-observe"])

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

    def test_command_timeout_does_not_kill_or_repeat_effect(self):
        process = Mock()
        process.communicate.side_effect = subprocess.TimeoutExpired("fixture", 120)
        process.poll.return_value = None
        with patch("subprocess.Popen", return_value=process) as spawn:
            with self.assertRaisesRegex(ValueError, "not finished"):
                self.service._command(["service", "stop"], structured=False)
            with self.assertRaisesRegex(ValueError, "still running"):
                self.service._command(["service", "stop"], structured=False)
        spawn.assert_called_once()
        process.kill.assert_not_called()
        process.terminate.assert_not_called()

    def test_launcher_not_writable_by_other_users(self):
        self.service.launcher.chmod(0o777)
        with patch("subprocess.Popen") as spawn, self.assertRaises(ValueError):
            self.service.observe()
        spawn.assert_not_called()

    def test_actual_launcher_argv_and_empty_stop_output(self):
        self.service.launcher.write_text("#!/bin/sh\n[ \"$1\" = service ] && [ \"$2\" = stop ] && [ \"$#\" = 2 ]\n")
        self.service._command(["service", "stop"], structured=False)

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
                    run.assert_called_once_with(["--consumer-setup-observe"])


if __name__ == "__main__":
    unittest.main()
