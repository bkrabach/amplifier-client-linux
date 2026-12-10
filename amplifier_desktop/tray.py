"""StatusNotifierItem presentation through Gio; no second GTK or service manager."""
from __future__ import annotations

import os

from gi.repository import Gio, GLib

ITEM = "org.kde.StatusNotifierItem"
MENU = "com.canonical.dbusmenu"
WATCHER = "org.kde.StatusNotifierWatcher"
XML = """<node>
<interface name="org.kde.StatusNotifierItem">
  <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
  <property name="Category" type="s" access="read"/>
  <property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/>
  <property name="Menu" type="o" access="read"/>
  <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
  <signal name="NewToolTip"/>
</interface>
<interface name="com.canonical.dbusmenu">
  <method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/><arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
  <method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/><arg type="a(ia{sv})" direction="out"/></method>
  <method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/><arg type="u" direction="in"/></method>
  <method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
  <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
  <method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/></method>
  <property name="Version" type="u" access="read"/>
  <property name="TextDirection" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconThemePath" type="as" access="read"/>
  <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
</interface></node>"""


class Tray:
    def __init__(self, activate, settings, invoke):
        self.activate, self.settings, self.invoke = activate, settings, invoke
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self.connection = None
        self.objects = []
        self.watch = 0
        self.owner = 0
        self.revision = 1
        self.status = "Amplifier"
        self.rows = {}
        self.update("Amplifier", managed=False, busy=False)
        self.owner = Gio.bus_own_name(Gio.BusType.SESSION, self.name, Gio.BusNameOwnerFlags.NONE,
                                     self._connected, None, None)

    def _connected(self, connection, _name):
        self.connection = connection
        info = Gio.DBusNodeInfo.new_for_xml(XML)
        for interface, path in [(ITEM, "/StatusNotifierItem"), (MENU, "/Menu")]:
            self.objects.append(connection.register_object(path, info.lookup_interface(interface),
                                                          self._method, self._property, None))
        self.watch = Gio.bus_watch_name_on_connection(connection, WATCHER, Gio.BusNameWatcherFlags.NONE,
                                                      self._watcher, None)

    def _watcher(self, connection, _name, _owner):
        def finished(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error:
                pass  # App menus remain usable when the desktop has no tray.
        connection.call(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
                        GLib.Variant("(s)", (self.name,)), None, Gio.DBusCallFlags.NONE, 5000, None,
                        finished)

    def update(self, status, *, managed, busy, state="unknown"):
        self.status = status
        self.rows = {
            1: (status, False, None),
            2: ("Open Amplifier", True, "open"),
            3: ("Settings…", True, "settings"),
            4: ("Start Amplifier", managed and not busy and state == "stopped", "start-local"),
            5: ("Stop Amplifier…", managed and not busy and state == "running", "stop-local"),
            6: ("Restart Amplifier…", managed and not busy and state == "running", "restart-local"),
            7: ("Quit Amplifier…", not busy, "quit"),
        }
        self.revision += 1
        if self.connection:
            self.connection.emit_signal(None, "/Menu", MENU, "LayoutUpdated",
                                        GLib.Variant("(ui)", (self.revision, 0)))
            self.connection.emit_signal(None, "/StatusNotifierItem", ITEM, "NewToolTip", None)

    def _property(self, _connection, _sender, _path, interface, name):
        if interface == ITEM:
            values = {"Category": ("s", "ApplicationStatus"), "Id": ("s", "amplifier"),
                      "Title": ("s", "Amplifier"), "Status": ("s", "Active"),
                      "IconName": ("s", "io.github.bkrabach.Amplifier"), "ItemIsMenu": ("b", False),
                      "Menu": ("o", "/Menu"), "ToolTip": ("(sa(iiay)ss)", ("", [], "Amplifier", self.status))}
        else:
            values = {"Version": ("u", 3), "TextDirection": ("s", "ltr"),
                      "Status": ("s", "normal"), "IconThemePath": ("as", [])}
        return GLib.Variant(*values[name]) if name in values else None

    def _properties(self, ident):
        if ident == 0:
            return {"children-display": GLib.Variant("s", "submenu")}
        label, enabled, _action = self.rows[ident]
        return {"label": GLib.Variant("s", label), "enabled": GLib.Variant("b", enabled),
                "visible": GLib.Variant("b", True)}

    def _event(self, ident, event):
        row = self.rows.get(ident)
        if row and row[1] and event == "clicked":
            def dispatch():
                if row[2] == "open": self.activate()
                elif row[2] == "settings": self.settings()
                else: self.invoke(row[2])
                return GLib.SOURCE_REMOVE
            GLib.idle_add(dispatch)

    def _method(self, _connection, _sender, _path, interface, method, parameters, invocation):
        args = parameters.unpack()
        if interface == ITEM:
            if method == "Activate": self.activate()
            elif method == "SecondaryActivate": self.settings()
            invocation.return_value(None)
            return
        if method == "GetLayout":
            ident, depth, _names = args
            if ident != 0 and ident not in self.rows:
                invocation.return_dbus_error("com.canonical.dbusmenu.Error", "Unknown menu item")
                return
            children = ([GLib.Variant("(ia{sv}av)", (i, self._properties(i), [])) for i in self.rows]
                        if ident == 0 and depth != 0 else [])
            invocation.return_value(GLib.Variant("(u(ia{sv}av))",
                                    (self.revision, (ident, self._properties(ident), children))))
        elif method == "GetGroupProperties":
            ids = args[0] or list(self.rows)
            invocation.return_value(GLib.Variant("(a(ia{sv}))",
                                    ([(i, self._properties(i)) for i in ids if i in self.rows or i == 0],)))
        elif method in {"Event", "EventGroup"}:
            for ident, event, _data, _time in ([args] if method == "Event" else args[0]):
                self._event(ident, event)
            invocation.return_value(None if method == "Event" else GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            invocation.return_dbus_error("com.canonical.dbusmenu.Error", "Unknown method")

    def close(self):
        if self.watch: Gio.bus_unwatch_name(self.watch)
        if self.connection:
            for ident in self.objects: self.connection.unregister_object(ident)
        if self.owner: Gio.bus_unown_name(self.owner)
        self.watch = self.owner = 0
        self.objects = []
        self.connection = None
