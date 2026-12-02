import copy
import unittest
from amplifier_desktop.window_presentation import validate


class WindowPresentationTest(unittest.TestCase):
    def setUp(self):
        self.state = {"revision": 7, "rect": {"x": 80, "y": 0, "width": 820, "height": 48}}
        self.layout = {"version": 1, "type": "layout", "revision": 7,
                       "viewport": {"width": 1000, "height": 700},
                       "dragRegions": [{"x": 200, "y": 0, "width": 600, "height": 48}],
                       "background": "#142536"}

    def test_only_bounded_current_presentation(self):
        self.assertTrue(validate(self.layout, self.state, 1000, 700))
        for field, value in [("revision", 6), ("revision", True), ("version", True),
                             ("type", "execute"), ("background", "url(file:///private)"),
                             ("dragRegions", self.layout["dragRegions"] * 65)]:
            with self.subTest(field=field, value=value):
                altered = self.layout | {field: value}
                self.assertFalse(validate(altered, self.state, 1000, 700))
        self.assertFalse(validate(self.layout | {"command": "anything"}, self.state, 1000, 700))

    def test_buttons_and_body_cannot_be_declared_draggable(self):
        for rectangle in [{"x": 0, "y": 0, "width": 100, "height": 48},
                          {"x": 100, "y": 30, "width": 100, "height": 80},
                          {"x": float('nan'), "y": 0, "width": 100, "height": 48}]:
            self.assertFalse(validate(self.layout | {"dragRegions": [rectangle]}, self.state, 1000, 700))
        self.assertFalse(validate(self.layout, self.state | {"rect": None}, 1000, 700))
        self.assertTrue(validate(self.layout | {"dragRegions": []}, self.state | {"rect": None}, 1000, 700))

    def test_menu_anchor_and_actual_viewport(self):
        menu = {"version": 1, "type": "computers", "revision": 7,
                "anchor": {"x": 120, "y": 4, "width": 140, "height": 32}}
        self.assertTrue(validate(menu, self.state, 1000, 700))
        self.assertFalse(validate(menu | {"anchor": {"x": 999, "y": 0, "width": 100, "height": 20}}, self.state, 1000, 700))
        self.assertFalse(validate(self.layout, self.state, 500, 350))
        self.assertFalse(validate(None, self.state, 1000, 700))
        self.assertFalse(validate(menu, None, 1000, 700))
