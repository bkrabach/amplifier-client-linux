"""Native setup adapter in its own GTK process; no real service is installed."""
from http.server import ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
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
from amplifier_desktop.ui import Amplifier, Gio, GLib, SETTINGS_GROUPS
from amplifier_desktop.window_header import HeaderOverlay, Gtk
from native_workspace import Handler, spin, js
from amplifier_desktop.maintenance import Request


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
        record = {"schemaVersion": 1, "kind": "packaged-posix-host", "phase": "complete",
                  "root": str(self.installed), "home": self.state["home"], "launcher": str(self.launcher),
                  "launcherSha256": hashlib.sha256(self.launcher.read_bytes()).hexdigest()}
        (self.installed / "consumer-installation.json").write_text(json.dumps(record))
        (self.installed / "consumer-installation.json").chmod(0o600)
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

    @staticmethod
    def certificate_controls(window):
        def walk(widget):
            yield widget
            child = widget.get_first_child()
            while child:
                yield from walk(child)
                child = child.get_next_sibling()
        items = list(walk(window.get_child()))
        button = next(item for item in items if isinstance(item, Gtk.Button)
                      and item.get_label() == "Allow secure connection")
        expander = next(item for item in items if isinstance(item, Gtk.Expander))
        return button, expander

    def test_certificate_cancel_keeps_readable_guide_without_browser_or_service_effect(self):
        with patch("amplifier_desktop.certificate_setup.instructions", return_value="Existing exact certificate guide"), \
                patch("amplifier_desktop.certificate_setup.approve", return_value={"ok": False, "status": "cancelled", "message": "Cancelled"}) as approval, \
                patch.object(self.app, "_external") as browser, patch.object(self.local, "start") as start:
            self.app.open_certificate_setup()
            window = self.app.certificate_window
            button, _ = self.certificate_controls(window)
            button.emit("clicked")
            spin(lambda: not self.app.certificate_busy)
            self.assertTrue(button.get_sensitive())
            self.assertFalse(self.app.local_ready)
            approval.assert_called_once_with(self.local)
            browser.assert_not_called()
            start.assert_not_called()
            window.close()
            self.assertIsNone(self.app.certificate_window)

    def test_certificate_unavailable_approval_shows_in_app_manual_instructions(self):
        with patch("amplifier_desktop.certificate_setup.instructions", return_value="Existing exact certificate guide"), \
                patch("amplifier_desktop.certificate_setup.approve", return_value={"ok": False, "status": "approval-unavailable", "message": "Ask an administrator"}):
            self.app.open_certificate_setup()
            button, expander = self.certificate_controls(self.app.certificate_window)
            button.emit("clicked")
            spin(lambda: not self.app.certificate_busy)
            self.assertTrue(expander.get_expanded())
            self.assertFalse(self.app.local_ready)
            self.app.certificate_window.close()

    def test_certificate_approval_is_not_native_ready_and_pending_action_is_not_replayed(self):
        with patch("amplifier_desktop.certificate_setup.instructions", return_value="Existing exact certificate guide"), \
                patch.object(self.app, "background") as background:
            self.app.open_certificate_setup()
            window = self.app.certificate_window
            button, _ = self.certificate_controls(window)
            button.emit("clicked")
            button.emit("clicked")
            self.app.open_certificate_setup()
            self.assertIs(self.app.certificate_window, window)
            self.assertTrue(self.app.certificate_busy)
            background.assert_called_once()
            window.close()
            self.assertIs(self.app.certificate_window, window)
            done = background.call_args.args[1]
            done({"ok": True, "status": "installed", "message": "Reopen Amplifier to finish sign-in"}, None)
            self.assertFalse(self.app.local_ready)
            self.assertFalse(button.get_sensitive())
            window.close()

    @staticmethod
    def computer_buttons(window):
        buttons = []
        child = window.settings_pages["computers"].get_first_child()
        while child:
            if isinstance(child, Gtk.Button):
                buttons.append(child)
            child = child.get_next_sibling()
        return buttons

    def test_computers_local_https_opens_existing_certificate_approval(self):
        self.state["network"] = {"origin": "https://localhost:8941", "caFingerprint": "fixture-ca"}
        self.app.local = LocalService(self.installed)
        connection = self.app.register_local(self.state)
        window = self.app.settings("computers")
        button = next(item for item in self.computer_buttons(window)
                      if item.get_label() == "Set up secure connection…")
        with patch("amplifier_desktop.certificate_setup.instructions", return_value="Exact local guide"), \
                patch("amplifier_desktop.certificate_setup.approve", return_value={"ok": False, "status": "cancelled", "message": "Cancelled"}) as approval, \
                patch.object(self.app, "_external") as browser, patch.object(self.app.local, "start") as start:
            button.emit("clicked")
            approve, _ = self.certificate_controls(self.app.certificate_window)
            approve.emit("clicked")
            spin(lambda: not self.app.certificate_busy)
            approval.assert_called_once_with(self.app.local)
            self.assertEqual(self.app.local.expected_binding, connection.binding)
            self.assertIs(self.app.workspaces[-1], window)
            browser.assert_not_called()
            start.assert_not_called()
            self.app.certificate_window.close()

    def test_computers_do_not_offer_certificate_setup_for_remote_http_or_missing_install(self):
        for local, address, available in [(False, "https://other.invalid", True),
                                          (True, self.address, True),
                                          (True, "https://localhost:8941", False)]:
            with self.subTest(local=local, address=address, available=available):
                self.app.registry.items.clear()
                connection = Connection.create("Fixture", address, local=local, retained_local_http=local)
                self.app.registry.items[connection.id] = connection
                self.app.local = LocalService(self.installed if available else self.root / "absent")
                window = self.app.settings("computers")
                self.assertNotIn("Set up secure connection…",
                                 [item.get_label() for item in self.computer_buttons(window)])

    def test_first_run_calls_real_bootstrap_observes_registers_and_opens_workspace(self):
        self.app.activate()
        self.assertTrue(self.app.workspaces[-1].get_visible())
        self.assertEqual(self.app.workspaces[-1].settings_pages["computers"].get_first_child().get_label(), "Install Amplifier")
        self.app.workspaces[-1].settings_pages["computers"].get_first_child().emit("clicked")
        spin(lambda: not self.app.setup_busy and len(self.app.workspaces) == 1)
        window = self.app.workspaces[0]
        spin(lambda: window.view.get_title() == "Workspace fixture")
        connection = next(iter(self.app.registry.items.values()))
        self.assertEqual(connection.binding, LocalService.binding(self.state))
        self.assertEqual(self.app.local.expected_binding, connection.binding)
        self.assertTrue(self.app.startup.enabled())
        self.assertTrue(self.app.local_managed)
        self.assertIn("Running", self.app.tray.status)
        controls = window.get_child()
        self.app.present_status("Running on this computer")
        self.assertIs(window.get_child(), controls)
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
        self.assertEqual(len(self.app.workspaces), 1)
        self.assertIsNone(self.app.workspaces[0].view)
        self.assertTrue(self.app.workspaces[0].offline_settings)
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
        self.assertEqual(self.app.workspaces[-1].settings_pages["computers"].get_first_child().get_label(), "Check setup")

    def test_wrong_installed_binding_never_opens_or_saves(self):
        result = {**self.state, "home": str(self.installed / "unexpected")}
        with patch.object(self.app.setup, "run", return_value=result):
            self.app.install_local()
            spin(lambda: not self.app.setup_busy)
        self.assertTrue(self.app.setup_needs_attention)
        self.assertEqual(self.app.registry.items, {})
        self.assertEqual(len(self.app.workspaces), 1)
        self.assertIsNone(self.app.workspaces[0].view)
        self.assertTrue(self.app.workspaces[0].offline_settings)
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
        self.app.tray.update("Local service stopped", managed=True, busy=False, state="stopped")
        value = call("/Menu", MENU, "GetLayout", GLib.Variant("(iias)", (0, -1, [])), "(u(ia{sv}av))")
        labels = {row[0]: row[1] for row in value[1][2]}
        self.assertEqual(labels[1]["label"], "Local service stopped")
        self.assertTrue(labels[4]["enabled"])
        self.assertFalse(labels[5]["enabled"])
        self.assertFalse(labels[6]["enabled"])
        self.assertEqual(labels[3]["label"], "Settings…")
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

    def test_settings_six_groups_remain_available_without_service(self):
        with patch.object(self.local, "observe") as observe, patch.object(self.local, "start") as start, \
                patch.object(self.app.setup, "run") as setup:
            self.app.activate_action("settings", None)
            self.assertTrue(self.app.workspaces[-1].get_visible())
            self.assertEqual(set(self.app.workspaces[-1].settings_pages), set(SETTINGS_GROUPS))
            for group in SETTINGS_GROUPS:
                self.app.settings(group)
                self.assertEqual(self.app.workspaces[-1].settings_stack.get_visible_child_name(), group)
                self.assertIn("Preferences for this Ubuntu app are available here",
                              self.app.workspaces[-1].settings_scope.get_text())
                self.assertFalse(self.app.workspaces[-1].reconnect.get_visible())
            observe.assert_not_called()
            start.assert_not_called()
            setup.assert_not_called()
        self.assertTrue(self.app.tray.rows[3][1])
        self.assertFalse(any(self.app.tray.rows[i][1] for i in (4, 5, 6)))

    def test_settings_panel_resize_reports_actual_retained_view_allocation(self):
        window = Gtk.ApplicationWindow(application=self.app, default_width=800, default_height=400)
        row = Gtk.Box()
        overlay = HeaderOverlay()
        overlay.set_hexpand(True)
        overlay.set_child(Gtk.Label(label="Retained workspace"))
        allocations = []
        overlay.changed = lambda: allocations.append(overlay.size)
        row.append(overlay)
        settings = Gtk.Label(label="Native Settings", visible=False)
        settings.set_size_request(240, -1)
        row.append(settings)
        window.set_child(row)
        window.present()
        spin(lambda: bool(allocations))
        before = overlay.get_width()
        settings.set_visible(True)
        spin(lambda: overlay.get_width() < before and allocations[-1][0] == overlay.get_width())
        self.assertEqual(overlay.size, (overlay.get_width(), overlay.get_height()))
        settings.set_visible(False)
        spin(lambda: overlay.get_width() == before and allocations[-1][0] == before)

    def test_settings_damaged_local_command_offers_explicit_installer_repair(self):
        self.app.local = LocalService(self.installed)
        self.app.register_local(self.state)
        self.app.local_managed = True
        self.app.local_state = "stopped"
        self.launcher.write_text("broken launcher")
        self.app.settings("updates")
        self.assertIn("changed", self.app.local.issue)
        page = self.app.workspaces[-1].settings_pages["updates"]
        buttons = []
        child = page.get_first_child()
        while child:
            if hasattr(child, "get_label"):
                buttons.append(child)
            child = child.get_next_sibling()
        repair = next(button for button in buttons if button.get_label() == "Repair Amplifier…")
        self.assertTrue(repair.get_sensitive())
        unknown = {"schemaVersion": 1, "ok": False, "status": "unknown", "message": "Keep the original repair for inspection."}
        with patch("amplifier_desktop.ui.choose", side_effect=lambda _p, _t, _d, _a, answer: answer(True)), \
                patch.object(self.app.setup, "run", return_value=unknown) as run, \
                patch.object(self.app.local, "start") as start:
            repair.emit("clicked")
            spin(lambda: not self.app.setup_busy)
            run.assert_called_once_with(make_private=False, repair=True, home=self.state["home"], no_start=True)

            start.assert_not_called()
        self.assertEqual(self.app.setup_message, unknown["message"])
        self.assertTrue(self.app.setup_repair)
        self.assertTrue(self.app.setup_needs_attention)
        self.assertEqual(self.app.local_state, "unknown")
        # Explicitly checking the original setup keeps its stopped preference,
        # even though the current outcome can no longer be called stopped.
        with patch.object(self.app.setup, "run", return_value=unknown) as run:
            self.app.install_local(repair=self.app.setup_repair)
            spin(lambda: not self.app.setup_busy)
            run.assert_called_once_with(make_private=False, repair=True, home=self.state["home"], no_start=True)

    def test_settings_repair_uses_native_setup_even_with_valid_installed_command(self):
        self.app.local = LocalService(self.installed)
        self.app.register_local(self.state)
        self.app.local_managed = self.app.local_ready = True
        self.app.local_state = "running"
        unknown = {"schemaVersion": 1, "ok": False, "status": "unknown", "message": "Observe the original repair."}
        with patch("amplifier_desktop.ui.choose", side_effect=lambda _p, _t, _d, _a, answer: answer(True)), \
                patch.object(self.app.setup, "run", return_value=unknown) as setup, \
                patch.object(self.app.local, "maintenance") as service:
            self.app.run_maintenance("repair")
            spin(lambda: not self.app.setup_busy)
            setup.assert_called_once_with(make_private=False, repair=True, home=self.state["home"], no_start=False)
            service.assert_not_called()
        self.assertEqual(self.app.setup_message, unknown["message"])
        self.assertFalse(self.app.local_ready)
        self.assertEqual(self.app.local_state, "unknown")

    def test_tray_running_unknown_and_busy_states_never_claim_a_stopped_service(self):
        for state, enabled in [("running", [False, True, True]),
                               ("stopped", [True, False, False]),
                               ("unknown", [False, False, False])]:
            self.app.tray.update(state, managed=True, busy=False, state=state)
            self.assertEqual([self.app.tray.rows[i][1] for i in (4, 5, 6)], enabled)
            self.app.tray.update(state, managed=True, busy=True, state=state)
            self.assertFalse(any(self.app.tray.rows[i][1] for i in (4, 5, 6)))
            self.assertTrue(self.app.tray.rows[3][1])

    def test_failed_open_clears_prior_ready_state_without_starting_another_command(self):
        self.app.local = LocalService(self.installed)
        self.app.register_local(self.state)
        self.app.local_managed = self.app.local_ready = True
        self.app.local_state = "running"
        with patch.object(self.app.local, "start", side_effect=ValueError("No current service proof")) as start, \
                patch.object(self.app, "error"):
            self.app.open_local()
            spin(lambda: not self.app.local_busy)
            start.assert_called_once()
        self.assertFalse(self.app.local_ready)
        self.assertEqual(self.app.local_state, "unknown")
        self.assertFalse(any(self.app.tray.rows[i][1] for i in (4, 5, 6)))

    def test_settings_update_retains_accepted_and_unknown_outcomes_without_replay(self):
        self.app.settings("updates")
        for result in [{"ok": True, "accepted": True, "completed": False, "status": "accepted", "id": "one", "message": "Update requested."},
                       {"ok": False, "accepted": None, "completed": False, "status": "unknown", "id": "two", "message": "Read service status before trying again."}]:
            with patch("amplifier_desktop.ui.uuid.uuid4", return_value=SimpleNamespace(hex="d" * 32)), \
                    patch.object(self.local, "maintenance", return_value=result) as command:
                self.app.run_maintenance("update")
                spin(lambda: not self.app.local_busy)
                command.assert_called_once_with("update", request_id="d" * 32)
                self.app.run_maintenance("update")
                self.app.run_maintenance("repair")
                command.assert_called_once_with("update", request_id="d" * 32)
            self.assertEqual(self.app.maintenance_result, result)
            self.assertEqual(self.app.maintenance_message, result["message"])
            self.assertEqual(self.app.workspaces[-1].settings_stack.get_visible_child_name(), "updates")
            self.assertTrue(self.app.maintenance_needs_status)
            with patch.object(self.local, "maintenance", return_value={"ok": False, "service": "unavailable", "message": "Not confirmed"}):
                self.app.run_maintenance("status")
                spin(lambda: not self.app.local_busy)
                self.assertTrue(self.app.maintenance_needs_status)
            with patch.object(self.local, "maintenance", return_value={"ok": True, "service": "running", "message": "Ready"}) as read:
                self.app.run_maintenance("status")
                spin(lambda: not self.app.local_busy)
                read.assert_called_once_with("status")
                self.assertFalse(self.app.maintenance_needs_status)

    def test_delayed_update_stays_busy_and_blocks_reentry_until_result(self):
        self.app.settings("updates")
        entered, release = threading.Event(), threading.Event()
        result = {"ok": True, "completed": True, "status": "completed", "message": "Update completed."}

        def update(action, *, request_id):
            self.assertEqual(action, "update")
            self.assertEqual(request_id, "d" * 32)
            entered.set()
            if not release.wait(10):
                raise AssertionError("The test did not release its update")
            return result

        with patch("amplifier_desktop.ui.uuid.uuid4", return_value=SimpleNamespace(hex="d" * 32)), \
                patch.object(self.local, "maintenance", side_effect=update) as command, \
                patch.object(self.app, "error") as error, patch.object(self.app, "quit") as quit_app:
            try:
                self.app.run_maintenance("update")
                spin(entered.is_set)
                self.assertTrue(self.app.local_busy)
                self.assertEqual(self.app.maintenance_message, "Waiting for Amplifier’s result…")
                self.app.run_maintenance("update")
                self.app.run_maintenance("status")
                self.app.open_local()
                self.app.request_quit()
                command.assert_called_once_with("update", request_id="d" * 32)
                error.assert_called_once()
                quit_app.assert_not_called()
                self.assertTrue(self.app.local_busy)
            finally:
                release.set()
            spin(lambda: not self.app.local_busy)
        self.assertEqual(self.app.maintenance_result, result)
        self.assertEqual(self.app.maintenance_message, "Update completed.")
        self.assertFalse(self.app.maintenance_needs_status)

    def test_settings_same_status_title_still_refreshes_changed_component_evidence(self):
        self.app.settings("updates")
        for version in ("one", "two"):
            result = {"ok": True, "maintenance": {"updates": {"currentStatus": {"title": "Current"}},
                      "parts": [{"name": "Service", "version": version}]}}
            with patch.object(self.local, "maintenance", return_value=result):
                self.app.run_maintenance("status")
                spin(lambda: not self.app.local_busy)
            page = self.app.workspaces[-1].settings_pages["updates"]
            text = []
            child = page.get_first_child()
            while child:
                if hasattr(child, "get_label"):
                    text.append(child.get_label())
                child = child.get_next_sibling()
            self.assertIn("Service: " + version, text)

    def restart_window(self):
        binding = LocalService.binding(self.state)
        connection = Connection.create("Restart fixture", self.address, local=True,
                                       retained_local_http=True, binding=binding)
        self.app.registry.add(connection)
        self.app.local_ready = self.app.local_managed = True
        self.app._local_binding = self.local.expected_binding = binding
        window = self.app.open_connection(connection.id, new=True)
        spin(lambda: window.view.get_title() == "Workspace fixture" and not window.view.is_loading())
        return window

    def authorize_update(self, window, operation):
        with patch("amplifier_desktop.ui.uuid.uuid4", return_value=SimpleNamespace(hex=operation)), \
                patch.object(self.app, "background") as background:
            self.app.run_maintenance("update", window=window)
            background.assert_called_once()
        self.app.local_busy = self.app.maintenance_needs_status = False

    def test_passive_ready_never_elevates_or_replays_without_same_explicit_foreground_update(self):
        window = self.restart_window()
        result = {"ok": True, "maintenance": {"updates": {"phase": "checked"}, "nativeUpdate": {
            "operation": "a" * 32, "requestSha256": "b" * 64, "status": "native-ready", "readyToExit": True}}}
        with patch.object(self.app, "get_active_window", return_value=window), \
                patch.object(self.app, "reopen_native_update") as reopen:
            self.app.observe_native_update(result)
            reopen.assert_not_called()
            self.authorize_update(window, "a" * 32)
            self.app.observe_native_update(result)
            reopen.assert_not_called()  # A later foreground observation is not new approval.
            result["maintenance"]["nativeUpdate"]["operation"] = "c" * 32
            self.authorize_update(window, "c" * 32)
            # Moving focus is not withdrawal of the originating Update gesture.
            with patch.object(self.app, "get_active_window", return_value=None):
                self.app.observe_native_update(result)
            self.app.observe_native_update(result)
            reopen.assert_called_once()

    def test_auto_reopen_requires_original_window_selected_registration_and_binding(self):
        from dataclasses import replace
        window = self.restart_window()
        other = self.app.open_connection(window.connection.id, new=True)
        original = window.connection
        remote = Connection.create("Another registration", "https://remote.example")
        self.app.registry.add(remote)
        result = {"ok": True, "maintenance": {"updates": {"phase": "checked"}, "nativeUpdate": {
            "requestSha256": "b" * 64, "status": "native-ready", "readyToExit": True}}}
        for index, change in enumerate(("registration", "binding", "closed"), 1):
            operation = str(index) * 32
            self.authorize_update(window, operation)
            result["maintenance"]["nativeUpdate"]["operation"] = operation
            if change == "registration":
                window._add_page(remote)
            elif change == "binding":
                self.app.registry.items[original.id] = replace(original, binding={**original.binding, "caFingerprint": "changed"})
                window.registry_changed()
            elif change == "closed":
                window.close()
                spin(lambda: window not in self.app.workspaces)
            with patch.object(self.app, "get_active_window", return_value=other), \
                    patch.object(self.app, "reopen_native_update") as reopen:
                self.app.observe_native_update(result)
                reopen.assert_not_called()
            self.assertEqual(self.app.native_request.operation, operation)  # Deliberate Finish remains available.
            self.app.registry.items[original.id] = original
            window.registry_changed()
            window.select_connection(original.id)

    def test_native_restart_refusal_restores_every_view_and_never_stops_service(self):
        first = self.restart_window()
        # Distinct windows at the same registration still have distinct storage IDs.
        second = self.app.open_connection(first.connection.id, new=True)
        spin(lambda: second.view.get_title() == "Workspace fixture" and not second.view.is_loading())
        self.assertNotEqual(first.active.view_id, second.active.view_id)
        for window, ready in ((first, "true"), (second, "false")):
            js(window.view, "draft.value='keep';window.amplifierViewLifecycle={version:1,prepareRestart:async requestId=>({version:1,viewId:amplifierView.id,requestId,ready:"
               + ready + "}),cancelRestart:()=>{window.cancelled=true}};true")
        self.app.native_request = Request("a" * 32, "b" * 64)
        with patch.object(self.local, "finish_update") as finish, patch.object(self.local, "stop") as stop:
            self.app.reopen_native_update()
            spin(lambda: self.app.restart_attempt is None)
            finish.assert_not_called()
            stop.assert_not_called()
        self.assertIsNone(self.app.registry.reopen)
        for window in (first, second):
            self.assertTrue(window.get_sensitive())
            self.assertEqual(js(window.view, "draft.value"), "keep")

    def test_app_only_commit_saves_opaque_views_and_bypasses_service_quit(self):
        window = self.restart_window()
        js(window.view, "window.amplifierViewLifecycle={version:1,prepareRestart:async requestId=>({version:1,viewId:amplifierView.id,requestId,ready:true}),cancelRestart:()=>{}};true")
        self.app.native_request = Request("a" * 32, "b" * 64)
        from unittest.mock import Mock
        finish = Mock()
        with patch.object(self.local, "finish_update", return_value=finish), \
                patch.object(self.local, "stop") as stop, patch.object(self.app, "request_quit") as ordinary, \
                patch.object(self.app, "quit") as exit_app:
            self.app.reopen_native_update()
            spin(lambda: exit_app.called)
            finish.commit.assert_called_once()
            stop.assert_not_called()
            ordinary.assert_not_called()
        self.app.local_busy = False  # The intercepted process exit above is a fixture only.
        saved = json.loads(self.app.registry.path.read_text())["reopen"]
        self.assertEqual(saved["windows"][0]["pages"][0]["viewId"], window.active.view_id)
        self.assertNotIn("url", saved["windows"][0]["pages"][0])

    def test_late_old_page_receipt_cannot_cancel_or_complete_new_preparation(self):
        from unittest.mock import Mock
        window = self.restart_window()
        js(window.view, "window.preparations=[];window.amplifierViewLifecycle={version:1,prepareRestart:requestId=>new Promise(resolve=>preparations.push({requestId,resolve})),cancelRestart:()=>{}};true")
        self.app.native_request = Request("a" * 32, "b" * 64)
        finish = Mock()
        with patch.object(self.local, "finish_update", return_value=finish), patch.object(self.app, "quit") as exit_app:
            self.app.reopen_native_update()
            spin(lambda: js(window.view, "preparations.length") == 1)
            self.app.cancel_native_reopen()
            self.app.reopen_native_update()
            current = self.app.restart_attempt
            spin(lambda: js(window.view, "preparations.length") == 2)
            js(window.view, "preparations[0].resolve({version:1,viewId:amplifierView.id,requestId:preparations[0].requestId,ready:false});true")
            self.assertIs(self.app.restart_attempt, current)
            finish.commit.assert_not_called()
            js(window.view, "preparations[1].resolve({version:1,viewId:amplifierView.id,requestId:preparations[1].requestId,ready:true});true")
            spin(lambda: exit_app.called)
            finish.commit.assert_called_once()
        self.app.local_busy = False

    def test_changed_page_set_refuses_original_readiness(self):
        window = self.restart_window()
        first = window.active
        js(first.view, "window.amplifierViewLifecycle={version:1,prepareRestart:requestId=>new Promise(resolve=>{window.complete=()=>resolve({version:1,viewId:amplifierView.id,requestId,ready:true})}),cancelRestart:()=>{}};true")
        self.app.native_request = Request("a" * 32, "b" * 64)
        with patch.object(self.local, "finish_update") as finish:
            self.app.reopen_native_update()
            spin(lambda: js(first.view, "typeof complete") == "function")
            added = Connection.create("Another view", "https://remote.example")
            self.app.registry.add(added)
            window._add_page(added)
            js(first.view, "complete();true")
            spin(lambda: self.app.restart_attempt is None)
            finish.assert_not_called()
        self.assertTrue(window.get_sensitive())

    def test_checkpoint_write_refusal_cancels_handoff_and_keeps_work(self):
        from unittest.mock import Mock
        window = self.restart_window()
        js(window.view, "draft.value='retained';window.amplifierViewLifecycle={version:1,prepareRestart:async requestId=>({version:1,viewId:amplifierView.id,requestId,ready:true}),cancelRestart:()=>{}};true")
        self.app.native_request = Request("a" * 32, "b" * 64)
        finish = Mock()
        with patch.object(self.local, "finish_update", return_value=finish), \
                patch.object(self.app.registry, "save", side_effect=OSError("fixture write refusal")), \
                patch.object(self.app, "quit") as exit_app:
            self.app.reopen_native_update()
            spin(lambda: self.app.restart_attempt is None)
            finish.cancel.assert_called_once()
            finish.commit.assert_not_called()
            exit_app.assert_not_called()
        self.assertIsNone(self.app.registry.reopen)
        self.assertTrue(window.get_sensitive())
        self.assertEqual(js(window.view, "draft.value"), "retained")

    def test_restoring_background_only_checkpoint_never_starts_service_or_window(self):
        self.app.registry.reopen = {"operation": "a" * 32, "requestSha256": "b" * 64, "windows": []}
        with patch.object(self.local, "start") as start:
            self.assertTrue(self.app.restore_update_windows())
            start.assert_not_called()
        self.assertEqual(self.app.workspaces, [])


if __name__ == "__main__":
    unittest.main()
