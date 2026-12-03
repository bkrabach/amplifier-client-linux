"""Pair the actual web WorkHeader fixture with the actual GTK/WebKit adapter.

Start the canonical web fixture with ``node tests/native-window-browser.mjs
--serve``. Supply AMPLIFIER_NATIVE_HEADER_URL and AMPLIFIER_WEB_SOURCE_RECORD
explicitly; no copied web source or synthetic native receiver is used here.
Run in the same isolated Xvfb/D-Bus session as native_workspace.py, separately.
AMPLIFIER_TEST_ARTIFACTS optionally retains finite geometry and screenshots;
screenshots use an already installed Pillow, never a new test dependency.
"""
import json
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import Mock
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from native_workspace import spin, js
from amplifier_desktop.connections import Connection
from amplifier_desktop.ui import Amplifier, Workspace, Gio, GLib
from amplifier_desktop.window_presentation import validate


def overlaps(a, b):
    return (min(a["x"] + a["width"], b["x"] + b["width"]) > max(a["x"], b["x"])
            and min(a["y"] + a["height"], b["y"] + b["height"]) > max(a["y"], b["y"]))


class NativeWebHeaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ["AMPLIFIER_NATIVE_HEADER_URL"]
        parts = urlsplit(cls.url)
        if (parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port
                or parts.username or parts.password or parts.path != "/native-window"
                or parts.query or parts.fragment):
            raise ValueError("Use the explicit loopback canonical header fixture URL")
        cls.address = f"http://127.0.0.1:{parts.port}"
        cls.source = json.loads(Path(os.environ["AMPLIFIER_WEB_SOURCE_RECORD"]).read_text())
        with build_opener(ProxyHandler({})).open(cls.address + "/native-window-source.json", timeout=10) as response:
            cls.binding = json.load(response)
        if cls.binding["source"] != cls.source or cls.binding["nativeReceiver"] != "actual":
            raise ValueError("Fixture must bind the explicitly selected actual production source")
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.external = []
        cls.local = Mock()
        cls.local.available.return_value = False
        cls.app = Amplifier(config_root=cls.root / "settings", data_root=cls.root / "data",
                            local=cls.local, external=cls.external.append)
        cls.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE | Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        cls.app.register(None)
        cls.app.local_managed = cls.app.local_ready = True  # Owned loopback fixture only.
        cls.report = {"scope": "Production WorkHeader paired with actual GTK4/WebKit6 presentation", "status": "failed",
                      "binding": cls.binding, "cases": [], "geometry": {},
                      "fixtureRenderer": os.environ.get("GSK_RENDERER", "default"),
                      "limits": ["Synthetic web host; no installed service, TLS, model or account actions",
                                 "Xvfb native window; not a kept physical desktop or packaged release"]}
        native_root = Path(__file__).resolve().parents[1]
        cls.report["nativeInputs"] = {
            name: hashlib.sha256((native_root / name).read_bytes()).hexdigest()
            for name in ["amplifier_desktop/ui.py", "amplifier_desktop/window_header.py",
                         "amplifier_desktop/window_presentation.py", "amplifier_desktop/connections.py",
                         "tests/native_web_header.py"]}

    @classmethod
    def tearDownClass(cls):
        for window in list(cls.app.get_windows()):
            window.destroy()
        cls.app.quit()
        cls.app.tray.close()
        GLib.source_remove(cls.app.status_timer)
        cls.app.status_timer = 0
        cls.temp.cleanup()
        if os.environ.get("AMPLIFIER_TEST_ARTIFACTS"):
            out = Path(os.environ["AMPLIFIER_TEST_ARTIFACTS"])
            out.mkdir(parents=True, exist_ok=True)
            (out / "paired-result.json").write_text(json.dumps(cls.report, indent=2) + "\n")

    def geometry(self, window):
        frames = []
        window.add_tick_callback(lambda *_: (frames.append(True), len(frames) < 3)[1])
        spin(lambda: len(frames) == 3)
        value = js(window.view, """(() => {
          const rect=n=>{const {x,y,width,height}=n.getBoundingClientRect();return {x,y,width,height}};
          const header=document.querySelector('.a-work-header');
          return {state:amplifierWindow.getState(), header:rect(header),
            controls:[...header.querySelectorAll('button,a,input,[tabindex="0"]')]
              .filter(n=>n.getClientRects().length && getComputedStyle(n).visibility!=='hidden').map(rect),
            viewport:innerWidth,pageWidth:document.documentElement.scrollWidth,
            stacked:document.querySelector('#amp-one').getAttribute('data-window-controls-overlay-stacked')};
        })()""")
        self.assertLessEqual(value["pageWidth"], value["viewport"])
        self.assertTrue(window.header.integrated)
        self.assertFalse(window.header.fallback.get_visible())
        self.assertLessEqual(len(window.header.regions), 64)
        for region in window.header.regions:
            for control in value["controls"]:
                self.assertFalse(overlaps(region, control), "Native drag region overlaps a web control")
        scale = window.view.get_zoom_level()
        value["nativeControls"] = []
        for control in window.header.controls:
            if not control.get_visible() or control.get_empty():
                continue
            valid, bounds = control.compute_bounds(window.view)
            self.assertTrue(valid)
            rect = {"x": bounds.get_x() / scale, "y": bounds.get_y() / scale,
                    "width": bounds.get_width() / scale, "height": bounds.get_height() / scale}
            value["nativeControls"].append(rect)
            for web_control in value["controls"]:
                self.assertFalse(overlaps(rect, web_control), "Actual GTK control overlaps a web control")
        self.assertTrue(value["nativeControls"])
        valid, bounds = window.view.compute_bounds(window)
        self.assertTrue(valid)
        value["nativePageY"] = bounds.get_y()
        value["nativeTitlebarHeight"] = window.header.titlebar.get_height()
        value["nativeAllocation"] = {}
        for name, widget in [("titlebar", window.header.titlebar), ("fallback", window.header.fallback),
                             ("overlay", window.overlay), ("view", window.view)]:
            valid, bounds = widget.compute_bounds(window)
            value["nativeAllocation"][name] = {"visible": widget.get_visible(), "valid": valid,
                "x": bounds.get_x(), "y": bounds.get_y(), "width": bounds.get_width(), "height": bounds.get_height()}
        return value

    def screenshot(self, window, name):
        if not os.environ.get("AMPLIFIER_TEST_ARTIFACTS"):
            return
        from PIL import ImageGrab
        ready = []
        GLib.timeout_add(300, lambda: (ready.append(True), GLib.SOURCE_REMOVE)[1])
        spin(lambda: ready)
        out = Path(os.environ["AMPLIFIER_TEST_ARTIFACTS"])
        out.mkdir(parents=True, exist_ok=True)
        ident = self.window_id(window)
        geometry = subprocess.check_output(["xdotool", "getwindowgeometry", "--shell", ident], text=True)
        values = dict(line.split("=", 1) for line in geometry.splitlines() if "=" in line)
        x, y, width, height = (int(values[k]) for k in ("X", "Y", "WIDTH", "HEIGHT"))
        ImageGrab.grab(bbox=(x, y, x + width, y + height), xdisplay=os.environ["DISPLAY"]).save(out / name)

    def control_contrast(self, window, background):
        def luminance(channels):
            linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in channels]
            return sum(c * weight for c, weight in zip(linear, (.2126, .7152, .0722)))
        surface = luminance([int(background[i:i+2], 16) / 255 for i in (1, 3, 5)])
        colors = []
        for control in window.header.controls:
            button = control.get_first_child()
            while button:
                image = button.get_child()
                for widget in (button, image):
                    rgba = widget.get_color()
                    ink = luminance((rgba.red, rgba.green, rgba.blue))
                    contrast = (max(ink, surface) + .05) / (min(ink, surface) + .05)
                    colors.append({"widget": widget.get_css_name(), "foreground": rgba.to_string(),
                                   "contrast": contrast})
                    self.assertGreaterEqual(contrast, 4.5, "Native title button disappears into the web header")
                button = button.get_next_sibling()
        self.assertTrue(colors)
        return colors

    @staticmethod
    def window_id(window):
        return subprocess.check_output(["xdotool", "search", "--name", "^" + re.escape(window.get_title()) + "$"],
                                       text=True).splitlines()[-1]

    def terminal_snapshot(self, window):
        self.report["terminal"] = {"integrated": window.header.integrated,
            "state": window.header.state, "regions": window.header.regions,
            "titlebarVisible": window.header.titlebar.get_visible(),
            "controls": [{"visible": c.get_visible(), "mapped": c.get_mapped(),
                          "opacity": c.get_opacity(), "empty": c.get_empty()} for c in window.header.controls],
            "pages": [{"selected": page is window.active, "bound": page.header_bound,
                       "uri": page.view.get_uri(), "zoom": page.view.get_zoom_level()}
                      for page in window.pages.values()]}
        try:
            self.report["terminal"]["document"] = js(window.view, """({
                state:window.amplifierWindow?.getState(), visibility:document.visibilityState,
                viewport:{width:innerWidth,height:innerHeight},
                overlay:document.querySelector('#amp-one')?.getAttribute('data-window-controls-overlay'),
                header:!!document.querySelector('.a-work-header')})""")
        except Exception as error:
            self.report["terminal"]["documentError"] = type(error).__name__
        if self.report["status"] != "passed":
            self.screenshot(window, "gtk-terminal-failure.png")

    def test_production_header_zoom_native_menu_and_retained_pages(self):
        first = Connection.create("This Ubuntu computer", self.address, local=True, retained_local_http=True)
        other = Connection.create("Other computer", self.address, local=True, retained_local_http=True)
        self.app.registry.items.update({first.id: first, other.id: other})
        window = Workspace(self.app, first)
        self.addCleanup(self.terminal_snapshot, window)
        receive = window.header.receive
        messages = self.report["messages"] = []
        def observed_receive(page, result):
            envelope = json.loads(result.to_string())
            scale = page.view.get_zoom_level()
            width, height = page.view.get_width()/scale, page.view.get_height()/scale
            messages.append({"currentPage": page is window.active, "state": window.header.state,
                             "viewport": {"width": width, "height": height}, "envelope": envelope,
                             "valid": validate(envelope.get("message"), window.header.state, width, height)})
            del messages[:-40]
            receive(page, result)
        window.header.receive = observed_receive
        self.app.workspaces.append(window)
        window.present()
        window.load(self.url)
        spin(lambda: not window.view.is_loading() and window.header.integrated, seconds=30)
        spin(lambda: js(window.view, "!!document.querySelector('.a-native-computer')"))
        self.assertEqual(js(window.view, "typeof installNative"), "undefined")
        self.assertEqual(js(window.view, "typeof window.webkit?.messageHandlers?.amplifierWindow"), "undefined")
        self.report["geometry"]["normal"] = self.geometry(window)
        self.assertEqual(self.report["geometry"]["normal"]["header"]["y"], 0)
        self.screenshot(window, "gtk-production-header.png")
        self.assertLessEqual(self.report["geometry"]["normal"]["nativePageY"], 6,
                             "Integrated header must not leave a blank native titlebar row")
        self.report["cases"].append("Real production layout handshake removes the fallback title row; controls and drag zones do not overlap")

        for scheme, background in [("light", "#FFFFF7"), ("dark", "#202629")]:
            js(window.view, f"document.querySelector('#amp-one').dataset.themeScheme={json.dumps(scheme)};"
               f"document.querySelector('.a-work-header').style.backgroundColor={json.dumps(background)};true")
            spin(lambda: any(m["envelope"].get("message", {}).get("background") == background for m in messages))
            self.report["geometry"][scheme] = self.geometry(window)
            self.report.setdefault("nativeColors", {})[scheme] = self.control_contrast(window, background)
            self.screenshot(window, "gtk-production-header-" + scheme + ".png")
        js(window.view, "delete document.querySelector('#amp-one').dataset.themeScheme;"
           "document.querySelector('.a-work-header').style.backgroundColor='';true")
        self.report["cases"].append("Native buttons and symbolic icons contrast with both light and dark web headers, independently of the desktop theme")

        window.view.set_zoom_level(2)
        spin(lambda: js(window.view, "amplifierWindow.getState()?.scale") == 2)
        spin(lambda: js(window.view, "document.querySelector('.a-work-header').getBoundingClientRect().y") == 18)
        self.report["geometry"]["zoom200"] = self.geometry(window)
        self.assertEqual(self.report["geometry"]["zoom200"]["state"]["rect"]["height"], 18)
        self.assertEqual(self.report["geometry"]["zoom200"]["stacked"], "true")
        self.report["cases"].append("Actual WebKit 200% zoom reserves exactly 18 CSS pixels for 36 native points")
        self.screenshot(window, "gtk-production-header-200.png")
        window.view.set_zoom_level(1)
        spin(lambda: js(window.view, "document.querySelector('.a-work-header').getBoundingClientRect().y") == 0)

        ident = self.window_id(window)
        subprocess.run(["xdotool", "windowfocus", ident], check=True)
        spin(lambda: window.is_active() and js(window.view, "document.hasFocus()"))
        window.view.grab_focus()
        js(window.view, "document.querySelector('.a-native-computer').focus(); true")
        subprocess.run(["xdotool", "key", "Return"], check=True)
        spin(lambda: window.header.popover is not None and window.header.popover.get_visible())
        self.report["cases"].append("Real keyboard Enter on the production computer button opens the native GTK menu")
        window.header.popover.popdown()

        js(window.view, "draft.value='Keep first draft';document.cookie='first=only; path=/';true")
        original_view = window.view
        preferred = self.app.registry.preferred
        window.select_connection(other.id)
        window.load(self.url)
        spin(lambda: not window.view.is_loading() and window.header.integrated)
        self.assertNotIn("first=only", js(window.view, "document.cookie"))
        self.assertEqual(js(window.view, "draft.value"), "Keep this unfinished draft")
        js(window.view, "draft.value='Keep other draft';document.cookie='second=only; path=/';true")
        window.select_connection(first.id)
        spin(lambda: window.header.integrated)
        self.assertIs(window.view, original_view)
        self.assertEqual(js(window.view, "draft.value"), "Keep first draft")
        self.assertNotIn("second=only", js(window.view, "document.cookie"))
        self.assertEqual(self.app.registry.preferred, preferred)
        self.report["cases"].append("Switching computers retains actual native WebViews, drafts and separate cookie stores without changing the default")

        window.load(self.address + "/native-window-legacy")
        spin(lambda: not window.view.is_loading() and window.view.get_title() == "Older host fixture")
        self.assertFalse(window.header.integrated)
        self.assertTrue(window.header.fallback.get_visible())
        self.assertTrue(window.header.titlebar.get_visible())
        self.assertFalse(window.header.regions)
        self.assertEqual(self.external, [])
        self.local.start.assert_not_called()
        self.local.stop.assert_not_called()
        self.local.restart.assert_not_called()
        self.report["cases"].append("Unsupported older page restores normal GTK chrome without service effects")
        self.report["status"] = "passed"
