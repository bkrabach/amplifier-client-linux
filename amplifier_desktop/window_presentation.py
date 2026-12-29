"""Bounded native-window presentation; no host, service or connection authority.

Wire: microsoft/amplifier-client-web/docs/native-window.md.
"""
from __future__ import annotations

import json
import math
import re
from urllib.parse import parse_qsl, urlsplit, urlunsplit

WORLD = "amplifier-window-presentation"
MAX_MESSAGE = 16384
MAX_REVISION = 2**53 - 1
SETTINGS_GROUPS = frozenset({"general", "ai", "computers", "appearance", "updates", "privacy"})
SETTINGS_PAGES = {
    "general": "chat-input", "ai": "ai-connections", "computers": "computers",
    "appearance": "appearance", "updates": "updates", "privacy": "privacy",
}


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
    if not isinstance(message, dict) or not isinstance(state, dict):
        return False
    version = state.get("version")
    if (type(version) is not int or version not in (1, 2, 3)
            or type(message.get("version")) is not int or message["version"] != version):
        return False
    if version == 3 and type(state.get("localMaintenance")) is not bool:
        return False
    if (type(message.get("revision")) is not int
            or not 0 <= message["revision"] <= MAX_REVISION
            or message["revision"] != state.get("revision")
            or not all(number(n) and n > 0 for n in (width, height))):
        return False
    if message.get("type") == "computers":
        return (set(message) == {"version", "type", "revision", "anchor"}
                and rectangle(message["anchor"], width, height))
    keys = {"version", "type", "revision", "viewport", "dragRegions", "background"}
    if version >= 2:
        keys.add("settings")
    if message.get("type") != "layout" or set(message) != keys:
        return False
    if version >= 2 and not settings_presentation(message["settings"]):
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


def settings_presentation(value):
    """Closed visible-Settings report; no requested navigation or local values."""
    return (value is None or isinstance(value, dict) and set(value) == {"group"}
            and (value["group"] is None or isinstance(value["group"], str)
                 and value["group"] in SETTINGS_GROUPS))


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
        version: 3, getState: () => state,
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


def focus_wrap_script(backward):
    """Focus the first (or last) Tab stop, only when no page element has focus.

    Fixed DOM-only source for the isolated world; it reports nothing to the app.
    The engine refuses hidden, disabled and inert elements, so take the first
    candidate that actually receives focus.
    """
    return r'''(() => {
      const current = document.activeElement;
      if (current && current !== document.body && current !== document.documentElement) return false;
      // Editing hosts are Tab stops although they report tabIndex -1.
      const order = el => el.isContentEditable && !el.hasAttribute('tabindex') ? 0 : el.tabIndex;
      const stops = [...document.querySelectorAll('a[href],area[href],button,input,select,textarea,'
          + 'summary,iframe,audio[controls],video[controls],[contenteditable],[tabindex]')]
        .filter(el => order(el) >= 0)
        .sort((a, b) => (order(a) || Number.MAX_SAFE_INTEGER) - (order(b) || Number.MAX_SAFE_INTEGER));
      if (BACKWARD) stops.reverse();
      return stops.some(el => {
        el.focus({focusVisible: true});
        return document.activeElement === el;
      });
    })()'''.replace("BACKWARD", "true" if backward else "false")


