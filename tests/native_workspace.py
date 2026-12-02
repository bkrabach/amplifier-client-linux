"""Real GTK/WebKit fixture. Local HTTP here is synthetic, not a remote product mode.

Run with: dbus-run-session -- xvfb-run -a /usr/bin/python3 -m unittest discover \
  -s tests -p native_workspace.py -v
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import Mock, patch

from amplifier_desktop.connections import Connection
from amplifier_desktop.local_service import LocalService
from amplifier_desktop.setup import Setup
from amplifier_desktop.startup import Startup
from amplifier_desktop.tray import ITEM, MENU
from amplifier_desktop.ui import Amplifier, Workspace, Gio, GLib, Gtk, WebKit


HTML = b'''<!doctype html><title>Workspace fixture</title>
<form action="/signed" method="post"><input id="name" name="name"><button>Sign in</button></form>
<textarea id="draft" aria-label="Message"></textarea>
<input id="file" type="file" onchange="fileResult.textContent=this.files[0].name">
<p id="fileResult"></p><a href="/download" download>Download</a>
<button id="readClipboard" onclick="navigator.clipboard.readText().then(x=>clip.textContent=x).catch(e=>clip.textContent='denied:'+e.name+':'+e.message)">Paste</button><p id="clip"></p>
<script>window.parts=[];async function stream(){let r=await fetch('/stream');let d=r.body.getReader();
while(true){let v=await d.read();if(v.done)break;parts.push(new TextDecoder().decode(v.value));}}</script>'''


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                for word in [b"first", b"second", b"third"]:
                    self.wfile.write(f"{len(word):X}\r\n".encode() + word + b"\r\n")
                    self.wfile.flush()
                    time.sleep(0.15)
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        body = b"owned fixture download" if self.path == "/download" else HTML
        if self.path == "/auto-redirect":
            body += b"<script>setTimeout(()=>location.href='https://example.invalid/',100)</script>"
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream" if self.path == "/download" else "text/html")
        if self.path == "/download":
            self.send_header("Content-Disposition", 'attachment; filename="fixture.txt"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.send_response(303)
        self.send_header("Set-Cookie", "session=owned-fixture; Path=/; Max-Age=3600; SameSite=Lax")
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()


def spin(predicate, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Native operation did not complete within fixture deadline")


def js(view, script):
    result = []
    def completed(owner, value):
        try:
            result.append((owner.evaluate_javascript_finish(value).to_json(0), None))
        except GLib.Error as error:
            result.append((None, error))
    view.evaluate_javascript(script, -1, None, None, None, completed)
    spin(lambda: result)
    if result[0][1]:
        raise result[0][1]
    return json.loads(result[0][0]) if result[0][0] is not None else None


class NativeWorkspaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.address = f"http://127.0.0.1:{cls.server.server_port}"
        cls.external = []
        cls.local = Mock()
        cls.local.available.return_value = False
        cls.app = Amplifier(config_root=cls.root / "settings", data_root=cls.root / "data",
                            local=cls.local, external=cls.external.append)
        cls.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        cls.app.register(None)
        # Test-only loopback server. No installed service or remote HTTP is used.
        cls.app.local_managed = cls.app.local_ready = True

    @classmethod
    def tearDownClass(cls):
        for window in list(cls.app.get_windows()):
            window.destroy()
        cls.app.quit()
        cls.app.tray.close()
        GLib.source_remove(cls.app.status_timer)
        cls.app.status_timer = 0
        cls.server.shutdown()
        cls.server.server_close()
        cls.temp.cleanup()

    def setUp(self):
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()

    def window(self, connection=None):
        connection = connection or Connection.create("Fixture", self.address, local=True, retained_local_http=True)
        self.app.registry.items[connection.id] = connection
        window = Workspace(self.app, connection)
        self.app.workspaces.append(window)
        self.windows.append(window)
        window.present()
        window.load()
        spin(lambda: window.view.get_title() == "Workspace fixture" and not window.view.is_loading())
        return window

    def test_form_cookie_sessions_streaming_and_window_reopen(self):
        first = self.window()
        js(first.view, "document.querySelector('input').value='fixture'; document.querySelector('form').submit(); true")
        spin(lambda: not first.view.is_loading() and first.view.get_uri().endswith("/"))
        spin(lambda: js(first.view, "document.cookie.includes('session=owned-fixture')"))
        same = self.window(first.connection)
        other = self.window()
        self.assertIn("session=owned-fixture", js(same.view, "document.cookie"))
        self.assertNotIn("session=owned-fixture", js(other.view, "document.cookie"))
        js(first.view, "stream(); true")
        spin(lambda: js(first.view, "parts.length") >= 1)
        self.assertLess(js(first.view, "parts.length"), 3)
        spin(lambda: js(first.view, "parts.join('')") == "firstsecondthird")
        js(first.view, "draft.value='unsent draft'; true")
        before = len(self.app.workspaces)
        self.app.open_connection(first.connection.id)
        self.assertEqual(len(self.app.workspaces), before)
        self.assertEqual(js(first.view, "draft.value"), "unsent draft")
        first.close()
        reopened = self.window(first.connection)
        self.assertIn("session=owned-fixture", js(reopened.view, "document.cookie"))
        self.local.stop.assert_not_called()

    def test_external_navigation_stays_outside_this_computer(self):
        window = self.window()
        # A real engine navigation without a user gesture must not launch a browser.
        prior = len(self.external)
        window.load(self.address + "/auto-redirect")
        spin(lambda: window.notice.get_visible())
        self.assertEqual(len(self.external), prior)
        self.assertEqual(window.view.get_uri(), self.address + "/auto-redirect")
        window.open_in_browser()
        self.assertEqual(self.external[-1], self.address + "/auto-redirect")
        with self.assertRaises(ValueError):
            window.load("https://another.example/")

    def test_untrusted_tls_is_refused_by_actual_engine(self):
        cert, key = self.root / "fixture.crt", self.root / "fixture.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = Connection.create("TLS fixture", f"https://127.0.0.1:{server.server_port}", local=True)
        window = Workspace(self.app, connection)
        self.app.workspaces.append(window)
        self.windows.append(window)
        window.present()
        window.load()
        spin(lambda: window._tls_failed)
        self.assertTrue(window.notice.get_visible())
        self.assertIn("certificate", window.notice.get_text())
        self.assertNotEqual(window.view.get_title(), "Workspace fixture")
        self.assertTrue(window.certificate_button.get_visible())
        self.assertTrue(window.retry_button.get_visible())
        with patch.object(self.app, "open_certificate_setup") as guide, \
                patch.object(self.app, "install_local") as setup, patch.object(self.app, "open_local") as start, \
                patch.object(window.view, "reload") as reload:
            window.certificate_button.emit("clicked")
            window.retry_button.emit("clicked")
        guide.assert_called_once()
        reload.assert_called_once()
        setup.assert_not_called()
        start.assert_not_called()

    def test_real_download_save_and_cancel_callback(self):
        window = self.window()
        target = self.root / "chosen-download.txt"
        choices = [target, None]
        class Chooser:
            def __init__(self, **_):
                self.path = choices.pop(0)
            def save(self, _parent, _cancel, callback):
                GLib.idle_add(lambda: callback(self, None))
            def save_finish(self, _):
                if self.path is None:
                    raise GLib.Error("cancelled")
                return Gio.File.new_for_path(str(self.path))
        with patch("amplifier_desktop.ui.Gtk.FileDialog", Chooser):
            download = window.view.download_uri(self.address + "/download")
            finished = []
            download.connect("finished", lambda *_: finished.append(True))
            spin(lambda: finished)
            self.assertEqual(target.read_bytes(), b"owned fixture download")
            second = window.view.download_uri(self.address + "/download")
            failed = []
            second.connect("failed", lambda *_: failed.append(True))
            spin(lambda: failed)
            self.assertEqual(target.read_bytes(), b"owned fixture download")

    def test_file_chooser_cancel_and_selected_file_are_explicit(self):
        window = self.window()
        chosen = self.root / "upload.txt"
        chosen.write_text("owned fixture upload")
        request = Mock()
        request.get_mime_types.return_value = []
        request.get_select_multiple.return_value = False
        class Chooser:
            def __init__(self, **_):
                pass
            def open(self, _parent, _cancel, callback):
                callback(self, None)
            def open_finish(self, _):
                return Gio.File.new_for_path(str(chosen))
        with patch("amplifier_desktop.ui.Gtk.FileDialog", Chooser):
            self.assertTrue(window.file_chooser(window.view, request))
        request.select_files.assert_called_once_with([str(chosen)])
        request.cancel.assert_not_called()
        # This is the adapter callback, not a claim that a real person selected it.
        with patch.object(Chooser, "open_finish", side_effect=GLib.Error("cancelled")), \
                patch("amplifier_desktop.ui.Gtk.FileDialog", Chooser):
            window.file_chooser(window.view, request)
        request.cancel.assert_called_once()

    def test_real_file_input_receives_only_the_chosen_file(self):
        window = self.window()
        chosen = self.root / "actual-upload.txt"
        chosen.write_text("actual owned file input")
        class Chooser:
            def __init__(self, **_):
                pass
            def open(self, _parent, _cancel, callback):
                GLib.idle_add(lambda: callback(self, None))
            def open_finish(self, _):
                return Gio.File.new_for_path(str(chosen))
        box = js(window.view, "(()=>{let r=file.getBoundingClientRect();return [r.x+10,r.y+10]})()")
        valid, bounds = window.view.compute_bounds(window)
        self.assertTrue(valid)
        window_id = subprocess.check_output(["xdotool", "search", "--name", "^Fixture — Workspace fixture$"], text=True).splitlines()[-1]
        with patch("amplifier_desktop.ui.Gtk.FileDialog", Chooser):
            subprocess.run(["xdotool", "windowfocus", window_id, "mousemove", "--window", window_id,
                            str(int(box[0] + bounds.get_x())), str(int(box[1] + bounds.get_y())), "click", "1"], check=True)
            spin(lambda: js(window.view, "file.files.length") == 1)
        self.assertEqual(js(window.view, "fileResult.textContent"), chosen.name)
        js(window.view, "file.files[0].text().then(x=>window.uploadContent=x); true")
        spin(lambda: js(window.view, "window.uploadContent || ''") == "actual owned file input")

    def test_real_clipboard_read_from_explicit_native_click(self):
        window = self.window()
        window.get_clipboard().set("owned clipboard fixture")
        clipboard_ready = []
        window.get_clipboard().read_text_async(None, lambda owner, result:
            clipboard_ready.append(owner.read_text_finish(result)))
        spin(lambda: clipboard_ready)
        self.assertEqual(clipboard_ready, ["owned clipboard fixture"])
        box = js(window.view, "(()=>{let r=readClipboard.getBoundingClientRect();return [r.x+10,r.y+10]})()")
        valid, bounds = window.view.compute_bounds(window)
        self.assertTrue(valid)
        window_id = subprocess.check_output(["xdotool", "search", "--name", "^Fixture — Workspace fixture$"], text=True).splitlines()[-1]
        subprocess.run(["xdotool", "windowfocus", window_id], check=True)
        spin(lambda: js(window.view, "document.hasFocus()"))
        with patch("amplifier_desktop.ui.choose", side_effect=lambda _p, _t, _d, _a, answer: answer(True)) as consent:
            subprocess.run(["xdotool", "mousemove", "--window", window_id,
                            str(int(box[0] + bounds.get_x())), str(int(box[1] + bounds.get_y())), "click", "1"], check=True)
            spin(lambda: js(window.view, "clip.textContent") != "")
        self.assertEqual(js(window.view, "clip.textContent"), "owned clipboard fixture",
                         f"consent calls={consent.call_count}; notice={window.notice.get_text()}")

    def test_real_keyboard_zoom_and_reset(self):
        window = self.window()
        window_id = subprocess.check_output(["xdotool", "search", "--name", "^Fixture — Workspace fixture$"], text=True).splitlines()[-1]
        subprocess.run(["xdotool", "windowfocus", window_id], check=True)
        spin(lambda: window.is_active())
        for index in range(10):
            subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+equal"], check=True)
            spin(lambda: window.view.get_zoom_level() >= 1.0 + (index + 1) / 10 - 0.001)
        self.assertEqual(window.view.get_zoom_level(), 2.0)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+0"], check=True)
        spin(lambda: window.view.get_zoom_level() == 1.0)

    def test_sign_in_persists_across_two_actual_viewer_processes(self):
        folder = self.root / "cookie-process"
        helper = Path(__file__).with_name("native_cookie_process.py")
        for mode in ["write", "read"]:
            completed = subprocess.run(["/usr/bin/python3", str(helper), str(folder), self.address, mode],
                                       capture_output=True, text=True, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
            self.assertEqual(json.loads(completed.stdout), {"cookie": "persistent=owned-fixture"})

    def test_unknown_permission_refused_and_browser_escape_keeps_destination(self):
        window = self.window()
        request = Mock()
        self.assertTrue(window.permission_request(window.view, request))
        request.deny.assert_called_once()
        request.allow.assert_not_called()
        window.open_in_browser()
        self.assertEqual(self.external[-1], self.address + "/")

    def test_new_window_is_independent_and_remote_only_quit_never_stops_service(self):
        window = self.window()
        js(window.view, "draft.value='one'; true")
        self.app.open_connection(window.connection.id, new=True)
        other = self.app.workspaces[-1]
        self.windows.append(other)
        spin(lambda: not other.view.is_loading())
        self.assertIsNot(other, window)
        self.assertEqual(js(window.view, "draft.value"), "one")
        previous = self.app.local_managed
        self.app.local_managed = False
        with patch.object(self.app, "quit") as quit_app:
            self.app.request_quit()
        quit_app.assert_called_once()
        self.local.stop.assert_not_called()
        self.app.local_managed = previous

    def test_local_stop_confirmation_and_reopen_use_same_service_owner(self):
        old_local, old_items = self.app.local, self.app.registry.items
        old_preferred = self.app.registry.preferred
        self.app.registry.items, self.app.registry.preferred = {}, None
        local = Mock()
        local.managed = True
        local.available.return_value = True
        local.start.return_value = {"root": str(self.root / "local"), "home": str(self.root / "local/app"),
            "launcher": str(self.root / "local/bin/amplifier-unified"),
            "network": {"origin": self.address, "mode": "retained-loopback-http"}}
        local.stop.return_value = {"service": {"health": {"service": "stopped"}}}
        self.app.local = local
        self.app.local_ready = self.app.local_managed = False
        def run(work, done):
            done(work(), None)
        try:
            with patch.object(self.app, "background", side_effect=run), \
                    patch("amplifier_desktop.ui.choose", side_effect=lambda _p, _t, _d, _a, answer: answer(False)):
                self.app.open_local()
                window = self.app.workspaces[-1]
                self.windows.append(window)
                self.assertTrue(self.app.local_managed)
                self.app.confirm_service("stop")
                local.stop.assert_not_called()
            with patch.object(self.app, "background", side_effect=run), \
                    patch("amplifier_desktop.ui.choose", side_effect=lambda _p, _t, _d, _a, answer: answer(True)):
                self.app.confirm_service("stop")
                local.stop.assert_called_once()
                self.assertFalse(self.app.local_ready)
                self.app.open_connection(window.connection.id)
                self.assertEqual(local.start.call_count, 2)
                self.assertTrue(self.app.local_ready)
        finally:
            self.app.local, self.app.registry.items = old_local, old_items
            self.app.registry.preferred = old_preferred
            self.app.local_managed = self.app.local_ready = True

    def test_forget_rechecks_reopened_window_and_fences_inflight_clear(self):
        original = self.window()
        ident = original.connection.id
        original.close()
        answers = []
        with patch("amplifier_desktop.ui.choose", side_effect=lambda _p, _t, _d, _a, answer: answers.append(answer)):
            self.app.forget_computer(ident)
        reopened = self.window(original.connection)
        with patch.object(self.app, "error") as error, patch.object(self.app, "network_session") as session:
            answers[0](True)
        error.assert_called_once()
        session.assert_not_called()
        self.assertIn(ident, self.app.registry.items)
        reopened.close()
        manager = Mock()
        manager.clear_finish.return_value = True
        with patch("amplifier_desktop.ui.choose", side_effect=lambda _p, _t, _d, _a, answer: answer(True)), \
                patch.object(self.app, "network_session") as session:
            session.return_value.get_website_data_manager.return_value = manager
            self.app.forget_computer(ident)
        self.assertIn(ident, self.app.forgetting)
        before = len(self.app.workspaces)
        with patch.object(self.app, "error") as error:
            self.app.open_connection(ident)
        error.assert_called_once()
        self.assertEqual(len(self.app.workspaces), before)
        manager.clear.call_args.args[-1](manager, None)
        self.assertNotIn(ident, self.app.registry.items)
        self.assertNotIn(ident, self.app.forgetting)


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
        self.state = {"schemaVersion": 1, "ok": True, "kind": "fresh", "status": "ready",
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
                                 "assert sys.argv[1:] == ['--yes','--json','--no-open']\n"
                                 "print((p/'installed/state.json').read_text())\n")
        self.bootstrap.chmod(0o700)
        self.local = LocalService(self.root / "absent")
        self.app = Amplifier(config_root=self.root / "config/amplifier-desktop", data_root=self.root / "website",
                             local=self.local, setup=Setup(self.bootstrap), startup=Startup(self.root / "config"))
        self.app.set_application_id("io.github.bkrabach.Amplifier.Fixture" + uuid.uuid4().hex)
        self.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.app.register(None)

    def tearDown(self):
        spin(lambda: not self.app.setup_busy and not self.app.local_busy)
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
            spin(lambda: not self.app.local_busy)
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
