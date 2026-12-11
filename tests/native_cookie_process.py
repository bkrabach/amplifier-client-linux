"""Two-process WebKit probes; called only by the existing native fixture."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

restart = sys.argv[3] in {"restart-seed", "restart-restore"}
inputs = json.loads(sys.argv[4]) if restart else None
sys.path.insert(0, inputs["root"] if restart else str(Path(__file__).resolve().parents[1]))
from amplifier_desktop.connections import Connection
from amplifier_desktop.ui import Amplifier, Gio, GLib, Workspace
from native_workspace import js, spin


def restart_process(folder, address, mode):
    from amplifier_desktop import connections, local_service, maintenance, ui
    from gi.repository import GdkX11

    # The parent binds the actual imported product. For an installed check it
    # supplies /usr/lib/amplifier-desktop, never a staged source sibling.
    for module in (connections, local_service, maintenance, ui):
        path = Path(module.__file__).resolve()
        expected = inputs["files"][module.__name__]
        assert str(path) == expected["path"], (str(path), expected["path"])
        assert hashlib.sha256(path.read_bytes()).hexdigest() == expected["sha256"]

    local = Mock()
    local.available.return_value = False
    local.issue = None
    startup = Mock()
    startup.enabled.return_value = False
    app = Amplifier(config_root=folder / "config", data_root=folder / "data",
                    local=local, startup=startup)
    app.set_flags(Gio.ApplicationFlags.NON_UNIQUE | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    request = maintenance.Request("a" * 32, "b" * 64)
    finish = Mock()
    local.finish_update.return_value = finish
    result = {"pid": os.getpid(), "product": inputs}
    errors = []

    def loaded():
        return all(not page.view.is_loading() and page.view.get_title() == "Workspace fixture"
                   and js(page.view, "window.amplifierView?.id") == page.view_id
                   for window in app.workspaces for page in window.pages.values())

    def inspect_windows():
        return [{"pages": [{"registration": p.connection.id, "viewId": p.view_id,
                            "binding": maintenance.binding(p.connection),
                            "cookie": js(p.view, "document.cookie")}
                           for p in w.pages.values()],
                 "active": w.active.connection.id,
                 "width": w.get_default_size().width, "height": w.get_default_size().height,
                 "maximized": w.is_maximized(), "fullscreen": w.is_fullscreen(),
                 "settings": w.settings_group if w.offline_settings else None}
                for w in app.workspaces]

    def committed():
        result["checkpoint"] = json.loads(app.registry.path.read_text())["reopen"]
        result["prepared"] = [js(p.view, "preparedRequests") for w in app.workspaces for p in w.pages.values()]

    finish.commit.side_effect = committed

    def exercise():
        try:
            if mode == "restart-seed":
                connection = Connection.create("Restart fixture", address, local=True,
                                               retained_local_http=True)
                app.registry.add(connection)
                app.local_ready = True  # Synthetic loopback page; no installed service.
                first = app.open_connection(connection.id, new=True)
                second = app.open_connection(connection.id, new=True)
                first.set_default_size(1040, 740)
                second.set_default_size(920, 660)
                spin(lambda: len(app.workspaces) == 2 and loaded()
                     and all(w.get_width() > 0 and w.get_height() > 0 for w in app.workspaces))
                js(first.view, "window.beforeFormSubmit=true;document.querySelector('form').submit();true")
                spin(lambda: loaded() and js(first.view, "window.beforeFormSubmit===undefined")
                     and all(js(w.view, "document.cookie.includes('session=owned-fixture')")
                                             for w in app.workspaces))
                # Resize the exact owned X11 surface, not a title search that
                # can run before the window manager has received a new name.
                ident = str(GdkX11.X11Surface.get_xid(first.get_surface()))
                subprocess.run(["xdotool", "windowsize", ident, "1100", "780"], check=True, timeout=5)
                spin(lambda: tuple(first.get_default_size()) == (1100, 780))
                second.show_offline_settings("appearance")
                for window in app.workspaces:
                    js(window.view, "window.preparedRequests=[];window.amplifierViewLifecycle={version:1,"
                       "prepareRestart:async requestId=>{preparedRequests.push(requestId);return "
                       "{version:1,viewId:amplifierView.id,requestId,ready:true}},cancelRestart:()=>{}};true")
                result["before"] = inspect_windows()
                result["geometry"] = [{"default": list(w.get_default_size()),
                    "content": [w.get_width(), w.get_height()],
                    "surface": [w.get_surface().get_width(), w.get_surface().get_height()]}
                    for w in app.workspaces]
                app.native_request = request
                app.reopen_native_update()  # Production saves checkpoint, commits and quits.
                spin(lambda: finish.commit.called or app.restart_attempt is None)
                assert finish.commit.called, app.maintenance_message
            else:
                # app.run without an option invokes production do_activate and
                # restore_update_windows before this idle observation.
                spin(lambda: len(app.workspaces) == 2 and loaded()
                     and all(w.get_width() > 0 and w.get_height() > 0 for w in app.workspaces))
                result["restored"] = inspect_windows()
                result["geometry"] = [{"default": list(w.get_default_size()),
                    "content": [w.get_width(), w.get_height()],
                    "surface": [w.get_surface().get_width(), w.get_surface().get_height()]}
                    for w in app.workspaces]
                assert app.registry.reopen is None
                assert "reopen" not in json.loads(app.registry.path.read_text())
                result["checkpointConsumed"] = True
                app.quit()
        except Exception as error:
            errors.append(error)
            app.quit()
        return GLib.SOURCE_REMOVE

    def timed_out():
        errors.append(AssertionError(f"{mode}: two-process restoration did not finish; "
                                     f"{app.maintenance_message}"))
        app.quit()
        return GLib.SOURCE_REMOVE

    GLib.idle_add(exercise)
    deadline = GLib.timeout_add_seconds(25, timed_out)
    status = app.run(["native-cookie-process", "--background"] if mode == "restart-seed"
                     else ["native-cookie-process"])
    if GLib.MainContext.default().find_source_by_id(deadline):
        GLib.source_remove(deadline)
    if errors:
        raise errors[0]
    assert status == 0, status
    for name in ("start", "stop", "restart", "maintenance"):
        getattr(local, name).assert_not_called()
    if mode == "restart-seed":
        local.finish_update.assert_called_once_with(request)
        finish.commit.assert_called_once_with()
        finish.cancel.assert_not_called()
        assert result["checkpoint"] == json.loads(app.registry.path.read_text())["reopen"]
    else:
        local.finish_update.assert_not_called()
    result["serviceEffects"] = []
    print(json.dumps(result), flush=True)


folder, address, mode = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
if restart:
    restart_process(folder, address, mode)
    raise SystemExit(0)

app = Amplifier(config_root=folder / "config", data_root=folder / "data")
app.set_flags(Gio.ApplicationFlags.NON_UNIQUE | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
app.register(None)
connection = Connection("a" * 32, "Cookie fixture", address, True)
window = Workspace(app, connection)
window.present()
window.load()
spin(lambda: not window.view.is_loading() and window.view.get_title() == "Workspace fixture")
if mode == "write":
    js(window.view, "document.cookie='persistent=owned-fixture; Path=/; Max-Age=3600'; true")
value = js(window.view, "document.cookie")
assert value == "persistent=owned-fixture", value
print(json.dumps({"cookie": value}))
window.close()
app.quit()
