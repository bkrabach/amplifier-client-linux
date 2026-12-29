"""Real GTK/WebKit fixture. Local HTTP here is synthetic, not a remote product mode.

Run with: dbus-run-session -- xvfb-run -a /usr/bin/python3 -m unittest discover \
  -s tests -p native_workspace.py -v
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from amplifier_desktop.connections import Connection
from amplifier_desktop.ui import Amplifier, Workspace, WorkspacePage, Gio, GLib, Gtk, WebKit
from amplifier_desktop.window_presentation import focus_wrap_script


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
        cls.local.observe_maintenance.side_effect = ValueError("This fixture has no installed service")
        cls.local.issue = None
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

    def settings_page(self, window):
        """A real document consumes the ordinary URL and reports visible layout."""
        spin(lambda: window.active.launch_document is not None)
        js(window.view, """
          window.fixtureDocument=crypto.randomUUID(); window.launches=[];
          window.settingsGroup=null; window.settingsVisible=false;
          window.settingsLayout=()=>{
            const s=amplifierWindow.getState(); if(!s)return;
            amplifierWindow.postMessage({version:s.version,type:'layout',revision:s.revision,
              viewport:{width:innerWidth,height:innerHeight},dragRegions:s.rect?[s.rect]:[],
              background:'#102030',settings:settingsVisible?{group:settingsGroup}:null});
          };
          addEventListener('amplifier-window-changed',settingsLayout);
          addEventListener('resize',settingsLayout);
          launchQueue.setConsumer(({targetURL})=>{
            const url=new URL(targetURL);launches.push(targetURL);
            if(url.searchParams.has('settings')){
              const page=url.searchParams.get('settings');
              settingsGroup=({'chat-input':'general','ai-connections':'ai',computers:'computers',
                appearance:'appearance',updates:'updates',privacy:'privacy'})[page]??null;
              settingsVisible=true;settingsLayout();
            }
          });settingsLayout();true
        """)
        spin(lambda: window.header.integrated)

    def test_settings_without_client_presentation_uses_native_panel_and_keeps_document(self):
        work = self.window()
        self.assertTrue(work.active.header_bound)  # Same-origin commit is not client readiness.
        self.assertFalse(work.header.integrated)
        self.assertIsNone(work.mounted_settings)
        view, connection = work.view, work.connection
        windows = tuple(self.app.workspaces)
        js(view, "window.documentWitness=crypto.randomUUID();draft.value='keep on reconnect';true")
        document = js(view, "documentWitness")
        effects = [call for call in self.local.method_calls
                   if call[0] in {"start", "stop", "restart", "maintenance"}]
        with patch.object(view, "load_uri") as load:
            work.open_settings("computers")
            self.assertTrue(work.offline_settings)
            self.assertTrue(work.settings_panel.get_visible())
            self.assertEqual(work.settings_group, "computers")
            self.assertIsNone(work.active.pending_settings)
            self.assertIs(work.view, view)
            self.assertEqual(work.connection, connection)
            self.assertEqual(tuple(self.app.workspaces), windows)
            self.assertEqual(js(view, "documentWitness"), document)
            self.assertEqual(js(view, "draft.value"), "keep on reconnect")
            work.hide_offline_settings()
            self.assertFalse(work.offline_settings)
            self.assertIs(work.view, view)
            self.assertEqual(js(view, "draft.value"), "keep on reconnect")
            load.assert_not_called()
        self.assertEqual([call for call in self.local.method_calls
                          if call[0] in {"start", "stop", "restart", "maintenance"}], effects)

    def test_local_v3_updates_has_one_native_entry_and_keeps_native_recovery(self):
        observed = {"ok": True, "service": "running", "maintenance": {
            "updates": {"currentStatus": {"title": "Current"}},
            "parts": [{"name": "Service", "version": "99.0"}]}}

        def controls(window):
            js(window.view, "window.readState=null; amplifierSettings.read().then(s=>window.readState=s);true")
            spin(lambda: js(window.view, "!!window.readState"))
            return js(window.view, "readState")

        root = self.root / "bound-native-maintenance"
        binding = {"root": str(root), "launcher": str(root / "bin/amplifier"), "home": str(root / "app"),
                   "origin": self.address, "caFingerprint": ""}
        connection = Connection.create("Owned local fixture", self.address, local=True,
                                       retained_local_http=True, binding=binding)
        self.addCleanup(lambda: self.app.registry.items.pop(connection.id, None))
        with patch.object(self.local, "available", return_value=True), \
                patch.object(self.local, "expected_binding", binding), \
                patch.object(self.local, "binding", return_value=binding), \
                patch.object(self.local, "observe_maintenance", return_value=(
                    {"ok": True, "service": {"registered": True, "ready": True}}, observed)), \
                patch.object(self.app.setup, "available", return_value=True), \
                patch.multiple(self.app, local_managed=True, local_ready=True,
                               local_status="Running on this computer", maintenance_result=observed,
                               _local_binding=binding, maintenance_message="Current", maintenance_needs_status=False):
            work = self.window(connection)
            self.settings_page(work)
            view, connection = work.view, work.connection
            js(view, "draft.value='keep during maintenance';true")
            document = js(view, "fixtureDocument")
            work.open_settings("updates")
            spin(lambda: work.mounted_settings == {"group": "updates"})
            shown = controls(work)
            self.assertEqual(js(view, "amplifierWindow.getState().version"), 3)
            self.assertTrue(js(view, "amplifierWindow.getState().localMaintenance"))
            self.assertTrue(shown["updates"]["canCheck"])
            self.assertTrue(shown["updates"]["canUpdate"])
            self.assertTrue(shown["localService"]["canRepair"])
            self.assertIn("Service: 99.0", shown["updates"]["summary"])
            self.assertNotIn(str(root), json.dumps(shown))
            self.assertFalse(work.settings_panel.get_visible())
            self.app.maintenance_needs_status = True
            self.app.maintenance_message = "Read the original update result."
            adapter = work.active.settings
            with self.assertRaises(ValueError):
                adapter.perform("update-install", {"revision": shown["revision"]})
            shown = controls(work)
            self.assertTrue(shown["updates"]["canRefresh"])
            self.assertFalse(shown["updates"]["canCheck"])
            self.assertFalse(shown["updates"]["canUpdate"])
            self.assertFalse(shown["localService"]["canRepair"])
            self.assertIn("Read the original", shown["updates"]["summary"])
            with patch.object(self.local, "maintenance", return_value=observed) as read:
                # Neither a script click nor an arbitrary command can start an operation.
                js(view, "amplifierSettings.perform('update-check',{revision:readState.revision}).catch(()=>window.denied=true);true")
                spin(lambda: js(view, "!!window.denied"))
                read.assert_not_called()
                with self.assertRaises(ValueError):
                    adapter.perform("update-check", {"revision": shown["revision"], "command": "stop"})
                adapter.perform("update-check", {"revision": shown["revision"]})
                spin(lambda: not self.app.local_busy and self.app._local_observation is None)
                read.assert_called_once_with("status")
            self.assertFalse(self.app.maintenance_needs_status)
            self.assertIn("Service: 99.0", controls(work)["updates"]["summary"])
            self.assertIs(work.view, view)
            self.assertEqual(work.connection, connection)
            self.assertEqual(js(view, "fixtureDocument"), document)
            self.assertEqual(js(view, "draft.value"), "keep during maintenance")

            self.app.local_ready = False
            work.show_offline_settings("updates")
            shown = work.offline.snapshot()
            self.assertFalse(adapter.current())
            self.assertIn("Service: 99.0", shown["updates"]["summary"])
            self.assertTrue(shown["updates"]["canRefresh"])
            self.assertFalse(shown["updates"]["canCheck"])
            self.assertFalse(shown["updates"]["canUpdate"])
            self.assertTrue(shown["localService"]["canRepair"])

            # A remote page's host controls do not represent this local service.
            # Present its native scope without contacting a remote computer.
            self.app.local_ready = True
            remote = Workspace(self.app, Connection.create("Other computer", "https://remote.invalid"))
            self.app.workspaces.append(remote)
            self.windows.append(remote)
            remote.present_settings({"group": "updates"})
            adapter = remote.active.settings
            shown = adapter.snapshot()
            self.assertFalse(shown["connectedHost"]["isLocal"])
            self.assertFalse(shown["updates"]["canUpdate"])
            with self.assertRaises(ValueError):
                adapter.perform("update-install", {"revision": shown["revision"]})

    def test_settings_stays_in_current_document_and_preserves_drafts_and_registration(self):
        work = self.window()
        self.settings_page(work)
        original_view = work.view
        original_connection = work.connection
        document = js(work.view, "fixtureDocument")
        windows = tuple(self.app.workspaces)
        js(work.view, "draft.value='unsent work'; document.cookie='settingsAccount=one'; true")
        work.open_settings("ai")
        spin(lambda: work.mounted_settings == {"group": "ai"})
        self.assertEqual(js(work.view, "launches.at(-1)"), self.address + "/?settings=ai-connections")
        self.assertEqual(tuple(self.app.workspaces), windows)
        self.assertIs(work.view, original_view)
        self.assertEqual(work.connection, original_connection)
        self.assertEqual(js(work.view, "fixtureDocument"), document)
        self.assertEqual(js(work.view, "draft.value"), "unsent work")
        self.assertFalse(work.settings_panel.get_visible())
        self.assertFalse(work.offline_settings)
        self.assertEqual(work.settings_group, "ai")
        spin(lambda: work.header.integrated and work.header.state["visible"])
        self.assertFalse(work.header.titlebar.get_visible())
        self.assertTrue(all(control.get_visible() for control in work.header.controls))
        # The actual visible page, not a requested native destination, chooses
        # which local controls accompany a retained dirty editor.
        js(work.view, "window.editorDraft='unfinished AI edit';settingsGroup='privacy';settingsLayout();true")
        spin(lambda: work.settings_group == "privacy")
        work.open_settings()
        spin(lambda: work.mounted_settings == {"group": None})
        self.assertEqual(js(work.view, "editorDraft"), "unfinished AI edit")
        work.open_settings("updates")
        spin(lambda: work.mounted_settings == {"group": "updates"})
        self.assertIs(work.view, original_view)

        other = Connection.create("Other account", self.address, local=True, retained_local_http=True)
        self.app.registry.items[other.id] = other
        preferred = self.app.registry.preferred
        work.select_connection(other.id)
        spin(lambda: not work.view.is_loading() and work.view.get_title() == "Workspace fixture")
        self.settings_page(work)
        other_view = work.view
        self.assertNotIn("settingsAccount=one", js(other_view, "document.cookie"))
        js(other_view, "draft.value='other account draft';true")
        work.open_settings("general")
        spin(lambda: work.mounted_settings == {"group": "general"})
        work.select_connection(original_connection.id)
        spin(lambda: work.mounted_settings == {"group": "updates"})
        self.assertIs(work.view, original_view)
        self.assertEqual(js(work.view, "fixtureDocument"), document)
        self.assertEqual(js(work.view, "draft.value"), "unsent work")
        self.assertEqual(js(work.view, "editorDraft"), "unfinished AI edit")
        self.assertEqual(js(other_view, "draft.value"), "other account draft")
        self.assertEqual(self.app.registry.preferred, preferred)
        self.assertEqual(tuple(self.app.workspaces), windows)

        # Inactive pages and stale geometry cannot choose this window's group.
        current = work.header.state["revision"]
        native_effects = [call for call in self.local.method_calls
                          if call[0] in {"start", "stop", "restart", "maintenance"}]
        js(other_view, "amplifierWindow.postMessage({version:amplifierWindow.version,type:'layout',revision:" + str(current) + ","
           "viewport:{width:innerWidth,height:innerHeight},dragRegions:[],background:null,settings:{group:'privacy'}});true")
        js(work.view, "amplifierWindow.postMessage({version:amplifierWindow.version,type:'layout',revision:0,"
           "viewport:{width:innerWidth,height:innerHeight},dragRegions:[],background:null,settings:{group:'privacy'}});true")
        self.assertEqual(work.mounted_settings, {"group": "updates"})
        self.assertEqual(work.header.state["revision"], current)
        # Hiding Settings hides local controls; malformed current reports reset
        # presentation rather than treating their text as an action.
        js(work.view, "settingsVisible=false;settingsLayout();true")
        spin(lambda: work.mounted_settings is None)
        self.assertFalse(work.settings_panel.get_visible())
        spin(lambda: work.header.integrated and work.header.state["visible"])
        self.assertFalse(work.header.titlebar.get_visible())
        self.assertEqual(js(work.view, "fixtureDocument"), document)
        js(work.view, "settingsVisible=true;settingsLayout();true")
        spin(lambda: work.mounted_settings == {"group": "updates"})
        # Observe refusal independently of the fixture's later valid resize
        # response, then prove ordinary valid presentation can recover.
        js(work.view, "removeEventListener('amplifier-window-changed',settingsLayout);"
                      "removeEventListener('resize',settingsLayout);true")
        js(work.view, "amplifierWindow.postMessage({version:amplifierWindow.getState().version,type:'layout',revision:amplifierWindow.getState().revision,"
           "viewport:{width:innerWidth,height:innerHeight},dragRegions:[],background:null,settings:{group:'privacy',command:'stop'}});true")
        spin(lambda: not work.header.integrated and work.mounted_settings is None)
        self.assertEqual([call for call in self.local.method_calls
                          if call[0] in {"start", "stop", "restart", "maintenance"}], native_effects)
        self.assertEqual(js(work.view, "draft.value"), "unsent work")
        js(work.view, "addEventListener('amplifier-window-changed',settingsLayout);"
                      "addEventListener('resize',settingsLayout);settingsLayout();true")
        work.header.queue_geometry()
        spin(lambda: work.mounted_settings == {"group": "updates"}
             and work.header.state is not None and work.header.state["visible"])
        self.assertTrue(work.header.integrated)
        self.assertEqual(js(work.view, "fixtureDocument"), document)

    def test_open_current_ready_unloaded_computer_loads_once(self):
        connection = Connection.create("Ready", self.address, local=True, retained_local_http=True)
        self.app.registry.items[connection.id] = connection
        work = Workspace(self.app, connection)
        self.app.workspaces.append(work)
        self.windows.append(work)
        work.present()
        work.show_offline_settings("computers")
        view = work.view
        self.assertIsNone(view.get_uri())
        work.open_computer(connection.id)
        self.assertIsNotNone(view.get_uri())
        spin(lambda: view.get_title() == "Workspace fixture" and not view.is_loading())
        self.settings_page(work)
        document = js(view, "fixtureDocument")
        js(view, "draft.value='ready computer draft';true")
        work.open_computer(connection.id)
        self.assertFalse(work.offline_settings)
        self.assertIs(work.view, view)
        self.assertEqual(js(view, "fixtureDocument"), document)
        self.assertEqual(js(view, "draft.value"), "ready computer draft")

    def test_stopped_service_settings_keep_same_window_and_document(self):
        work = self.window()
        self.settings_page(work)
        view, connection = work.view, work.connection
        js(view, "draft.value='keep while stopped';true")
        windows = tuple(self.app.workspaces)
        ready = self.app.local_ready
        state = self.app.local_state
        effects = [call for call in self.local.method_calls
                   if call[0] in {"start", "stop", "restart", "maintenance"}]
        try:
            self.app.local_ready = False
            self.app.local_state = "stopped"
            work.open_settings("updates")
            self.assertTrue(work.offline_settings)
            self.assertTrue(work.settings_panel.get_visible())
            self.assertEqual(work.settings_group, "updates")
            for group in ["general", "ai", "computers", "appearance", "updates", "privacy"]:
                work.show_offline_settings(group)
                self.assertEqual(work.settings_group, group)
                self.assertEqual(work.reconnect.get_label(), "Start Amplifier")
            self.app.local_state = "unknown"
            work.refresh_settings()
            self.assertEqual(work.reconnect.get_label(), "Reconnect")
            self.app.local_busy = True
            work.refresh_settings()
            self.assertFalse(work.reconnect.get_sensitive())
            self.app.local_busy = False
            self.app.local_state = "running"
            work.refresh_settings()
            self.assertEqual(work.reconnect.get_label(), "Reconnect")
            self.assertIs(work.view, view)
            self.assertEqual(work.connection, connection)
            self.assertEqual(js(view, "draft.value"), "keep while stopped")
            self.assertEqual(tuple(self.app.workspaces), windows)
            self.assertEqual([call for call in self.local.method_calls
                              if call[0] in {"start", "stop", "restart", "maintenance"}], effects)

            # Explicit Open returns to the same retained document, whether the
            # current computer is already ready or its Start finishes later.
            document = js(view, "fixtureDocument")
            self.app.local_ready = True
            work.open_computer(connection.id)
            self.assertFalse(work.offline_settings)
            self.assertTrue(work.overlay.get_visible())
            self.assertIs(work.view, view)
            self.assertEqual(js(view, "fixtureDocument"), document)
            self.assertEqual(js(view, "draft.value"), "keep while stopped")

            self.app.local_ready = False
            work.open_settings("computers")
            with patch.object(self.app, "open_local") as start:
                work.open_computer(connection.id)
            start.assert_called_once()
            self.assertFalse(start.call_args.kwargs["present"])
            self.assertTrue(work.offline_settings)
            self.app.local_ready = True
            start.call_args.kwargs["on_ready"]()
            self.assertFalse(work.offline_settings)
            self.assertTrue(work.overlay.get_visible())
            self.assertIs(work.view, view)
            self.assertEqual(js(view, "fixtureDocument"), document)
            self.assertEqual(js(view, "draft.value"), "keep while stopped")
            self.assertEqual(tuple(self.app.workspaces), windows)
        finally:
            self.app.local_ready = ready
            self.app.local_state = state
            self.app.local_busy = False

    def test_native_header_handshake_switching_and_frame_isolation(self):
        first = self.window()
        spin(lambda: js(first.view, "!!window.amplifierWindow?.getState()"))
        state = js(first.view, "amplifierWindow.getState()")
        self.assertEqual(state["computerName"], first.connection.name)
        self.assertFalse(first.header.integrated)  # Older pages keep normal OS chrome.
        self.assertTrue(first.header.fallback.get_visible())
        first.header.title.popup()
        spin(lambda: first.header.title.get_popover() is not None)
        first.header.title.get_popover().popdown()
        js(first.view, """window.layout = () => {const s=amplifierWindow.getState();
          amplifierWindow.postMessage({version:s.version,type:'layout',revision:s.revision,
            viewport:{width:innerWidth,height:innerHeight},dragRegions:s.rect?[s.rect]:[],background:'#102030',settings:null});};
          addEventListener('amplifier-window-changed',layout);layout();true""")
        spin(lambda: first.header.integrated)
        self.assertFalse(first.header.fallback.get_visible())
        self.assertTrue(first.header.regions)
        self.assertEqual(js(first.view, "typeof window.webkit?.messageHandlers?.amplifierWindow"), "undefined")
        js(first.view, "document.body.insertAdjacentHTML('beforeend','<iframe id=child src=\"/\"></iframe>');true")
        spin(lambda: js(first.view, "child.contentDocument?.readyState === 'complete'"))
        self.assertEqual(js(first.view, "typeof child.contentWindow.amplifierWindow"), "undefined")
        self.assertEqual(js(first.view, "typeof child.contentWindow.webkit?.messageHandlers?.amplifierWindow"), "undefined")
        js(first.view, "draft.value='keep first draft';document.cookie='first=only';true")
        original_view = first.view
        other = Connection.create("Other computer", self.address, local=True, retained_local_http=True)
        self.app.registry.items[other.id] = other
        preferred = self.app.registry.preferred
        first.select_connection(other.id)
        spin(lambda: not first.view.is_loading() and first.view.get_title() == 'Workspace fixture')
        self.assertEqual(js(first.view, 'draft.value'), '')
        self.assertNotIn('first=only', js(first.view, 'document.cookie'))
        js(first.view, "draft.value='keep second draft';true")
        first.select_connection(first._initial_connection.id)
        self.assertIs(first.view, original_view)
        self.assertEqual(js(first.view, 'draft.value'), 'keep first draft')
        self.assertEqual(self.app.registry.preferred, preferred)
        self.assertTrue(first.has_connection(other.id))
        first.pages[other.id].close_requested(first.pages[other.id].view)
        self.assertIn(first, self.app.workspaces)
        self.assertEqual(js(first.view, "draft.value"), "keep first draft")
        self.app.make_default(other.id)
        self.assertEqual(self.app.registry.preferred, other.id)
        self.assertEqual(first.connection.id, first._initial_connection.id)
        first.view.set_zoom_level(2)
        spin(lambda: js(first.view, 'amplifierWindow.getState().scale') == 2)
        spin(lambda: first.header.integrated)
        # Stale documents/geometry cannot open a menu or alter the current state.
        revision = first.header.state['revision']
        js(first.view, "amplifierWindow.postMessage({version:amplifierWindow.getState().version,type:'computers',revision:0,anchor:{x:0,y:0,width:20,height:20}});true")
        self.assertIsNone(first.header.popover)
        self.assertEqual(first.header.state['revision'], revision)
        # Invalid current geometry returns to fallback. Stop the fixture's
        # valid responder so a later real resize cannot immediately repair it.
        js(first.view, "removeEventListener('amplifier-window-changed',layout);"
           "window.invalidated=false;addEventListener('amplifier-window-changed',()=>{"
           "if(amplifierWindow.getState()===null)invalidated=true;});"
           "amplifierWindow.postMessage({version:amplifierWindow.getState().version,type:'layout',revision:amplifierWindow.getState().revision});true")
        spin(lambda: not first.header.integrated)
        spin(lambda: js(first.view, 'invalidated'))
        self.assertTrue(first.header.fallback.get_visible())
        self.assertFalse(first.header.regions)
        spin(lambda: js(first.view, 'amplifierWindow.getState()') is not None)
        js(first.view, "addEventListener('amplifier-window-changed',layout);layout();true")
        spin(lambda: first.header.integrated)
        self.assertEqual(js(first.view, "draft.value"), "keep first draft")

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

    def test_sandboxed_srcdoc_preview_uses_page_content_without_native_authority(self):
        policies = []
        original = WorkspacePage.decide_policy
        def observe(page, view, decision, kind):
            if kind == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
                action = decision.get_navigation_action()
                policies.append({"uri": action.get_request().get_uri(),
                                 "frame": action.get_frame_name(),
                                 "document": view.get_uri(),
                                 "type": action.get_navigation_type().value_nick})
            return original(page, view, decision, kind)
        with patch.object(WorkspacePage, "decide_policy", observe):
            window = self.window()
        # The bundled Appearance gallery uses an unnamed sandbox="" srcdoc
        # frame. It supplies no network destination or native bridge authority.
        js(window.view, """window.previewLoaded=false;window.previewScript=false;
          const frame=document.createElement('iframe');frame.id='preview';
          frame.setAttribute('sandbox','');frame.referrerPolicy='no-referrer';
          frame.onload=()=>window.previewLoaded=true;
          frame.srcdoc='<p>Appearance preview</p><script>parent.previewScript=true<\\/script>';
          document.body.append(frame);true""")
        spin(lambda: js(window.view, "previewLoaded") or window.notice.get_visible())
        self.assertFalse(window.notice.get_visible(), policies)
        self.assertTrue(js(window.view, "previewLoaded"), policies)
        self.assertFalse(js(window.view, "previewScript"))
        self.assertIsNone(js(window.view, "preview.contentDocument"))
        self.assertEqual(window.view.get_uri(), self.address + "/")
        self.assertTrue(any(item["uri"] == "about:srcdoc" for item in policies), policies)
        # WebKit's navigation API exposes no main-frame identity. The exact
        # internal address is not a general URL/popup or unbound-page allowance.
        external_count = len(self.external)
        for kind, uri, document in [
            (WebKit.PolicyDecisionType.NEW_WINDOW_ACTION, "about:srcdoc", self.address + "/"),
            (WebKit.PolicyDecisionType.NAVIGATION_ACTION, "about:srcdoc", "https://other.invalid/"),
            (WebKit.PolicyDecisionType.NAVIGATION_ACTION, "about:srcdoc#other", self.address + "/"),
            (WebKit.PolicyDecisionType.NAVIGATION_ACTION, "data:text/html,other", self.address + "/"),
            (WebKit.PolicyDecisionType.NAVIGATION_ACTION, "file:///tmp/other", self.address + "/"),
        ]:
            with self.subTest(uri=uri, kind=kind, document=document):
                decision, view = Mock(), Mock()
                decision.get_navigation_action.return_value.get_request.return_value.get_uri.return_value = uri
                decision.get_navigation_action.return_value.is_user_gesture.return_value = False
                view.get_uri.return_value = document
                self.assertTrue(window.active.decide_policy(view, decision, kind))
                decision.ignore.assert_called_once()
                decision.use.assert_not_called()
        self.assertEqual(len(self.external), external_count)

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
            self.assertTrue(window.active.file_chooser(window.view, request))
        request.select_files.assert_called_once_with([str(chosen)])
        request.cancel.assert_not_called()
        # This is the adapter callback, not a claim that a real person selected it.
        with patch.object(Chooser, "open_finish", side_effect=GLib.Error("cancelled")), \
                patch("amplifier_desktop.ui.Gtk.FileDialog", Chooser):
            window.active.file_chooser(window.view, request)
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

    def test_real_tab_and_shift_tab_wrap_without_stopping_on_body(self):
        window = self.window()
        window_id = subprocess.check_output(["xdotool", "search", "--name", "^Fixture — Workspace fixture$"], text=True).splitlines()[-1]
        subprocess.run(["xdotool", "windowfocus", window_id], check=True)
        spin(lambda: window.is_active())
        first, last = "name", "readClipboard"
        focused = "document.hasFocus() ? document.activeElement.id : null"

        def press(key, done):
            subprocess.run(["xdotool", "key", "--clearmodifiers", key], check=True)
            spin(done)

        def reaches(key, ident):
            press(key, lambda: js(window.view, focused) == ident)

        def start_at(ident):
            window.view.grab_focus()
            js(window.view, f"document.getElementById('{ident}').focus();true")
            spin(lambda: js(window.view, focused) == ident)

        # The fallback header's menus are real stops between the page edges.
        self.assertTrue(window.header.titlebar.get_visible())
        for key, start, end in [("Tab", last, first), ("shift+Tab", first, last)]:
            start_at(start)
            press(key, lambda: window.get_focus() is not window.view)
            for _ in range(4):
                if window.get_focus() is window.view:
                    break
                native = window.get_focus()
                self.assertTrue(native.is_ancestor(window.header.titlebar), native)
                press(key, lambda: window.get_focus() is not native)
            spin(lambda: js(window.view, focused) == end)

        # With the web header, one key press crosses the document edge.
        self.settings_page(window)
        spin(lambda: not window.header.titlebar.get_visible())
        js(window.view, """window.stops=[];
          addEventListener('focusin',e=>stops.push(e.target.id||e.target.tagName));true""")
        for _ in range(2):  # A repeated wrap stays usable, so focus was not trapped.
            start_at(last)
            reaches("Tab", first)
            self.assertIs(window.get_focus(), window.view)
            reaches("shift+Tab", last)
            self.assertIs(window.get_focus(), window.view)
            reaches("Tab", first)
        self.assertNotIn("BODY", js(window.view, "stops"))
        # Retained page focus is never moved by another native Tab move.
        js(window.view, "draft.focus();true")
        window.child_focus(Gtk.DirectionType.TAB_FORWARD)  # WebKitGTK's entry point.
        self.assertEqual(js(window.view, focused), "draft")
        # The unfocusable helper still translates the engine's editing keys.
        js(window.view, "draft.value='editing keys';draft.setSelectionRange(12,12);true")
        press("BackSpace", lambda: js(window.view, "draft.value") == "editing key")
        press("ctrl+a", lambda: js(window.view, "draft.selectionEnd-draft.selectionStart") == 11)
        press("Delete", lambda: js(window.view, "draft.value") == "")

    def test_real_tab_does_not_trap_focus_in_offline_settings(self):
        window = self.window()
        window_id = subprocess.check_output(["xdotool", "search", "--name", "^Fixture — Workspace fixture$"], text=True).splitlines()[-1]
        subprocess.run(["xdotool", "windowfocus", window_id], check=True)
        spin(lambda: window.is_active())
        window.show_offline_settings("general")
        offline = window.offline.view
        spin(lambda: not offline.is_loading() and js(offline, "!!document.querySelector('button')"))
        offline.grab_focus()
        # Start on the bundled page's last Tab stop, then cross its edge.
        js(offline, "document.activeElement?.blur();true")
        self.assertTrue(js(offline, focus_wrap_script(True)))
        subprocess.run(["xdotool", "key", "--clearmodifiers", "Tab"], check=True)
        spin(lambda: window.get_focus() is not offline)
        # Native buttons are real stops; the wrap then returns to the first page stop.
        for _ in range(8):
            native = window.get_focus()
            if native is offline:
                break
            self.assertNotIsInstance(native, Gtk.TextView)
            subprocess.run(["xdotool", "key", "--clearmodifiers", "Tab"], check=True)
            spin(lambda: window.get_focus() is not native)
        self.assertIs(window.get_focus(), offline)
        spin(lambda: js(offline, "document.hasFocus() && document.activeElement !== document.body"))
        js(offline, "window.landed=document.activeElement;landed.blur();true")
        self.assertTrue(js(offline, focus_wrap_script(False)))
        self.assertTrue(js(offline, "document.activeElement === landed"))

    def test_sign_in_persists_across_two_actual_viewer_processes(self):
        folder = self.root / "cookie-process"
        helper = Path(__file__).with_name("native_cookie_process.py")
        for mode in ["write", "read"]:
            completed = subprocess.run(["/usr/bin/python3", str(helper), str(folder), self.address, mode],
                                       capture_output=True, text=True, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])
            self.assertEqual(json.loads(completed.stdout), {"cookie": "persistent=owned-fixture"})

    def test_nonempty_update_windows_persist_across_two_actual_viewer_processes(self):
        from amplifier_desktop import connections, local_service, maintenance, ui

        root = Path(ui.__file__).resolve().parents[1]
        inputs = {"root": str(root), "files": {module.__name__: {
            "path": str(Path(module.__file__).resolve()),
            "sha256": hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()}
            for module in (connections, local_service, maintenance, ui)}}
        for value in inputs["files"].values():
            self.assertEqual(Path(value["path"]).parent, root / "amplifier_desktop")
        if root == Path("/usr/lib/amplifier-desktop"):
            identity_path = root / "identity.json"
            identity = json.loads(identity_path.read_text())
            self.assertEqual(identity["product"], "amplifier-client-linux")
            inventory = {row["path"]: row["sha256"] for row in identity["files"]}
            for value in inputs["files"].values():
                self.assertEqual(inventory[value["path"]], value["sha256"])
            inputs["installedIdentity"] = {"source": identity["source"],
                "sha256": hashlib.sha256(identity_path.read_bytes()).hexdigest()}

        folder = self.root / "restart-process"
        helper = Path(__file__).with_name("native_cookie_process.py")
        results = []
        for mode in ("restart-seed", "restart-restore"):
            # run waits for real process termination before starting the next
            # viewer; only the existing fixture config/browser storage survives.
            completed = subprocess.run(["/usr/bin/python3", str(helper), str(folder), self.address,
                                        mode, json.dumps(inputs)], capture_output=True, text=True, timeout=40)
            self.assertEqual(completed.returncode, 0, completed.stderr[-4000:])
            results.append(json.loads(completed.stdout))
        first, second = results
        print("NATIVE_NONEMPTY_RESTORE_OBSERVATION " + json.dumps({"seed": first, "restore": second}), flush=True)
        self.assertNotEqual(first["pid"], second["pid"])
        self.assertEqual(first["product"], inputs)
        self.assertEqual(second["product"], inputs)
        self.assertEqual(first["serviceEffects"], [])
        self.assertEqual(second["serviceEffects"], [])
        saved = first["checkpoint"]
        self.assertEqual(len(saved["windows"]), 2)
        views = [p["viewId"] for row in saved["windows"] for p in row["pages"]]
        self.assertEqual(len(set(views)), 2)
        self.assertEqual(first["prepared"], [[saved["operation"]], [saved["operation"]]])
        before = {row["pages"][0]["viewId"]: row for row in first["before"]}
        self.assertEqual({row["settings"] for row in saved["windows"]}, {None, "appearance"})
        for row in saved["windows"]:
            original = before[row["pages"][0]["viewId"]]
            for page in original["pages"]:
                self.assertEqual(page.pop("cookie"), "session=owned-fixture")
            self.assertEqual(row, original)
        for row in second["restored"]:
            for page in row["pages"]:
                self.assertEqual(page.pop("cookie"), "session=owned-fixture")
        self.assertEqual(second["restored"], saved["windows"])
        self.assertEqual(first["geometry"], second["geometry"])
        self.assertEqual(first["geometry"][0]["default"], [1100, 780])
        self.assertTrue(second["checkpointConsumed"])
        print("NATIVE_NONEMPTY_RESTORE " + json.dumps({"product": inputs,
            "pids": [first["pid"], second["pid"]], "windows": 2, "views": views,
            "packageEffects": False, "bundledWebDraftAcceptance": False}), flush=True)

    def test_unknown_permission_refused_and_browser_escape_keeps_destination(self):
        window = self.window()
        request = Mock()
        self.assertTrue(window.active.permission_request(window.view, request))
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


if __name__ == "__main__":
    unittest.main()
