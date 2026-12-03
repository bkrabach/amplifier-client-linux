"""Native setup adapter in its own GTK process; no real service is installed."""
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

from amplifier_desktop.connections import Connection
from amplifier_desktop.local_service import LocalService
from amplifier_desktop.setup import Setup
from amplifier_desktop.startup import Startup
from amplifier_desktop.tray import ITEM, MENU
from amplifier_desktop.ui import Amplifier, Gio, GLib
from native_workspace import Handler, spin


class NativeSetupTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        self.installed = self.root / "installed"
        self.launcher = self.installed / "bin/amplifier-unified"
        self.launcher.parent.mkdir(parents=True)
        self.state = {"schemaVersion": 1, "ok": True, "kind": "fresh", "status": "ready", "nativeClient": True,
                      "root": str(self.installed), "home": str(self.installed / "app"),
                      "launcher": str(self.launcher), "network": {"origin": self.address,
                      "mode": "retained-loopback-http"},
                      "service": {"registered": True, "ready": True, "health": {"service": "running"}}}
        self.state_path = self.installed / "state.json"
        self.state_path.write_text(json.dumps(self.state))
        self.launcher.write_text("#!/usr/bin/python3\nimport pathlib,sys\np=pathlib.Path(__file__).parent.parent\n"
                                 "assert sys.argv[1:] == ['--consumer-setup-observe']\n"
                                 "print((p/'state.json').read_text())\n")
        self.launcher.chmod(0o700)
        self.bootstrap = self.root / "amplifier-setup"
        self.bootstrap.write_text("#!/usr/bin/python3\nimport pathlib,sys\np=pathlib.Path(__file__).parent\n"
                                 "assert sys.argv[1:] == ['--yes','--json','--no-open','--native-client']\n"
                                 "print((p/'installed/state.json').read_text())\n")
        self.bootstrap.chmod(0o700)
        self.local = LocalService(self.root / "absent")
        self.app = Amplifier(config_root=self.root / "config/amplifier-desktop", data_root=self.root / "website",
                             local=self.local, setup=Setup(self.bootstrap), startup=Startup(self.root / "config"))
        self.app.set_application_id("io.github.bkrabach.Amplifier.Fixture" + uuid.uuid4().hex)
        self.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.app.register(None)

    def tearDown(self):
        spin(lambda: not self.app.setup_busy and not self.app.local_busy
             and self.app._local_observation is None)
        for window in list(self.app.get_windows()):
            window.destroy()
        self.app.tray.close()
        GLib.source_remove(self.app.status_timer)
        self.app.status_timer = 0
        self.app.quit()
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def test_first_run_calls_real_bootstrap_observes_registers_and_opens_workspace(self):
        self.app.activate()
        self.assertTrue(self.app.computers_window.get_visible())
        self.assertEqual(self.app.computers_window.get_child().get_first_child().get_label(), "Install Amplifier")
        self.app.computers_window.get_child().get_first_child().emit("clicked")
        spin(lambda: not self.app.setup_busy and len(self.app.workspaces) == 1)
        window = self.app.workspaces[0]
        spin(lambda: window.view.get_title() == "Workspace fixture")
        connection = next(iter(self.app.registry.items.values()))
        self.assertEqual(connection.binding, LocalService.binding(self.state))
        self.assertEqual(self.app.local.expected_binding, connection.binding)
        self.assertTrue(self.app.startup.enabled())
        self.assertTrue(self.app.local_managed)
        self.assertIn("Running", self.app.tray.status)
        controls = self.app.computers_window.get_child()
        self.app.present_status("Running on this computer")
        self.assertIs(self.app.computers_window.get_child(), controls)
        window.close()
        self.assertTrue(self.app.local_ready)
        self.assertTrue(self.app.registry.items)

    def test_stopped_existing_setup_preserves_startup_choice_and_does_not_start(self):
        self.state.update(kind="script", status="installed")
        # Setup's successful installed result differs from stopped observation.
        stopped = {**self.state, "ok": False, "service": {"registered": True, "ready": False,
                   "health": {"service": "stopped"}}}
        self.state_path.write_text(json.dumps(stopped))
        self.app.startup.set(False)
        with patch.object(self.app.setup, "run", return_value=self.state):
            self.app.install_local()
            spin(lambda: not self.app.setup_busy)
        self.assertFalse(self.app.local_ready)
        self.assertEqual(len(self.app.workspaces), 0)
        self.assertFalse(self.app.startup.enabled())
        self.assertEqual(len(self.app.registry.items), 1)

    def test_uncertain_setup_stays_observable_without_registration_or_automatic_repeat(self):
        result = {"schemaVersion": 1, "ok": True, "status": "unknown", "message": "Checking saved setup."}
        with patch.object(self.app.setup, "run", return_value=result) as run:
            self.app.install_local()
            spin(lambda: not self.app.setup_busy)
            run.assert_called_once()
        self.assertEqual(self.app.registry.items, {})
        self.assertIsNone(self.app.startup.enabled())
        self.assertEqual(self.app.computers_window.get_child().get_first_child().get_label(), "Check setup")

    def test_wrong_installed_binding_never_opens_or_saves(self):
        result = {**self.state, "home": str(self.installed / "unexpected")}
        with patch.object(self.app.setup, "run", return_value=result):
            self.app.install_local()
            spin(lambda: not self.app.setup_busy)
        self.assertTrue(self.app.setup_needs_attention)
        self.assertEqual(self.app.registry.items, {})
        self.assertEqual(self.app.workspaces, [])
        self.assertIsNone(self.app.startup.enabled())

    def test_setup_in_progress_blocks_quit_and_new_effect(self):
        self.app.setup_busy = True
        with patch.object(self.app, "error") as error, patch.object(self.app, "quit") as quit_app, \
                patch.object(self.app.setup, "run") as run:
            self.app.request_quit()
            self.app.install_local()
        self.app.setup_busy = False
        error.assert_called_once()
        quit_app.assert_not_called()
        run.assert_not_called()

    def test_background_bound_local_is_observed_but_remote_only_never_starts_or_autostarts(self):
        self.app.local = LocalService(self.installed)
        self.app.register_local(self.state)
        with patch.object(self.app.local, "start") as start:
            self.app.observe_local()
            spin(lambda: self.app._local_observation is None)
        start.assert_not_called()
        self.assertTrue(self.app.local_managed)
        self.assertTrue(self.app.local_ready)
        self.assertIsNone(self.app.startup.enabled())
        self.app.registry.items.clear()
        self.app.registry.add(Connection.create("Remote", "https://remote.example"))
        with patch.object(self.app.local, "observe") as observe:
            self.app.observe_local()
        observe.assert_not_called()
        self.assertIsNone(self.app.startup.enabled())

    def test_one_open_during_passive_observation_starts_and_opens_once(self):
        self.app.local = LocalService(self.installed)
        self.app.register_local(self.state)
        stopped = {**self.state, "ok": False, "service": {"registered": True, "ready": False,
                   "health": {"service": "stopped"}}}
        entered, release = threading.Event(), threading.Event()
        commands = []
        running = False

        def command(args, **_kwargs):
            nonlocal running
            commands.append(args)
            if args == ["service", "start", "--json"]:
                running = True
                return None
            self.assertEqual(args, ["--consumer-setup-observe"])
            if len(commands) == 1:
                entered.set()
                if not release.wait(10):
                    raise AssertionError("The test did not release its passive observation")
            return self.state if running else stopped

        with patch.object(self.app.local, "_command", side_effect=command), \
                patch.object(self.app, "error") as error, patch.object(self.app, "quit") as quit_app:
            try:
                self.app.observe_local()
                spin(entered.is_set)
                self.assertFalse(self.app.local_busy)
                self.app.activate()
                self.app.activate()
                self.app.observe_local()
                self.assertTrue(self.app.local_busy)
                self.app.request_quit()
                error.assert_called_once()
                quit_app.assert_not_called()
                self.assertEqual(len(commands), 1)
            finally:
                release.set()
            spin(lambda: not self.app.local_busy and len(self.app.workspaces) == 1)
            window = self.app.workspaces[0]
            spin(lambda: window.view.get_title() == "Workspace fixture")
        self.assertEqual(commands.count(["service", "start", "--json"]), 1)
        self.assertTrue(self.app.local_ready)
        self.assertTrue(self.app.local_managed)
        self.assertIsNone(self.app.startup.enabled())

    def test_late_passive_result_does_not_replace_explicit_start_outcome(self):
        self.app.local = LocalService(self.installed)
        self.app.register_local(self.state)
        pending = []
        with patch.object(self.app, "background", side_effect=lambda work, done: pending.append(done)):
            self.app.observe_local()
            self.app.open_local()
        self.assertEqual(len(pending), 2)
        pending[1](self.state, None)
        self.assertTrue(self.app.local_ready)
        self.assertEqual(len(self.app.workspaces), 1)
        pending[0](None, ValueError("Earlier observation failed"))
        self.assertTrue(self.app.local_ready)
        self.assertEqual(self.app.local_status, "Running on this computer")
        self.assertFalse(self.app.local_busy)
        self.assertIsNone(self.app._local_observation)

    def test_actual_dbus_status_menu_and_action_routing(self):
        spin(lambda: self.app.tray.connection is not None)
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        def call(path, interface, method, parameters, signature):
            replies = []
            def finish(owner, result):
                replies.append(owner.call_finish(result))
            bus.call(self.app.tray.name, path, interface, method, parameters,
                     GLib.VariantType.new(signature), Gio.DBusCallFlags.NONE, 5000, None, finish)
            spin(lambda: replies)
            return replies[0].unpack()
        self.app.tray.update("Local service stopped", managed=True, busy=False)
        value = call("/Menu", MENU, "GetLayout", GLib.Variant("(iias)", (0, -1, [])), "(u(ia{sv}av))")
        labels = {row[0]: row[1] for row in value[1][2]}
        self.assertEqual(labels[1]["label"], "Local service stopped")
        self.assertTrue(labels[4]["enabled"])
        with patch.object(self.app.tray, "invoke") as invoke:
            call("/Menu", MENU, "Event", GLib.Variant("(isvu)", (4, "clicked", GLib.Variant("s", ""), 0)), "()")
            spin(lambda: invoke.called)
            invoke.assert_called_once_with("start-local")
            invoke.reset_mock()
            self.app.tray.update("Installing Amplifier…", managed=True, busy=True)
            call("/Menu", MENU, "Event", GLib.Variant("(isvu)", (7, "clicked", GLib.Variant("s", ""), 0)), "()")
            invoke.assert_not_called()
        tooltip = call("/StatusNotifierItem", "org.freedesktop.DBus.Properties", "Get",
                       GLib.Variant("(ss)", (ITEM, "ToolTip")), "(v)")
        self.assertEqual(tooltip[0][-1], "Installing Amplifier…")


if __name__ == "__main__":
    unittest.main()
