"""GTK workspace around the host web client with bounded window presentation."""
from __future__ import annotations

import os
from pathlib import Path
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gdk, Gio, GLib, Gtk, WebKit

from .connections import Connection, Connections, browser_url, private_directory
from .local_service import LocalService
from .setup import Setup
from .startup import Startup
from .tray import Tray
from .window_header import HeaderOverlay, WindowHeader

APP_ID = "io.github.bkrabach.Amplifier"
SETTINGS_GROUPS = {
    "general": ("General", "chat-input"),
    "ai": ("AI & tools", "ai-connections"),
    "computers": ("Computers", "computers"),
    "appearance": ("Appearance & notifications", "appearance"),
    "updates": ("Updates & repair", "updates"),
    "privacy": ("Privacy & data", "privacy"),
}


def choose(parent, title, detail, accept, callback):
    dialog = Gtk.AlertDialog(message=title, detail=detail, buttons=["Cancel", accept],
                             cancel_button=0, default_button=0)
    def done(owner, result):
        try:
            approved = owner.choose_finish(result) == 1
        except GLib.Error:
            approved = False
        callback(approved)
    dialog.choose(parent, None, done)


class Workspace(Gtk.ApplicationWindow):
    def __init__(self, application, connection: Connection, *, related_view=None):
        super().__init__(application=application, default_width=1180, default_height=800)
        self.owner = application
        self.pages = {}
        self.active = None
        self._initial_connection = connection
        self.set_title(f"{connection.name} — Amplifier")
        self.overlay = HeaderOverlay()
        self.stack = Gtk.Stack()
        self.overlay.set_child(self.stack)
        self.set_child(self.overlay)
        self.header = WindowHeader(self)
        self._add_page(connection, related_view=related_view)
        self.connect("close-request", self.closing)

    @property
    def connection(self):
        return self.active.connection if self.active else self._initial_connection

    @property
    def view(self):
        return self.active.view

    @property
    def notice(self):
        return self.active.notice

    @property
    def certificate_button(self):
        return self.active.certificate_button

    @property
    def retry_button(self):
        return self.active.retry_button

    @property
    def _tls_failed(self):
        return self.active._tls_failed

    def _add_page(self, connection, *, related_view=None):
        page = WorkspacePage(self, connection, related_view=related_view)
        self.pages[connection.id] = page
        self.stack.add_named(page, connection.id)
        self.active = page
        self.stack.set_visible_child(page)
        return page

    def has_connection(self, ident):
        return ident in self.pages

    def select_connection(self, ident):
        if ident in self.owner.forgetting or ident not in self.owner.registry.items:
            return
        connection = self.owner.registry.items[ident]
        if ident == self.connection.id:
            return
        self.header.reset()
        page = self.pages.get(ident)
        if page:
            self.active = page
            self.stack.set_visible_child(page)
            self.header.queue_geometry()
        else:
            page = self._add_page(connection)
            page.load()
        page.update_title()

    def registry_changed(self):
        for ident, page in self.pages.items():
            saved = self.owner.registry.items.get(ident)
            if saved and saved.origin == page.connection.origin:
                page.connection = saved
        self.active.update_title()
        self.header.queue_geometry()

    def load(self, url=None):
        self.active.load(url)

    def open_in_browser(self):
        self.active.open_in_browser()

    def show_notice(self, message):
        self.active.show_notice(message)

    def closing(self, _window):
        if self in self.owner.workspaces:
            self.owner.workspaces.remove(self)
        self.header.close()
        return False  # Closing a window never stops a service or remote work.