def _origin(value):
    if (not isinstance(value, str) or len(value) > 2048
            or re.search(r"[\x00-\x20\x7f]", value)):
        raise ValueError("Choose a saved computer origin.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise ValueError("Choose a saved computer origin.") from error
    if (parsed.scheme not in {"https", "http"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
            or "\\" in value or port is not None and not 0 < port <= 65535):
        raise ValueError("Choose a saved computer origin.")
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def settings_url(origin, group=None):
    """One fixed Settings destination; the registration owner supplies origin."""
    selected = _origin(origin)
    if group is None:
        return selected + "/?settings"
    if not isinstance(group, str) or group not in SETTINGS_GROUPS:
        raise ValueError("Choose an existing Settings group.")
    return selected + "/?settings=" + SETTINGS_PAGES[group]


def _launch_identity(document, revision):
    if (not isinstance(document, str) or not 0 < len(document) <= 100
            or re.search(r"[\x00-\x1f\x7f]", document)
            or type(revision) is not int or not 0 < revision <= MAX_REVISION):
        raise ValueError("The workspace document changed.")


def launch_document(origin):
    """Read the current main document token without adding a native receiver."""
    origin = json.dumps(_origin(origin))
    return ("window === window.top && location.origin === new URL(" + origin
            + ").origin && location.pathname === '/'"
            + " ? window.__amplifierWorkspaceLaunch?.document ?? null : null")


def launch_delivery(document, revision, url):
    """Deliver a fixed URL to the existing web consumer, never execute its text."""
    _launch_identity(document, revision)
    if not isinstance(url, str) or len(url) > 4096 or re.search(r"[\x00-\x20\x7f]", url):
        raise ValueError("Choose an existing workspace destination.")
    parsed = urlsplit(url)
    origin = _origin(urlunsplit((parsed.scheme, parsed.netloc, "", "", "")))
    query = parse_qsl(parsed.query, keep_blank_values=True)
    if parsed.path != "/" or parsed.fragment or len(query) != 1:
        raise ValueError("Choose an existing workspace destination.")
    key, value = query[0]
    chat = key == "chat" and 0 < len(value) <= 200 and not re.search(r"[\x00-\x1f\x7f]", value)
    setting = key == "settings" and value in {"", *SETTINGS_PAGES.values()}
    if not (chat or setting):
        raise ValueError("Choose an existing workspace destination.")
    return ("window === window.top && location.origin === new URL(" + json.dumps(origin)
            + ").origin && location.pathname === '/' && window.__amplifierWorkspaceLaunch?.offer("
            + json.dumps(document) + ", " + str(revision) + ", " + json.dumps(url) + ")")


def launch_cancel(document, revision):
    _launch_identity(document, revision)
    return ("window === window.top && location.pathname === '/'"
            + " && window.__amplifierWorkspaceLaunch?.cancel(" + json.dumps(document)
            + ", " + str(revision) + ")")


def launch_script(origin):
    """URL-only LaunchQueue adapter, installed in the main page at document start.

    The native window binds the document token and registration before offering.
    No service operation, file, credential, or native message handler is exposed.
    """
    origin = json.dumps(_origin(origin))
    return r'''(() => {
      const origin = new URL(ORIGIN).origin;
      if (window !== window.top || location.origin !== origin || location.pathname !== '/') return;
      const nativeQueue = window.launchQueue;
      const nativeSetConsumer = typeof nativeQueue?.setConsumer === 'function' ? nativeQueue.setConsumer : null;
      let document = crypto.randomUUID();
      const initialURL = location.href;
      let consumer = null, pending = null, revision = 0, initialLaunch = false, firstNativeLaunch = true;
      function drain() {
        if (!consumer || pending === null) return;
        const targetURL = pending;
        pending = null;
        consumer(Object.freeze({targetURL}));
      }
      function setConsumer(callback) {
        if (typeof callback !== 'function') throw new TypeError('A launch consumer is required.');
        let nativeDelivered = false;
        const result = nativeSetConsumer?.call(nativeQueue, params => {
          const duplicate = firstNativeLaunch && initialLaunch && params?.targetURL === initialURL && !params?.files?.length;
          firstNativeLaunch = false;
          nativeDelivered = true;
          if (!duplicate) callback(params);
        });
        consumer = callback;
        if (!initialLaunch) {
          initialLaunch = true;
          if (!nativeDelivered) callback(Object.freeze({targetURL:initialURL}));
        }
        drain();
        return result;
      }
      if (nativeQueue) {
        if (!nativeSetConsumer) return;
        try {
          Object.defineProperty(nativeQueue, 'setConsumer', {value:setConsumer, writable:true, configurable:true});
        } catch { return; }
      } else {
        Object.defineProperty(window, 'launchQueue', {value:Object.freeze({setConsumer}), configurable:true});
      }
      function current(expected, next) {
        return expected === document && Number.isSafeInteger(next) && next >= revision;
      }
      addEventListener('pagehide', () => {
        pending = null;
        document = crypto.randomUUID();
      });
      Object.defineProperty(window, '__amplifierWorkspaceLaunch', {value:Object.freeze({
        get document() { return document; },
        offer(expected, next, target) {
          if (!current(expected, next) || next === revision) return false;
          let url;
          try { url = new URL(target); } catch { return false; }
          const ids = url.searchParams.getAll('chat'), id = ids[0];
          const settings = url.searchParams.getAll('settings');
          const chat = ids.length === 1 && id && id.length <= 200 && !/[\x00-\x1f\x7f]/.test(id);
          const setting = settings.length === 1 && ['', 'chat-input', 'ai-connections', 'computers', 'appearance', 'updates', 'privacy'].includes(settings[0]);
          if (location.origin !== origin || url.origin !== origin || url.pathname !== '/'
              || url.username || url.password || url.hash || [...url.searchParams].length !== 1 || !(chat || setting)) return false;
          revision = next;
          pending = url.href;
          drain();
          return true;
        },
        cancel(expected, next) {
          if (!current(expected, next)) return false;
          revision = next;
          pending = null;
          return true;
        }
      })});
    })();'''.replace("ORIGIN", origin)
