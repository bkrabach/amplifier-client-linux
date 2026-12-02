"""GTK workspace around the host's web client. There is deliberately no JS bridge."""
from __future__ import annotations

import os
from pathlib import Path
import threading
from urllib.parse import urlsplit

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

APP_ID = "io.github.bkrabach.Amplifier"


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
        self.connection = connection  # This window's destination never follows a global selection.
        self.pending_dialogs = []
        self._tls_failed = False
        self.set_title(f"{connection.name} — Amplifier")
        header = Gtk.HeaderBar()
        title = Gtk.Label(label=connection.name, ellipsize=3)
        title.set_tooltip_text(connection.origin)
        header.set_title_widget(title)
        self.set_titlebar(header)
        computers = Gtk.Button(icon_name="computer-symbolic", tooltip_text="Computers")
        computers.connect("clicked", lambda *_: application.computers())
        header.pack_start(computers)
        another = Gtk.Button(icon_name="window-new-symbolic", tooltip_text="New window")
        another.connect("clicked", lambda *_: application.open_connection(connection.id, new=True))
        header.pack_start(another)
        external = Gtk.Button(icon_name="web-browser-symbolic", tooltip_text="Open in default browser")
        external.connect("clicked", lambda *_: self.open_in_browser())
        header.pack_end(external)
        menu = Gio.Menu()
        menu.append("Computers", "app.computers")
        menu.append("New window", "app.new-window")
        menu.append("Open in default browser", "app.browser")
        zoom = Gio.Menu()
        zoom.append("Zoom in", "app.zoom-in")
        zoom.append("Zoom out", "app.zoom-out")
        zoom.append("Actual size", "app.zoom-reset")
        menu.append_section(None, zoom)
        if connection.local:
            service = Gio.Menu()
            service.append("Start local service", "app.start-local")
            service.append("Stop local service…", "app.stop-local")
            service.append("Restart local service…", "app.restart-local")
            menu.append_section(None, service)
        menu.append("Quit Amplifier…", "app.quit")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu))

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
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
            self.view = WebKit.WebView(network_session=application.network_session(connection))
        else:
            self.view = WebKit.WebView(related_view=related_view)
        self.view.set_hexpand(True)
        self.view.set_vexpand(True)
        settings = self.view.get_settings()
        settings.set_property("javascript-can-open-windows-automatically", False)
        settings.set_property("allow-file-access-from-file-urls", False)
        settings.set_property("allow-universal-access-from-file-urls", False)
        settings.set_property("media-playback-requires-user-gesture", True)
        self.view.connect("decide-policy", self.decide_policy)
        self.view.connect("create", self.create_window)
        self.view.connect("close", lambda *_: self.close())
        self.view.connect("load-failed-with-tls-errors", self.tls_failed)
        self.view.connect("load-failed", self.load_failed)
        self.view.connect("load-changed", self.load_changed)
        self.view.connect("web-process-terminated", self.web_process_terminated)
        self.view.connect("run-file-chooser", self.file_chooser)
        self.view.connect("permission-request", self.permission_request)
        self.view.connect("notify::title", lambda *_: self.update_title())
        content.append(self.view)
        self.set_child(content)
        self.connect("close-request", self.closing)

    def update_title(self):
        title = self.view.get_title() or "Amplifier"
        self.set_title(f"{self.connection.name} — {title[:180]}")

    def show_notice(self, message):
        self.notice.set_text(message)
        self.notice.set_visible(True)

    def load(self, url=None):
        selected = url or self.connection.origin
        if not self.connection.owns(selected):
            raise ValueError("This window belongs to another computer.")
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
        if event == WebKit.LoadEvent.STARTED:
            self._tls_failed = False
        elif event == WebKit.LoadEvent.COMMITTED:
            self.notice.set_visible(False)
            self.certificate_button.set_visible(False)
            self.retry_button.set_visible(False)

    def web_process_terminated(self, _view, _reason):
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
            dialog.open_multiple(self, None, done)
        else:
            dialog.open(self, None, done)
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
            choose(self, offered[0], offered[1], "Allow", answer)
        return True

    def closing(self, _window):
        if self in self.owner.workspaces:
            self.owner.workspaces.remove(self)
        return False  # Application hold keeps service/work independent of windows.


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
        self.local_managed = False
        self.local_ready = False
        self.local_busy = False
        self.setup_busy = False
        self.local_status = "Connect a computer"
        self._presented_status = None
        self.setup_message = ""
        self.setup_needs_attention = False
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
        self.add_main_option("computer", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             "Open an existing saved computer ID", "ID")

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.hold()
        for name, callback in {
            "computers": self.computers,
            "new-window": self.new_window,
            "browser": self.current_browser,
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
        self.set_accels_for_action("app.quit", ["<Primary>q"])
        self.set_accels_for_action("app.computers", ["<Primary>comma"])
        self.set_accels_for_action("app.zoom-in", ["<Primary>plus", "<Primary>equal"])
        self.set_accels_for_action("app.zoom-out", ["<Primary>minus"])
        self.set_accels_for_action("app.zoom-reset", ["<Primary>0"])
        self.tray = Tray(self.activate, self.computers, lambda name: self.activate_action(name, None))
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
        presentation = (message, self.local_managed, self.local_busy, self.setup_busy,
                        self.setup_message, self.setup_needs_attention)
        if presentation == self._presented_status:
            return
        self._presented_status = presentation
        if self.tray:
            self.tray.update(message, managed=self.local_managed,
                             busy=self.local_busy or self.setup_busy)
        self.rebuild_computers()

    def observe_local(self):
        # Sign-in startup is passive. Only an already bound local installation
        # is observed; a remote connection never grants lifecycle authority.
        saved = next((item for item in self.registry.items.values() if item.local and item.binding), None)
        if saved is None or self.local_busy or self.setup_busy:
            return GLib.SOURCE_CONTINUE
        self.local_busy = True
        def done(value, error):
            self.local_busy = False
            if error:
                self.local_ready = False
                self.present_status("Local connection needs attention")
                return
            self.local_managed = value["service"].get("registered") is True
            self.local_ready = value["ok"] is True
            self.present_status(self.observed_status(value))
        self.local.expected_binding = saved.binding
        self.background(self.local.observe, done)
        return GLib.SOURCE_CONTINUE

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
        if self.registry.preferred != ident:
            self.registry.preferred = ident
            self.registry.save()
        if not new:
            for window in reversed(self.workspaces):
                if window.connection.id == ident:
                    window.present()
                    # Ordinary reopen preserves the loaded page and unsent input.
                    if url and window.view.get_uri() != url:
                        self.error("This computer is already open. Open a new window to visit a different chat without losing your draft.")
                    return
        window = Workspace(self, connection)
        self.workspaces.append(window)
        window.load(url)
        window.present()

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
            self.install_local()
            return
        existing = next((x for x in self.registry.items.values() if x.local), None)
        self.local.expected_binding = existing.binding if existing else None
        self.local_busy = True
        self.present_status("Opening Amplifier…")
        def done(value, error):
            self.local_busy = False
            self.local_managed = self.local_managed or self.local.managed is True
            if error:
                self.present_status("Local connection needs attention")
                self.error(error)
                return
            try:
                connection = self.register_local(value)
            except (KeyError, TypeError, ValueError, OSError) as error:
                self.present_status("Local connection needs attention")
                self.error(error)
                return
            self.local_managed = True
            self.local_ready = True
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

    def install_local(self, *, make_private=False):
        if self.local_busy or self.setup_busy:
            return
        if not self.setup.available():
            self.computers()
            self.error("Install the complete Amplifier Ubuntu package to use this computer. You can still add another computer.")
            return
        self.setup_busy = True
        self.setup_needs_attention = False
        self.setup_message = "Installing Amplifier. Keep the app running until setup finishes."
        self.computers()
        self.present_status("Installing Amplifier…")
        def work():
            result = self.setup.run(make_private=make_private)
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
                       "Make private and continue", lambda yes: self.install_local(make_private=True) if yes else None)
                return
            if observed is None:
                self.setup_needs_attention = True
                self.setup_message = result.get("message") or "Setup could not finish. Reopen setup to check its saved progress."
                self.present_status("Setup needs attention")
                return
            try:
                connection = self.register_local(observed)
                local.expected_binding = connection.binding
                self.local = local
                self.local_managed = observed["service"].get("registered") is True
                self.local_ready = observed["ok"] is True
                if result.get("kind") == "fresh":
                    self.startup.set(True, new_default=True)
                self.setup_message = "" if self.local_ready else "Amplifier is installed. Open this computer when you’re ready to start it."
                self.present_status(self.observed_status(observed))
                if self.local_ready:
                    self.open_connection(connection.id)
            except (KeyError, TypeError, ValueError, OSError) as error:
                self.setup_needs_attention = True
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
            self.present_status("Stopping Amplifier…" if command == "stop" else "Restarting Amplifier…")
            def done(value, error):
                self.local_busy = False
                if error:
                    self.local_ready = False
                    self.present_status("Local connection needs attention")
                    self.error(error)
                elif quitting:
                    self.quit()
                else:
                    self.local_ready = command != "stop"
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
        if self.computers_window:
            self.computers_window.present()
            return
        window = Gtk.ApplicationWindow(application=self, title="Computers — Amplifier",
                                       default_width=580, default_height=420)
        self.computers_window = window
        window.connect("close-request", lambda *_: self._computers_closed())
        self.rebuild_computers()
        window.present()

    def _computers_closed(self):
        self.computers_window = None
        return False

    def rebuild_computers(self):
        if self.computers_window is None:
            return
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=20, margin_bottom=20, margin_start=20, margin_end=20)
        local = Gtk.Button(label="Check setup" if self.setup_needs_attention else
                           "Open this computer" if self.local.available() else "Install Amplifier")
        local.set_sensitive(not self.local_busy and not self.setup_busy)
        local.connect("clicked", lambda *_: self.install_local() if self.setup_needs_attention else self.open_local())
        box.append(local)
        if self.setup_message:
            box.append(Gtk.Label(label=self.setup_message, wrap=True, xalign=0, selectable=True))
        elif self.local_managed:
            box.append(Gtk.Label(label=self.local_status, xalign=0))
        if any(item.local for item in self.registry.items.values()):
            try:
                enabled = self.startup.enabled()
                startup = Gtk.CheckButton(label="Keep Amplifier available at sign-in", active=enabled is True)
                startup.connect("toggled", self.change_startup)
                box.append(startup)
            except (ValueError, OSError):
                box.append(Gtk.Label(label="Startup is managed in Ubuntu’s Startup Applications.", wrap=True, xalign=0))
            controls = Gtk.Box(spacing=8)
            for label, command in [("Stop…", "stop"), ("Restart…", "restart")]:
                control = Gtk.Button(label=label, sensitive=self.local_managed and not self.local_busy and not self.setup_busy)
                control.connect("clicked", lambda _button, name=command: self.confirm_service(name))
                controls.append(control)
            box.append(controls)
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
        self.computers_window.set_child(box)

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
        if any(w.connection.id == ident for w in self.workspaces):
            self.error("Close this computer's windows first so unfinished input can be kept or sent.")
            return
        def answer(yes):
            if not yes:
                return
            if ident not in self.registry.items:
                return
            if any(w.connection.id == ident for w in self.workspaces):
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
