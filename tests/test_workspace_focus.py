from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from amplifier_desktop import window_presentation as wire

try:
    from amplifier_desktop.ui import Gtk, Workspace
except (ImportError, ValueError):  # No PyGObject, GTK4 or WebKit6 on this system.
    Workspace = None


@unittest.skipUnless(Workspace, "PyGObject with GTK4 and WebKit6 is needed")
class WorkspaceFocusTest(unittest.TestCase):
    """Direction and ownership guards; the actual Tab path is a native check."""

    def view(self, **state):
        view = Mock()
        for name in ("is_visible", "is_sensitive", "get_realized"):
            getattr(view, name).return_value = state.get(name, True)
        view.is_loading.return_value = state.get("is_loading", False)
        return view

    def window(self, view, *, focus=None, offline=None):
        focused = view if focus is None else focus
        return SimpleNamespace(view=view, offline=offline and SimpleNamespace(view=offline),
                               offline_settings=offline is not None, get_focus=lambda: focused)

    def focus(self, window, direction):
        with patch.object(Gtk.ApplicationWindow, "do_focus", return_value=True) as native:
            self.assertTrue(Workspace.do_focus(window, direction))
        native.assert_called_once_with(window, direction)  # GTK moves focus first.

    def assert_entered(self, view, backward):
        view.evaluate_javascript.assert_called_once_with(
            wire.focus_wrap_script(backward), -1, wire.WORLD, None, None, None)

    def test_tab_direction_selects_the_page_edge_in_the_isolated_world(self):
        for direction, backward in [(Gtk.DirectionType.TAB_FORWARD, False),
                                    (Gtk.DirectionType.TAB_BACKWARD, True)]:
            with self.subTest(direction=direction):
                view = self.view()
                self.focus(self.window(view), direction)
                self.assert_entered(view, backward)

    def test_arrow_movement_never_enters_the_page(self):
        for direction in (Gtk.DirectionType.UP, Gtk.DirectionType.DOWN,
                          Gtk.DirectionType.LEFT, Gtk.DirectionType.RIGHT):
            with self.subTest(direction=direction):
                view = self.view()
                self.focus(self.window(view), direction)
                view.evaluate_javascript.assert_not_called()

    def test_native_focus_and_unavailable_views_are_left_alone(self):
        view = self.view()
        self.focus(self.window(view, focus=Mock()), Gtk.DirectionType.TAB_FORWARD)
        view.evaluate_javascript.assert_not_called()
        for state in ("is_visible", "is_sensitive", "get_realized"):
            with self.subTest(state=state):
                view = self.view(**{state: False})
                self.focus(self.window(view), Gtk.DirectionType.TAB_FORWARD)
                view.evaluate_javascript.assert_not_called()
        view = self.view(is_loading=True)
        self.focus(self.window(view), Gtk.DirectionType.TAB_FORWARD)
        view.evaluate_javascript.assert_not_called()
        self.focus(self.window(None), Gtk.DirectionType.TAB_FORWARD)

    def test_offline_settings_enters_only_its_own_shown_view(self):
        retained, offline = self.view(), self.view()
        self.focus(self.window(retained, focus=offline, offline=offline), Gtk.DirectionType.TAB_BACKWARD)
        self.assert_entered(offline, True)
        retained.evaluate_javascript.assert_not_called()


if __name__ == "__main__":
    unittest.main()
