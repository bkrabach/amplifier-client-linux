"""GTK window controls around the shared web header, with a native fallback."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

from gi.repository import Gdk, Gio, GLib, Gtk, WebKit
from . import window_presentation as wire


class HeaderLayout(Gtk.OverlayLayout):
    def do_allocate(self, widget, width, height, baseline):
        Gtk.OverlayLayout.do_allocate(self, widget, width, height, baseline)
        if widget.size != (width, height):
            widget.size = (width, height)
            if widget.changed:
                widget.changed()


class HeaderOverlay(Gtk.Overlay):
    def __init__(self):
        super().__init__()
        self.changed = None
        self.size = None
        # GTK4 allocates Overlay through its layout manager, not the widget's
        # size_allocate virtual method. Observe the actual child allocation.
        self.set_layout_manager(HeaderLayout())


class WindowHeader:
    def __init__(self, window):
        self.window = window
        self.revision = 0
        self.state = None
        self.regions = []
        self.integrated = False
        self.pending = 0
        self.popover = None
        self.css = Gtk.CssProvider()
        self.style_class = "amplifier-header-" + str(id(self))
        Gtk.StyleContext.add_provider_for_display(window.get_display(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.fallback = Gtk.HeaderBar()
        self.title = Gtk.MenuButton(label=window.connection.name if window.connection else "Amplifier")
        self.fallback.set_title_widget(self.title)
        menu = Gio.Menu()
        for label, action in [("Settings…", "app.settings"), ("Manage Computers", "app.computers"), ("New Window", "app.new-window"),
                              ("Open in Default Browser", "app.browser"), ("Reload", "app.reload")]:
            menu.append(label, action)
        zoom = Gio.Menu()
        for label, action in [("Zoom In", "app.zoom-in"), ("Zoom Out", "app.zoom-out"), ("Actual Size", "app.zoom-reset")]:
            zoom.append(label, action)
        menu.append_section(None, zoom)
        menu.append("Quit Amplifier…", "app.quit")
        self.fallback.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu))
        # Keep a CSD titlebar installed; hide the container as well as its child.
        # GTK otherwise reserves the titlebar's themed minimum height.
        self.titlebar = Gtk.Box()
        self.titlebar.append(self.fallback)
        self.fallback.set_hexpand(True)
        window.set_titlebar(self.titlebar)
        self.controls = []
        for side, align in [(Gtk.PackType.START, Gtk.Align.START), (Gtk.PackType.END, Gtk.Align.END)]:
            control = Gtk.WindowControls(side=side, halign=align, valign=Gtk.Align.START,
                                         margin_start=6, margin_end=6, margin_top=4)
            control.add_css_class(self.style_class)
            window.overlay.add_overlay(control)
            control.set_visible(False)
            self.controls.append(control)
        self.gesture = Gtk.GestureClick(button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        self.gesture.connect("pressed", self.pressed)
        window.overlay.add_controller(self.gesture)
        window.overlay.changed = self.queue_geometry
        window.connect("notify::fullscreened", lambda *_: self.queue_geometry())
        window.connect("notify::maximized", lambda *_: self.queue_geometry())
        self.title.set_create_popup_func(lambda *_: self._make_fallback_popup())

    def _make_fallback_popup(self):
        popup = self.computer_menu()
        self.title.set_popover(popup)

    def computer_menu(self):
        popup = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                      margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        names = [c.name for c in self.window.owner.registry.items.values()]
        for connection in self.window.owner.registry.items.values():
            title = connection.name if names.count(connection.name) == 1 else connection.name + " — " + connection.origin
            button = Gtk.Button(label=("✓ " if self.window.connection and connection.id == self.window.connection.id else "") + title,
                                sensitive=connection.id not in self.window.owner.forgetting)
            def selected(_button, ident=connection.id):
                popup.popdown()
                self.window.open_computer(ident)
            button.connect("clicked", selected)
            box.append(button)
        box.append(Gtk.Separator())
        for label, action in [("Settings…", self.window.open_settings),
                              ("Manage Computers…", lambda: self.window.open_settings("computers")),
                              ("New Window", self.window.owner.new_window),
                              ("Open in Default Browser", self.window.open_in_browser)]:
            button = Gtk.Button(label=label)
            button.connect("clicked", lambda _b, fn=action: (popup.popdown(), fn()))
            box.append(button)
        popup.set_child(box)
        return popup

    def open_computer_menu(self):
        if not self.integrated:
            self.title.popup()
            return
        if self.popover:
            self.popover.popdown()
            self.popover.unparent()
        self.popover = self.computer_menu()
        self.popover.set_parent(self.window.overlay)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = 100, 0, 1, 36
        self.popover.set_pointing_to(rect)
        self.popover.popup()

    def attach(self, page):
        manager = page.view.get_user_content_manager()
        manager.register_script_message_handler("amplifierWindow", wire.WORLD)
        manager.connect("script-message-received::amplifierWindow", lambda _m, result: self.receive(page, result))
        for index, source in enumerate(wire.scripts(self.origin(page))):
            script = (WebKit.UserScript.new(source, WebKit.UserContentInjectedFrames.TOP_FRAME,
                        WebKit.UserScriptInjectionTime.START, None, None) if index == 0 else
                      WebKit.UserScript.new_for_world(source, WebKit.UserContentInjectedFrames.TOP_FRAME,
                        WebKit.UserScriptInjectionTime.START, wire.WORLD, None, None))
            manager.add_script(script)
        manager.add_script(WebKit.UserScript.new(wire.launch_script(self.origin(page)),
            WebKit.UserContentInjectedFrames.TOP_FRAME, WebKit.UserScriptInjectionTime.START, None, None))
        page.view.connect("notify::zoom-level", lambda *_: self.queue_geometry())

    @staticmethod
    def origin(page):
        parts = urlsplit(page.connection.origin)
        return f"{parts.scheme}://{parts.netloc}"

    def navigation(self, page, event):
        if event == WebKit.LoadEvent.STARTED:
            page.header_bound = False
            if page is self.window.active:
                self.reset()
        elif event == WebKit.LoadEvent.COMMITTED:
            page.header_bound = page.connection.owns(page.view.get_uri() or "")
            if page is self.window.active:
                self.queue_geometry()

    def reset(self):
        if self.state and self.window.active:
            self.window.active.view.evaluate_javascript(
                "globalThis.amplifierBindWindow?.(null);", -1, wire.WORLD, None, None, None)
        self.revision += 1
        self.state = None
        self.regions = []
        self.window.mounted_settings = None
        self.window.show_mounted_settings()
        self.set_integrated(False)
        if self.popover:
            self.popover.popdown()
            self.popover.unparent()
            self.popover = None

    def set_integrated(self, active):
        # Settings spans the web document and native panel. Keep window controls
        # at the whole window's edge using the existing native titlebar.
        active = active and not self.window.settings_panel.get_visible()
        self.integrated = active
        self.fallback.set_visible(not active)
        self.titlebar.set_visible(not active)
        for c in self.controls:
            c.set_visible(active and not self.window.is_fullscreen())

    def queue_geometry(self):
        if not self.pending:
            self.pending = GLib.idle_add(self.geometry)

    def geometry(self):
        self.pending = 0
        page = self.window.active
        self.title.set_label(page.connection.name if page else "Amplifier")
        if (page is None or self.window.offline_settings or not page.header_bound
                or not page.connection.owns(page.view.get_uri() or "")):
            return GLib.SOURCE_REMOVE
        scale = page.view.get_zoom_level()
        width, height = page.view.get_width() / scale, page.view.get_height() / scale
        if min(width, height) <= 0:
            return GLib.SOURCE_REMOVE
        sizes = []
        for control in self.controls:
            visible = control.get_visible()
            control.set_visible(True)
            sizes.append((control.measure(Gtk.Orientation.HORIZONTAL, -1).natural,
                          control.measure(Gtk.Orientation.VERTICAL, -1).natural))
            control.set_visible(visible)
        left, right = sizes[0][0], sizes[1][0]
        title_height = max(36, sizes[0][1], sizes[1][1])
        visible = (not self.window.settings_panel.get_visible()
                   and not self.window.is_fullscreen() and width * scale > left + right + 32)
        rect = {"x": left / scale, "y": 0, "width": width - (left + right) / scale,
                "height": min(title_height / scale, height)} if visible else None
        value = {"version": 3, "origin": self.origin(page), "visible": visible, "rect": rect,
                 "scale": scale, "computerName": page.connection.name[:160],
                 "localMaintenance": self.window.owner.local_maintenance(page.connection)}
        if self.state and all(self.state.get(k) == v for k, v in value.items()):
            return GLib.SOURCE_REMOVE
        self.revision += 1
        value["revision"] = self.revision
        self.state = value
        self.regions = []
        source = "globalThis.amplifierBindWindow?.(" + json.dumps(value) + ");"
        page.view.evaluate_javascript(source, -1, wire.WORLD, None, None, None)
        return GLib.SOURCE_REMOVE

    def receive(self, page, result):
        if (page is not self.window.active or self.window.offline_settings or not page.header_bound
                or not page.connection.owns(page.view.get_uri() or "")):
            return
        try:
            raw = result.to_string()
            if len(raw) > wire.MAX_MESSAGE:
                raise ValueError()
            envelope = json.loads(raw)
            if (not isinstance(envelope, dict) or set(envelope) != {"origin", "revision", "message"}
                    or envelope.get("origin") != self.origin(page)):
                raise ValueError()
            if not self.state or envelope.get("revision") != self.state["revision"]:
                return  # Retired geometry/document cannot change the current window.
            message = envelope.get("message")
            scale = page.view.get_zoom_level()
            # A remapped WebView can send its preceding allocation once before
            # the resize event. Keep the current binding for that event's layout;
            # stale geometry grants neither dragging nor another native action.
            size = wire.viewport(message.get("viewport")) if isinstance(message, dict) and message.get("type") == "layout" else None
            if (size and any(abs(actual - expected) > 2 for actual, expected in
                             zip(size, (page.view.get_width()/scale, page.view.get_height()/scale)))
                    and wire.validate(message, self.state, *size)):
                self.regions = []
                return
            if not wire.validate(message, self.state, page.view.get_width()/scale, page.view.get_height()/scale):
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            self.reset()
            return
        if message["type"] == "computers":
            if not self.window.is_active():
                return
            if self.popover:
                self.popover.popdown()
                self.popover.unparent()
            self.popover = self.computer_menu()
            self.popover.set_parent(page.view)
            r = message["anchor"]
            rect = Gdk.Rectangle()
            rect.x, rect.y = round(r["x"]*scale), round(r["y"]*scale)
            rect.width, rect.height = round(r["width"]*scale), round(r["height"]*scale)
            self.popover.set_pointing_to(rect)
            self.popover.popup()
            return
        self.regions = message["dragRegions"]
        self.window.present_settings(message["settings"])
        color = message["background"]
        if color:
            rgb = tuple(int(color[i:i+2], 16) for i in (1, 3, 5))
            foreground = "#FFFFFF" if sum(n*w for n,w in zip(rgb, (.2126,.7152,.0722))) < 140 else "#111111"
            # GTK themes give title buttons their own foreground. Keep their
            # symbolic icons readable when the web header uses another scheme.
            self.css.load_from_data((f".{self.style_class} {{ background: {color}; color: {foreground}; }}"
                                     f".{self.style_class} button {{ color: inherit; }}").encode())
        else:
            self.css.load_from_data(b"")
        self.set_integrated(True)

    def pressed(self, gesture, count, x, y):
        if not self.integrated or not self.state or not self.state["visible"]:
            return
        scale = self.window.view.get_zoom_level()
        # In integrated mode the page's WebView starts at the overlay origin.
        # Notices move it down; never turn those native recovery controls into drag space.
        page = self.window.active
        if page.notice.get_visible() or page.certificate_button.get_visible() or page.retry_button.get_visible():
            return
        if not any(r["x"] <= x/scale < r["x"]+r["width"] and r["y"] <= y/scale < r["y"]+r["height"] for r in self.regions):
            return
        surface = self.window.get_surface()
        event = gesture.get_current_event()
        if gesture.get_current_button() == 3:
            surface.show_window_menu(event)
        elif gesture.get_current_button() == 1:
            if count == 2:
                self.window.unmaximize() if self.window.is_maximized() else self.window.maximize()
            else:
                _, sx, sy = event.get_position()
                surface.begin_move(gesture.get_current_event_device(), 1, sx, sy, gesture.get_current_event_time())
        else:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def close(self):
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = 0
        if self.popover:
            self.popover.unparent()
            self.popover = None
        Gtk.StyleContext.remove_provider_for_display(self.window.get_display(), self.css)