class WorkspacePage(Gtk.Box):
    """A retained computer page; callbacks never follow a later window selection."""
    def __init__(self, window, connection, *, related_view=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.window = window
        self.owner = application = window.owner
        self.connection = connection
        self.pending_dialogs = []
        self.settings_document = False
        self._tls_failed = False
        self.header_bound = False
        content = self
        self.notice = Gtk.Label(wrap=True, selectable=True, visible=False,
                                margin_start=16, margin_end=16, margin_top=8, margin_bottom=8)
        content.append(self.notice)
        self.certificate_button = Gtk.Button(label="Certificate setup", visible=False,
                                              halign=Gtk.Align.START, margin_start=16)
        self.certificate_button.connect("clicked", lambda *_: application.open_certificate_setup())
        content.append(self.certificate_button)
        self.retry_button = Gtk.Button(label="Try again", visible=False,
                                       halign=Gtk.Align.START, margin_start=16, margin_bottom=8)
        self.retry_button.connect("clicked", lambda *_: self.view.reload())
        content.append(self.retry_button)
        if related_view is None:
            self.view = WebKit.WebView(network_session=application.network_session(connection), user_content_manager=WebKit.UserContentManager())
        else:
            self.view = WebKit.WebView(related_view=related_view, user_content_manager=WebKit.UserContentManager())
        self.view.set_hexpand(True)
        self.view.set_vexpand(True)
        settings = self.view.get_settings()
        settings.set_property("javascript-can-open-windows-automatically", False)
        settings.set_property("allow-file-access-from-file-urls", False)
        settings.set_property("allow-universal-access-from-file-urls", False)
        settings.set_property("media-playback-requires-user-gesture", True)
        self.view.connect("decide-policy", self.decide_policy)
        self.view.connect("create", self.create_window)
        self.view.connect("close", self.close_requested)
        self.view.connect("load-failed-with-tls-errors", self.tls_failed)
        self.view.connect("load-failed", self.load_failed)
        self.view.connect("load-changed", self.load_changed)
        self.view.connect("web-process-terminated", self.web_process_terminated)
        self.view.connect("run-file-chooser", self.file_chooser)
        self.view.connect("permission-request", self.permission_request)
        self.view.connect("notify::title", lambda *_: self.update_title())
        content.append(self.view)
        window.header.attach(self)

    def close_requested(self, _view):
        if len(self.window.pages) == 1:
            self.window.close()
        else:
            self.show_notice("This page has finished. You can close its window when your other work is ready.")

    def update_title(self):
        title = self.view.get_title() or "Amplifier"
        if self is self.window.active:
            self.window.set_title(f"{self.connection.name} — {title[:180]}")

    def show_notice(self, message):
        self.notice.set_text(message)
        self.notice.set_visible(True)

    def load(self, url=None):
        selected = url or self.connection.origin
        if not self.connection.owns(selected):
            raise ValueError("This window belongs to another computer.")
        self.settings_document = False
        self.view.load_uri(selected)

    def open_in_browser(self):
        url = self.view.get_uri()
        # An error/interstitial must not change the selected destination.
        self.owner.external(url if self.connection.owns(url or "") else self.connection.origin)

    def decide_policy(self, view, decision, kind):
        if kind in {WebKit.PolicyDecisionType.NAVIGATION_ACTION, WebKit.PolicyDecisionType.NEW_WINDOW_ACTION}:
            action = decision.get_navigation_action()
            url = action.get_request().get_uri()
            if self.connection.owns(url):
                decision.use()
            elif url == "about:blank":
                decision.use()
            elif (kind == WebKit.PolicyDecisionType.NAVIGATION_ACTION
                  and url == "about:srcdoc" and self.connection.owns(view.get_uri() or "")):
                # Appearance previews are inline documents, not another site.
                # WebKit keeps their iframe sandbox/CSP. This internal address
                # cannot name an external site or add native bridge authority.
                decision.use()
            else:
                decision.ignore()
                if action.is_user_gesture() and browser_url(url):
                    self.owner.external(url)
                else:
                    self.show_notice("This computer tried to open another site. Use Open in default browser to continue.")
            return True
        if kind == WebKit.PolicyDecisionType.RESPONSE:
            if not decision.is_mime_type_supported():
                decision.download()
                return True
        return False

    def create_window(self, view, action):
        url = action.get_request().get_uri()
        if not action.is_user_gesture():
            return None
        if self.connection.owns(url):
            window = Workspace(self.owner, self.connection, related_view=view)
            window.view.connect("ready-to-show", lambda *_: window.present())
            self.owner.workspaces.append(window)
            return window.view
        if browser_url(url):
            self.owner.external(url)
        return None

    def tls_failed(self, _view, _uri, _certificate, _errors):
        self._tls_failed = True
        self.show_notice("This computer's certificate is not trusted. Complete its normal certificate setup, then reopen Amplifier.")
        self.certificate_button.set_visible(self.connection.local)
        self.retry_button.set_visible(True)
        return True  # Handled error, never an allowance of this certificate.

    def load_failed(self, _view, _stage, _url, _error):
        if not self._tls_failed:
            self.show_notice("This computer could not be reached. Check its connection or use Open in default browser.")
            self.retry_button.set_visible(True)
        return True

    def load_changed(self, _view, event):
        self.window.header.navigation(self, event)
        if event == WebKit.LoadEvent.STARTED:
            self._tls_failed = False
        elif event == WebKit.LoadEvent.COMMITTED:
            self.notice.set_visible(False)
            self.certificate_button.set_visible(False)
            self.retry_button.set_visible(False)

    def web_process_terminated(self, _view, _reason):
        self.header_bound = False
        if self is self.window.active:
            self.window.header.reset()
        self.show_notice("This window stopped responding. Your work stays on the computer. Reopen this window or use your browser.")

    def file_chooser(self, _view, request):
        dialog = Gtk.FileDialog(title="Choose files")
        mime = request.get_mime_types()
        if mime:
            selected = Gtk.FileFilter()
            selected.set_name("Accepted files")
            for item in mime:
                selected.add_mime_type(item)
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(selected)
            dialog.set_filters(filters)
        multiple = request.get_select_multiple()
        def done(owner, result):
            try:
                if multiple:
                    files = owner.open_multiple_finish(result)
                    paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
                else:
                    paths = [owner.open_finish(result).get_path()]
                if not paths or any(path is None for path in paths):
                    request.cancel()
                else:
                    request.select_files(paths)
            except GLib.Error:
                request.cancel()
        if multiple:
            dialog.open_multiple(self.window, None, done)
        else:
            dialog.open(self.window, None, done)
        return True

    def permission_request(self, _view, request):
        # No remembered all-sites grant and no arbitrary bridge. The OS/engine
        # still owns protected capture. Unknown requests remain denied.
        names = {
            WebKit.ClipboardPermissionRequest: ("Allow clipboard access?", "This computer can read your clipboard for this request."),
            WebKit.UserMediaPermissionRequest: ("Allow camera or microphone access?", "This computer is requesting access to your camera or microphone."),
        }
        offered = next((v for cls, v in names.items() if isinstance(request, cls)), None)
        if offered is None or not self.connection.owns(self.view.get_uri() or ""):
            request.deny()
            self.show_notice("This request is not supported in this window. Open in default browser to continue.")
        else:
            captured = self.view.get_uri()
            def answer(yes):
                if yes and self.view.get_uri() == captured:
                    request.allow()
                else:
                    request.deny()
            choose(self.window, offered[0], offered[1], "Allow", answer)
        return True


class Amplifier(Gtk.Application):
    def __init__(self, *, config_root=None, data_root=None, local=None, external=None,
                 setup=None, startup=None):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.config_root = config_root or Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "amplifier-desktop"
        self.data_root = data_root or Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "amplifier-desktop"
        self.registry = Connections(self.config_root)
        private_directory(self.data_root)
        self.local = local or LocalService()
        self.setup = setup or Setup()
        self.startup = startup or Startup(self.config_root.parent)
        self._external = external or (lambda uri: Gio.AppInfo.launch_default_for_uri(uri, None))
        self.workspaces = []
        self.sessions = {}
        self.forgetting = set()
        self.computers_window = None
        self.settings_stack = None
        self.settings_pages = {}
        self.settings_target = None
        self.local_managed = False
        self.local_ready = False
        self.local_state = "unknown"
        self.local_busy = False
        self._local_observation = None
        self.setup_busy = False
        self.local_status = "Connect a computer"
        self._presented_status = None
        self.setup_message = ""
        self.setup_needs_attention = False
        self.setup_repair = False
        self.setup_options = {}
        self.maintenance_result = None
        self.maintenance_message = ""
        self.maintenance_needs_status = False
        self.tray = None
        self.status_timer = 0
        saved = next((item for item in self.registry.items.values() if item.local and item.binding), None)
        if saved:
            if local is None:
                self.local = LocalService(Path(saved.binding["root"]))
            self.local.expected_binding = saved.binding
            self.local_managed = True
        self.add_main_option("background", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             "Stay in the background without starting a service or opening a window", None)
        self.add_main_option("new-window", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             "Open a separate workspace", None)
        self.add_main_option("computers", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             "Show saved computers", None)
        self.add_main_option("settings", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             "Open Amplifier Settings without starting a service", None)
        self.add_main_option("computer", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             "Open an existing saved computer ID", "ID")

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.hold()
        for name, callback in {
            "settings": self.settings,
            "computers": self.computers,
            "new-window": self.new_window,
            "browser": self.current_browser,
            "reload": self.reload_workspace,
            "switch-computer": self.switch_computer,
            "fullscreen": self.fullscreen_workspace,
            "zoom-in": lambda: self.zoom(0.1),
            "zoom-out": lambda: self.zoom(-0.1),
            "zoom-reset": lambda: self.zoom(None),
            "start-local": self.open_local,
            "stop-local": lambda: self.confirm_service("stop"),
            "restart-local": lambda: self.confirm_service("restart"),
            "quit": self.request_quit,
        }.items():
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _action, _parameter, fn=callback: fn())
            self.add_action(action)
        self.set_accels_for_action("app.new-window", ["<Primary>n"])
        self.set_accels_for_action("app.browser", ["<Primary><Shift>b"])
        self.set_accels_for_action("app.reload", ["<Primary>r"])
        self.set_accels_for_action("app.fullscreen", ["F11"])
        self.set_accels_for_action("app.switch-computer", ["<Primary><Shift>k"])
        self.set_accels_for_action("app.quit", ["<Primary>q"])
        self.set_accels_for_action("app.settings", ["<Primary>comma"])
        self.set_accels_for_action("app.zoom-in", ["<Primary>plus", "<Primary>equal"])
        self.set_accels_for_action("app.zoom-out", ["<Primary>minus"])
        self.set_accels_for_action("app.zoom-reset", ["<Primary>0"])
        self.tray = Tray(self.activate, self.settings, lambda name: self.activate_action(name, None))
        self.status_timer = GLib.timeout_add_seconds(30, self.observe_local)
        self.observe_local()

    def do_shutdown(self):
        if self.status_timer:
            GLib.source_remove(self.status_timer)
            self.status_timer = 0
        if self.tray:
            self.tray.close()
        Gtk.Application.do_shutdown(self)

    def present_status(self, message):
        self.local_status = message
        presentation = (message, self.local_state, self.local_managed, self.local_busy, self.setup_busy,
                        self.setup_message, self.setup_needs_attention, self.maintenance_message,
                        self.maintenance_result, self.maintenance_needs_status)
        if presentation == self._presented_status:
            return
        self._presented_status = presentation
        if self.tray:
            self.tray.update(message, managed=self.local_managed,
                             busy=self.local_busy or self.setup_busy, state=self.local_state)
        self.rebuild_computers()

    def observe_local(self):
        # Sign-in startup is passive. Only an already bound local installation
        # is observed; a remote connection never grants lifecycle authority.
        saved = next((item for item in self.registry.items.values() if item.local and item.binding), None)
        if saved is None or self._local_observation is not None or self.local_busy or self.setup_busy:
            return GLib.SOURCE_CONTINUE
        observation = self._local_observation = object()
        def done(value, error):
            if self._local_observation is not observation:
                return
            self._local_observation = None
            if error:
                self.local_ready = False
                self.local_state = "unknown"
                self.present_status("Local connection needs attention")
                return
            self.local_managed = value["service"].get("registered") is True
            self.local_ready = value["ok"] is True
            self.local_state = self.observed_state(value)
            self.present_status(self.observed_status(value))
        self.local.expected_binding = saved.binding
        self.background(self.local.observe, done)
        return GLib.SOURCE_CONTINUE

    @staticmethod
    def observed_state(value):
        service = value["service"]
        if service.get("registered") is not True:
            return "unknown"
        if value["ok"] is True and service.get("ready") is True:
            return "running"
        return "stopped" if service.get("health", {}).get("service") == "stopped" else "unknown"

    @staticmethod
    def observed_status(value):
        if value["ok"] is True:
            return "Running on this computer"
        return ("Local service stopped" if value["service"].get("health", {}).get("service") == "stopped"
                else "Local connection needs attention")

    def do_command_line(self, command_line):
        options = command_line.get_options_dict()
        if options.contains("background"):
            return 0
        if options.contains("settings"):
            self.settings()
            return 0
        if options.contains("computers"):
            self.computers()
            return 0
        ident = options.lookup_value("computer", None)
        if ident:
            ident = ident.get_string()
            if ident not in self.registry.items:
                self.error("That saved computer is unavailable. Choose it again in Computers.")
                return 1
            self.open_connection(ident, new=options.contains("new-window"))
        elif options.contains("new-window"):
            self.new_window()
        else:
            self.activate()
        return 0

    def do_activate(self):
        if self.workspaces:
            self.workspaces[-1].present()
        elif self.registry.preferred:
            self.open_connection(self.registry.preferred)
        elif self.local.available():
            self.open_local()
        else:
            self.computers()

    def error(self, text):
        if not self.get_active_window():
            self.computers()
        Gtk.AlertDialog(message="Amplifier needs attention", detail=str(text)).show(self.get_active_window())

    def external(self, uri):
        if not browser_url(uri):
            self.error("This link cannot be opened in a browser.")
            return
        try:
            self._external(uri)
        except GLib.Error:
            self.error("Your default browser could not be opened.")

    def network_session(self, connection):
        if connection.id not in self.sessions:
            root = private_directory(self.data_root / connection.id)
            data = private_directory(root / "website")
            cache = private_directory(root / "cache")
            session = WebKit.NetworkSession.new(str(data), str(cache))
            session.get_cookie_manager().set_persistent_storage(
                str(data / "cookies.sqlite"), WebKit.CookiePersistentStorage.SQLITE)
            session.set_tls_errors_policy(WebKit.TLSErrorsPolicy.FAIL)
            session.set_persistent_credential_storage_enabled(False)
            session.connect("download-started", lambda _session, download: self.download(connection, download))
            self.sessions[connection.id] = session
        return self.sessions[connection.id]

    def open_connection(self, ident, *, new=False, url=None):
        if ident in self.forgetting:
            self.error("This computer is being forgotten. Wait for that to finish.")
            return
        connection = self.registry.items[ident]
        if connection.local and not self.local_ready:
            self.open_local(new=new, url=url)
            return
        if not new:
            for window in reversed(self.workspaces):
                if window.has_connection(ident):
                    window.select_connection(ident)
                    window.present()
                    # Ordinary reopen preserves the loaded page and unsent input.
                    if url and window.view.get_uri() != url:
                        self.error("This computer is already open. Open a new window to visit a different chat without losing your draft.")
                    return window
        window = Workspace(self, connection)
        self.workspaces.append(window)
        window.load(url)
        window.present()
        return window

    def new_window(self):
        current = self.get_active_window()
        if isinstance(current, Workspace):
            self.open_connection(current.connection.id, new=True)
        elif self.registry.preferred:
            self.open_connection(self.registry.preferred, new=True)
        else:
            self.computers()

    def current_browser(self):
        current = self.get_active_window()
        if isinstance(current, Workspace):
            current.open_in_browser()

    def reload_workspace(self):
        window = self.get_active_window()
        if isinstance(window, Workspace):
            window.view.reload()

    def fullscreen_workspace(self):
        window = self.get_active_window()
        if isinstance(window, Workspace):
            window.unfullscreen() if window.is_fullscreen() else window.fullscreen()

    def switch_computer(self):
        window = self.get_active_window()
        if isinstance(window, Workspace):
            window.header.open_computer_menu()

    def zoom(self, change):
        window = self.get_active_window()
        if isinstance(window, Workspace):
            level = 1.0 if change is None else min(5.0, max(0.25, round(window.view.get_zoom_level() + change, 2)))
            window.view.set_zoom_level(level)

    def background(self, work, completed):
        def run():
            try:
                result, error = work(), None
            except Exception as exc:
                result, error = None, exc
            GLib.idle_add(finish, result, error)
        def finish(result, error):
            completed(result, error)
            return GLib.SOURCE_REMOVE
        threading.Thread(target=run, daemon=True).start()

    def open_local(self, *, new=False, url=None):
        if self.local_busy or self.setup_busy:
            return
        if not self.local.available():
            if self.local.issue:
                self.local_ready = False
                self.local_state = "unknown"
                self.setup_message = self.local.issue
                self.settings("updates")
                return
            self.install_local()
            return
        existing = next((x for x in self.registry.items.values() if x.local), None)
        self.local.expected_binding = existing.binding if existing else None
        # A passive read must not consume an explicit Open. The adapter's lock
        # serializes the accepted action; its result supersedes the earlier read.
        self._local_observation = None
        self.local_busy = True
        self.present_status("Opening Amplifier…")
        def done(value, error):
            self.local_busy = False
            self.local_managed = self.local_managed or self.local.managed is True
            if error:
                self.local_ready = False
                self.local_state = "unknown"
                self.present_status("Local connection needs attention")
                self.error(error)
                return
            try:
                connection = self.register_local(value)
            except (KeyError, TypeError, ValueError, OSError) as error:
                self.local_ready = False
                self.local_state = "unknown"
                self.present_status("Local connection needs attention")
                self.error(error)
                return
            self.local_managed = True
            self.local_ready = True
            self.local_state = "running"
            self.present_status("Running on this computer")
            self.open_connection(connection.id, new=new, url=url)
        self.background(self.local.start, done)

    def register_local(self, value):
        binding = LocalService.binding(value)
        existing = next((x for x in self.registry.items.values() if x.local), None)
        if existing:
            if existing.origin != binding["origin"] or (existing.binding and existing.binding != binding):
                raise ValueError("The local installation changed. Its saved windows and sign-in were kept. Forget the old connection in Computers before connecting again.")
            if existing.binding is None:
                # Upgrade only the previously observed local address; keep its
                # registration and website data. Future observations bind all fields.
                existing = Connection(existing.id, existing.name, existing.origin, True, binding)
                self.registry.items[existing.id] = existing
                self.registry.save()
        else:
            existing = Connection.create("This computer", binding["origin"], local=True,
                retained_local_http=value["network"].get("mode") == "retained-loopback-http", binding=binding)
            self.registry.add(existing)
        self.local.expected_binding = binding
        return existing

    def install_local(self, *, make_private=False, repair=False):
        if self.local_busy or self.setup_busy:
            return
        if not self.setup.available():
            self.computers()
            self.error("Install the complete Amplifier Ubuntu package to use this computer. You can still add another computer.")
            return
        continuation = self.setup_needs_attention and self.setup_repair == repair
        self.setup_busy = True
        self.setup_repair = repair
        self._local_observation = None
        self.setup_needs_attention = False
        self.setup_message = "Repairing Amplifier. Your chats and settings are kept." if repair else "Installing Amplifier. Keep the app running until setup finishes."
        self.computers()
        self.present_status("Repairing Amplifier…" if repair else "Installing Amplifier…")
        saved = next((x for x in self.registry.items.values() if x.local and x.binding), None)
        if not continuation:
            self.setup_options = ({"repair": True, "home": saved.binding["home"] if saved else None,
                                   "no_start": self.local_state == "stopped"} if repair else {})
        options = dict(self.setup_options)
        def work():
            result = self.setup.run(make_private=make_private, **options)
            if result.get("ok") is not True or result.get("status") not in {"ready", "installed"}:
                return result, None, None
            # Only the local installed bootstrap supplies these paths. Confirm
            # its exact installation independently before saving a connection.
            binding = LocalService.binding(result)
            local = LocalService(Path(binding["root"]))
            local.expected_binding = binding
            return result, local, local.observe()
        def done(values, error):
            self.setup_busy = False
            if error:
                self.setup_needs_attention = True
                self.local_ready = False
                self.local_state = "unknown"
                self.setup_message = str(error)
                self.present_status("Setup needs attention")
                return
            result, local, observed = values
            if result.get("status") == "confirmation-required" and result.get("sharedFolderPrivacy"):
                self.setup_needs_attention = True
                self.setup_message = "Your existing Amplifier folder needs to be private to your account."
                self.present_status("Setup needs your permission")
                choose(self.computers_window, "Make the Amplifier folder private?",
                       "Only your account will be able to open this folder. Your chats and settings stay in place.",
                       "Make private and continue", lambda yes: self.install_local(make_private=True, repair=repair) if yes else None)
                return
            if observed is None:
                self.setup_needs_attention = True
                self.local_ready = False
                self.local_state = "unknown"
                self.setup_message = result.get("message") or "Setup could not finish. Reopen setup to check its saved progress."
                self.present_status("Setup needs attention")
                return
            try:
                connection = self.register_local(observed)
                local.expected_binding = connection.binding
                self.local = local
                self.local_managed = observed["service"].get("registered") is True
                self.local_ready = observed["ok"] is True
                self.local_state = self.observed_state(observed)
                if result.get("kind") == "fresh":
                    self.startup.set(True, new_default=True)
                self.setup_message = "" if self.local_ready else "Amplifier is installed. Open this computer when you’re ready to start it."
                self.present_status(self.observed_status(observed))
                if self.local_ready:
                    self.open_connection(connection.id)
            except (KeyError, TypeError, ValueError, OSError) as error:
                self.setup_needs_attention = True
                self.local_ready = False
                self.local_state = "unknown"
                self.setup_message = str(error)
                self.present_status("Setup needs attention")
        self.background(work, done)

    def open_certificate_setup(self):
        # A fixed public guide from the local setup owner, never a remote path
        # or executable. WebKit retains ordinary certificate verification.
        try:
            import stat
            guide = self.local.root / "browser-setup/index.html"
            for path in (self.local.root, guide.parent, guide):
                info = path.lstat()
                if info.st_uid != os.getuid() or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
                    raise ValueError("The local certificate guide changed. Open the Amplifier installer.")
            if not guide.is_file():
                raise ValueError("Open the Amplifier installer to complete certificate setup.")
            self._external(guide.as_uri())
        except (ValueError, OSError, GLib.Error) as error:
            self.error(error)

    def confirm_service(self, command, *, quitting=False):
        if self.local_busy or self.setup_busy:
            self.error("Setup or a service command is still running. Let it finish before continuing.")
            return
        if not self.local_managed:
            if quitting:
                self.quit()
            return
        title = "Quit Amplifier?" if quitting else ("Stop local Amplifier?" if command == "stop" else "Restart local Amplifier?")
        detail = "Work on this computer may be interrupted. Your saved conversations are kept. Remote computers will keep running."
        def answer(yes):
            if not yes:
                return
            self.local_busy = True
            self._local_observation = None
            self.present_status("Stopping Amplifier…" if command == "stop" else "Restarting Amplifier…")
            def done(value, error):
                self.local_busy = False
                if error:
                    self.local_ready = False
                    self.local_state = "unknown"
                    self.present_status("Local connection needs attention")
                    self.error(error)
                elif quitting:
                    self.quit()
                else:
                    self.local_ready = command != "stop"
                    self.local_state = "stopped" if command == "stop" else "running"
                    self.present_status("Local service stopped" if command == "stop" else "Running on this computer")
                    for window in self.workspaces:
                        if window.connection.local:
                            window.show_notice("The local service is stopped." if command == "stop" else "The local service restarted. Reconnect to see its current state.")
            self.background(getattr(self.local, command), done)
        choose(self.get_active_window(), title, detail,
               "Quit and stop" if quitting else command.capitalize(), answer)

    def request_quit(self):
        self.confirm_service("stop", quitting=True)

    def computers(self):
        self.settings("computers")

    def settings(self, group="general"):
        if group not in SETTINGS_GROUPS:
            group = "general"
        active = self.get_active_window()
        if isinstance(active, Workspace):
            self.settings_target = active.connection.id
        if self.settings_target not in self.registry.items:
            self.settings_target = self.registry.preferred
        if self.computers_window:
            self.settings_stack.set_visible_child_name(group)
            self.rebuild_computers()
            self.computers_window.present()
            return
        window = Gtk.ApplicationWindow(application=self, title="Settings — Amplifier",
                                       default_width=820, default_height=580)
        self.computers_window = window
        window.connect("close-request", lambda *_: self._computers_closed())
        layout = Gtk.Box(spacing=16)
        self.settings_stack = Gtk.Stack(hexpand=True, vexpand=True)
        sidebar = Gtk.StackSidebar(stack=self.settings_stack)
        layout.append(sidebar)
        layout.append(self.settings_stack)
        for ident, (title, _) in SETTINGS_GROUPS.items():
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                           margin_top=20, margin_bottom=20, margin_start=8, margin_end=20)
            self.settings_pages[ident] = page
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
            scroll.set_child(page)
            self.settings_stack.add_titled(scroll, ident, title)
        self.settings_stack.set_visible_child_name(group)
        window.set_child(layout)
        self.rebuild_computers()
        window.present()

    def _computers_closed(self):
        self.computers_window = None
        self.settings_stack = None
        self.settings_pages = {}
        return False

    def open_host_settings(self, group):
        connection = self.registry.items.get(self.settings_target)
        if group not in SETTINGS_GROUPS or connection is None or (connection.local and not self.local_ready):
            self.error("Start this computer or choose an available saved computer. Your workspace was kept.")
            return
        if connection.id in self.forgetting:
            self.error("This computer is being forgotten. Wait for that to finish.")
            return
        for window in reversed(self.workspaces):
            page = window.pages.get(connection.id)
            if page is None:
                continue
            address = page.view.get_uri() or ""
            if page.settings_document and connection.owns(address):
                # Settings can itself hold unfinished edits. Focus its retained
                # document where the person left it, including an inactive page.
                window.select_connection(connection.id)
                window.present()
                return window
        # A separate retained document uses the exact registration's WebKit
        # session. Never navigate or reload a work document to open an editor.
        window = self.open_connection(connection.id, new=True,
                                      url=connection.origin + "/?settings=" + SETTINGS_GROUPS[group][1])
        if window is not None:
            # The host consumes its entry query after opening Settings. Keep
            # this document's purpose with its existing registration/page.
            window.pages[connection.id].settings_document = True
        return window

    def run_maintenance(self, action):
        if self.local_busy or self.setup_busy or (action != "status" and self.maintenance_needs_status):
            return
        if action == "repair":
            self.repair_with_installer()
            return
        def run():
            if self.local_busy or self.setup_busy or (action != "status" and self.maintenance_needs_status):
                return
            self.local_busy = True
            if action != "status":
                self.maintenance_needs_status = True
            self._local_observation = None
            self.maintenance_message = "Reading current status…" if action == "status" else "Waiting for Amplifier’s result…"
            self.present_status(self.local_status)
            def done(result, error):
                self.local_busy = False
                if error:
                    self.local_ready = False
                    self.local_state = "unknown"
                    self.maintenance_message = str(error)
                else:
                    self.maintenance_result = result
                    if action == "status":
                        if result.get("ok") is True or result.get("service") == "stopped":
                            self.maintenance_needs_status = False
                    else:
                        self.maintenance_needs_status = result.get("status") in {"accepted", "unknown"}
                    current = result.get("maintenance", {}).get("updates", {}).get("currentStatus", {})
                    self.maintenance_message = (" — ".join(str(current[k]) for k in ("title", "detail") if current.get(k))
                                                or result.get("message") or "The request outcome is not confirmed. Refresh status before trying again.")
                self.present_status(self.local_status)
                self.observe_local()
            self.background(lambda: self.local.maintenance(action), done)
        run()

    def repair_with_installer(self):
        if self.local_busy or self.setup_busy:
            return
        choose(self.get_active_window(), "Repair using Amplifier Setup?",
               "The installed setup checks this installation before repairing it. Your chats and settings are kept. Running work may need to stop. A stopped service stays stopped.",
               "Repair", lambda yes: self.install_local(repair=True) if yes else None)

    def rebuild_computers(self):
        for window in self.workspaces:
            window.registry_changed()
        if self.computers_window is None:
            return
        for page in self.settings_pages.values():
            while page.get_first_child():
                page.remove(page.get_first_child())
        box = self.settings_pages["computers"]
        available = self.local.available()
        local = Gtk.Button(label="Check setup" if self.setup_needs_attention else
                           "Open this computer" if available else
                           "Check installation" if self.local.issue else "Install Amplifier")
        local.set_sensitive(not self.local_busy and not self.setup_busy)
        local.connect("clicked", lambda *_: self.install_local(repair=self.setup_repair) if self.setup_needs_attention else self.open_local())
        box.append(local)
        if self.setup_message:
            box.append(Gtk.Label(label=self.setup_message, wrap=True, xalign=0, selectable=True))
        elif self.local_managed:
            box.append(Gtk.Label(label=self.local_status, xalign=0))
        general = self.settings_pages["general"]
        general.append(Gtk.Label(label="This Ubuntu app", xalign=0))
        general.append(Gtk.Label(label=self.local_status, xalign=0, wrap=True))
        if self.local.issue:
            general.append(Gtk.Label(label=self.local.issue, xalign=0, wrap=True))
        if any(item.local for item in self.registry.items.values()):
            try:
                enabled = self.startup.enabled()
                startup = Gtk.CheckButton(label="Keep Amplifier available at sign-in", active=enabled is True)
                startup.connect("toggled", self.change_startup)
                general.append(startup)
            except (ValueError, OSError):
                general.append(Gtk.Label(label="Startup is managed in Ubuntu’s Startup Applications.", wrap=True, xalign=0))
            controls = Gtk.Box(spacing=8)
            for label, command in [("Start", "start"), ("Stop…", "stop"), ("Restart…", "restart")]:
                state = "stopped" if command == "start" else "running"
                control = Gtk.Button(label=label, sensitive=self.local_managed and self.local_state == state
                                     and not self.local_busy and not self.setup_busy)
                control.connect("clicked", lambda _button, name=command:
                                self.open_local() if name == "start" else self.confirm_service(name))
                controls.append(control)
            general.append(controls)
        if not self.registry.items:
            box.append(Gtk.Label(label="Use Amplifier here or connect another computer.", wrap=True))
        for connection in self.registry.items.values():
            row = Gtk.Box(spacing=8)
            label = Gtk.Label(label=f"{connection.name}\n{connection.origin}", xalign=0,
                              hexpand=True, ellipsize=3)
            row.append(label)
            button = Gtk.Button(label="Open")
            button.connect("clicked", lambda _b, ident=connection.id: self.open_connection(ident))
            row.append(button)
            default = Gtk.Button(label="Default" if self.registry.preferred == connection.id else "Make Default",
                                 sensitive=self.registry.preferred != connection.id)
            default.connect("clicked", lambda _b, ident=connection.id: self.make_default(ident))
            row.append(default)
            rename = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text="Rename computer")
            rename.connect("clicked", lambda _b, ident=connection.id: self.rename_computer(ident))
            row.append(rename)
            forget = Gtk.Button(icon_name="edit-delete-symbolic", tooltip_text="Forget computer")
            forget.connect("clicked", lambda _b, ident=connection.id: self.forget_computer(ident))
            row.append(forget)
            box.append(row)
        add = Gtk.Button(label="Add computer")
        add.connect("clicked", lambda *_: self.add_computer())
        box.append(add)
        quit_button = Gtk.Button(label="Quit Amplifier…")
        quit_button.connect("clicked", lambda *_: self.request_quit())
        box.append(quit_button)
        appearance = self.settings_pages["appearance"]
        appearance.append(Gtk.Label(label="Native controls follow Ubuntu’s appearance. Web workspace appearance belongs to the selected computer.", wrap=True, xalign=0))
        privacy = self.settings_pages["privacy"]
        privacy.append(Gtk.Label(label="Close a computer’s windows before forgetting it. Forget removes this app’s saved sign-in. It does not delete that computer’s chats or stop its work.", wrap=True, xalign=0))
        manage = Gtk.Button(label="Manage saved computers")
        manage.connect("clicked", lambda *_: self.computers())
        privacy.append(manage)
        updates = self.settings_pages["updates"]
        updates.append(Gtk.Label(label="Amplifier service on this computer", xalign=0))
        updates.append(Gtk.Label(label=self.local_status, xalign=0, wrap=True))
        if self.local.issue:
            updates.append(Gtk.Label(label=self.local.issue, wrap=True, xalign=0))
        updates.append(Gtk.Label(label="Ubuntu manages the desktop app and WebKit. Their update status is not checked here. Amplifier manages its installed service and tools.", wrap=True, xalign=0))
        if self.setup_message:
            updates.append(Gtk.Label(label=self.setup_message, wrap=True, xalign=0))
        if self.maintenance_message:
            updates.append(Gtk.Label(label=self.maintenance_message, wrap=True, xalign=0, selectable=True))
        observed = (self.maintenance_result or {}).get("maintenance", {})
        for part in observed.get("parts", []):
            if isinstance(part, dict):
                updates.append(Gtk.Label(label=f"{part.get('name') or part.get('id')}: {part.get('version') or part.get('current') or 'Not observed'}", wrap=True, xalign=0))
        for label, action in [("Refresh status", "status"), ("Check for updates", "check"),
                              ("Update Amplifier", "update"), ("Repair Amplifier…", "repair")]:
            enabled = available and self.local_managed and not self.local_busy and not self.setup_busy
            if action in {"check", "update"}:
                enabled = enabled and self.local_ready
            if action == "repair":
                enabled = (bool(available or self.local.issue or self.local_managed) and self.setup.available()
                           and not self.local_busy and not self.setup_busy)
            if action != "status" and self.maintenance_needs_status:
                enabled = False
            button = Gtk.Button(label=label, sensitive=enabled)
            button.connect("clicked", lambda _button, name=action: self.run_maintenance(name))
            updates.append(button)
        if (available or self.local.issue or self.local_managed) and not self.setup.available():
            updates.append(Gtk.Label(label="Install the complete Amplifier Ubuntu package to repair the local service. Saved computers remain available.", wrap=True, xalign=0))
        connection = self.registry.items.get(self.settings_target)
        for ident, page in self.settings_pages.items():
            if connection:
                label = f"Open settings for {connection.name}"
                button = Gtk.Button(label=label, sensitive=not connection.local or self.local_ready)
                button.connect("clicked", lambda _button, name=ident: self.open_host_settings(name))
                page.append(button)
            else:
                page.append(Gtk.Label(label="Connect a computer to change its settings. Native settings remain available here.", wrap=True, xalign=0))

    def make_default(self, ident):
        if ident in self.registry.items and ident not in self.forgetting:
            self.registry.preferred = ident
            self.registry.save()
            self.rebuild_computers()

    def change_startup(self, button):
        try:
            self.startup.set(button.get_active())
        except (ValueError, OSError) as error:
            self.error(error)
            self.rebuild_computers()

    def text_form(self, title, fields, apply):
        window = Gtk.Window(title=title, transient_for=self.get_active_window(), modal=True,
                            default_width=480)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=20, margin_bottom=20, margin_start=20, margin_end=20)
        entries = []
        for label, value in fields:
            box.append(Gtk.Label(label=label, xalign=0))
            entry = Gtk.Entry(text=value, activates_default=True)
            entries.append(entry)
            box.append(entry)
        error_label = Gtk.Label(wrap=True, visible=False, xalign=0)
        box.append(error_label)
        submit = Gtk.Button(label="Save")
        def save(*_):
            try:
                apply([entry.get_text() for entry in entries])
                window.destroy()
                self.rebuild_computers()
            except (OSError, ValueError) as error:
                error_label.set_text(str(error))
                error_label.set_visible(True)
        submit.connect("clicked", save)
        box.append(submit)
        window.set_default_widget(submit)
        window.set_child(box)
        window.present()

    def add_computer(self):
        self.text_form("Add computer", [("Name", ""), ("HTTPS address", "https://")],
                       lambda values: self.registry.add(Connection.create(values[0], values[1])))

    def rename_computer(self, ident):
        self.text_form("Rename computer", [("Name", self.registry.items[ident].name)],
                       lambda values: self.registry.rename(ident, values[0]))

    def forget_computer(self, ident):
        if ident in self.forgetting:
            return
        if any(w.has_connection(ident) for w in self.workspaces):
            self.error("Close this computer's windows first so unfinished input can be kept or sent.")
            return
        def answer(yes):
            if not yes:
                return
            if ident not in self.registry.items:
                return
            if any(w.has_connection(ident) for w in self.workspaces):
                self.error("This computer was opened again. Close its windows before forgetting it.")
                return
            connection = self.registry.items[ident]
            if connection.local and self.local_busy:
                self.error("The local service command is still running. Let it finish first.")
                return
            self.forgetting.add(ident)
            session = self.network_session(connection)
            manager = session.get_website_data_manager()
            def cleared(owner, result):
                try:
                    if not owner.clear_finish(result):
                        raise ValueError("Website data was not cleared")
                except (GLib.Error, ValueError):
                    self.forgetting.discard(ident)
                    self.error("The computer's saved sign-in could not be removed. It is still listed.")
                    return
                self.registry.forget(ident)
                self.sessions.pop(ident, None)
                self.forgetting.discard(ident)
                self.rebuild_computers()
            manager.clear(WebKit.WebsiteDataTypes.ALL, 0, None, cleared)
        choose(self.computers_window, "Forget this computer?",
               "Its saved sign-in will be removed from this app. Remote work will not be deleted or stopped.",
               "Forget", answer)

    def download(self, connection, download):
        def destination(_download, suggested):
            windows = [w for w in self.workspaces if w.connection.id == connection.id]
            parent = windows[-1] if windows else self.get_active_window()
            name = Path(suggested or "download").name.replace("\x00", "") or "download"
            dialog = Gtk.FileDialog(title="Save file", initial_name=name)
            def selected(owner, result):
                try:
                    file = owner.save_finish(result)
                    path = file.get_path()
                    if not path:
                        download.cancel()
                        return
                    download.set_allow_overwrite(True)  # The native chooser confirms replacement.
                    download.set_destination(path)
                except GLib.Error:
                    download.cancel()
            dialog.save(parent, None, selected)
            return True
        download.connect("decide-destination", destination)


def main(argv=None):
    import sys
    try:
        app = Amplifier()
        return app.run(argv or sys.argv)
    except (OSError, ValueError) as error:
        print("Amplifier could not open: " + str(error), file=sys.stderr)
        return 1
