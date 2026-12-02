"""Bounded native-window presentation; no host, service or connection authority.

Wire: microsoft/amplifier-client-web/docs/native-window.md.
"""
from __future__ import annotations

import json
import math
import re

WORLD = "amplifier-window-presentation"
MAX_MESSAGE = 16384


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def rectangle(value, width, height):
    if not isinstance(value, dict) or set(value) != {"x", "y", "width", "height"}:
        return False
    x, y, w, h = (value[k] for k in ("x", "y", "width", "height"))
    return (all(number(n) for n in (x, y, w, h)) and min(x, y) >= 0
            and min(w, h) > 0 and x + w <= width + 1 and y + h <= height + 1)


def viewport(value):
    if not isinstance(value, dict) or set(value) != {"width", "height"}:
        return None
    size = value["width"], value["height"]
    return size if all(number(n) and n > 0 for n in size) else None


def validate(message, state, width, height):
    """Validate only the current main document's presentation request."""
    if not isinstance(message, dict) or not state:
        return False
    if type(message.get("version")) is not int or message["version"] != 1:
        return False
    if type(message.get("revision")) is not int or message["revision"] != state["revision"]:
        return False
    if message.get("type") == "computers":
        return (set(message) == {"version", "type", "revision", "anchor"}
                and rectangle(message["anchor"], width, height))
    if message.get("type") != "layout" or set(message) != {
            "version", "type", "revision", "viewport", "dragRegions", "background"}:
        return False
    size = viewport(message["viewport"])
    if size is None or any(abs(actual - expected) > 2 for actual, expected in zip(size, (width, height))):
        return False
    background = message["background"]
    if background is not None and (not isinstance(background, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", background)):
        return False
    regions = message["dragRegions"]
    if not isinstance(regions, list) or len(regions) > 64:
        return False
    area = state["rect"]
    for r in regions:
        if not area or not rectangle(r, width, height):
            return False
        if (r["x"] < area["x"] or r["y"] < area["y"] or
                r["x"] + r["width"] > area["x"] + area["width"] + 1 or
                r["y"] + r["height"] > area["y"] + area["height"] + 1):
            return False
    return True


def scripts(origin):
    """The privileged handler exists only in an isolated TOP_FRAME content world.

    Page code gets a presentation-only facade. Subframes cannot reach the
    isolated handler, including same-origin frames with their own window events.
    """
    origin = json.dumps(origin)
    page = r'''(() => {
      if (window !== top || location.origin !== ORIGIN) return;
      let state = null;
      addEventListener('amplifier-native-state', e => {
        if (e.target !== window || typeof e.detail !== 'string') return;
        try { state = JSON.parse(e.detail); } catch { return; }
        dispatchEvent(new Event('amplifier-window-changed'));
      });
      Object.defineProperty(window, 'amplifierWindow', {value: Object.freeze({
        version: 1, getState: () => state,
        postMessage: message => {
          let text; try { text = JSON.stringify(message); } catch { return; }
          if (text && text.length <= 16384)
            dispatchEvent(new CustomEvent('amplifier-native-send', {detail: text}));
        }
      })});
    })();'''.replace("ORIGIN", origin)
    isolated = r'''(() => {
      if (window !== top || location.origin !== ORIGIN) return;
      let state = null;
      globalThis.amplifierBindWindow = value => {
        state = value;
        dispatchEvent(new CustomEvent('amplifier-native-state', {detail: JSON.stringify(value)}));
      };
      addEventListener('amplifier-native-send', e => {
        if (e.target !== window || !state || typeof e.detail !== 'string' || e.detail.length > 16384) return;
        let message; try { message = JSON.parse(e.detail); } catch { return; }
        if (message?.revision !== state.revision) return;
        window.webkit.messageHandlers.amplifierWindow.postMessage(JSON.stringify({
          origin: location.origin, revision: state.revision, message
        }));
      });
    })();'''.replace("ORIGIN", origin)
    return page, isolated
