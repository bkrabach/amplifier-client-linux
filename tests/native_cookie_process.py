"""Two-process WebKit cookie storage probe; called only by the native fixture."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from amplifier_desktop.connections import Connection
from amplifier_desktop.ui import Amplifier, Gio, Workspace
from native_workspace import js, spin

folder, address, mode = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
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
