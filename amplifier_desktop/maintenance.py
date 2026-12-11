"""Fixed app-only restart handoff; the installed host owns package effects."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re


def _id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{32}", value) is not None


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


@dataclass(frozen=True)
class Request:
    operation: str
    digest: str

    def __post_init__(self):
        if not _id(self.operation) or not _sha(self.digest):
            raise ValueError("The original desktop update could not be confirmed.")

    @classmethod
    def observed(cls, result):
        if not isinstance(result, dict) or result.get("ok") is not True:
            return None
        update = result.get("maintenance", {}).get("updates", {}).get("nativeUpdate")
        if (not isinstance(update, dict) or update.get("status") != "native-ready"
                or update.get("readyToExit") is not True):
            return None
        return cls(update.get("operation"), update.get("requestSha256"))


def process_birth(pid=None):
    """Linux start ticks bind the original native process, not just its PID."""
    pid = os.getpid() if pid is None else pid
    if type(pid) is not int or pid <= 0:
        raise ValueError("The app process could not be confirmed.")
    raw = Path(f"/proc/{pid}/stat").read_text()
    fields = raw[raw.rfind(")") + 2:].split()
    if not raw.startswith(str(pid) + " (") or len(fields) < 20 or not fields[19].isdecimal() or int(fields[19]) <= 0:
        raise ValueError("The app process could not be confirmed.")
    return fields[19]


class Finish:
    """One bounded ready frame; closing input before commit cancels this call."""
    def __init__(self, process, request):
        self.process, self.request, self.committed = process, request, False

    def ready(self):
        raw = self.process.stdout.readline(1025)
        if len(raw) > 1024 or not raw.endswith(b"\n"):
            self.cancel()
            raise ValueError("Desktop update preparation was not confirmed. The app stayed open.")
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            value = None
        expected = {"schemaVersion": 1, "status": "ready", "operation": self.request.operation,
                    "requestSha256": self.request.digest}
        if not isinstance(value, dict) or type(value.get("schemaVersion")) is not int or value != expected:
            self.cancel()
            raise ValueError("Desktop update preparation was not confirmed. The app stayed open.")
        return self

    def cancel(self):
        if not self.committed:
            self._close_input()

    def _close_input(self):
        if self.process.stdin and not self.process.stdin.closed:
            try:
                self.process.stdin.close()
            except OSError:
                pass  # The original reader may already have ended; never retry.

    def commit(self):
        # Once writing begins a lost acknowledgement is uncertain, never an
        # invitation to send another command or erase the saved window state.
        if self.committed:
            raise ValueError("The original update handoff was already attempted. Its outcome must be observed.")
        self.committed = True
        value = {"schemaVersion": 1, "action": "commit", "operation": self.request.operation,
                 "requestSha256": self.request.digest}
        frame = json.dumps(value, separators=(",", ":")).encode() + b"\n"
        try:
            if self.process.stdin.write(frame) != len(frame):
                raise OSError("The original update handoff was incomplete.")
            self.process.stdin.flush()
        except (OSError, ValueError):
            # The real pipe is unbuffered: closing it cannot resend the frame.
            # An accepted commit still waits for this original app's exit.
            self._close_input()
            raise


def binding(connection):
    value = {"registration": connection.id, "origin": connection.origin,
             "local": connection.local, "binding": connection.binding}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def checkpoint(value):
    """Only native layout/identities; never URLs, drafts or browser storage."""
    if (not isinstance(value, dict) or set(value) != {"operation", "requestSha256", "windows"}
            or not _id(value["operation"]) or not _sha(value["requestSha256"])
            or not isinstance(value["windows"], list) or len(value["windows"]) > 32):
        raise ValueError("The app's saved update windows could not be read. They were kept.")
    views = set()
    for window in value["windows"]:
        if (not isinstance(window, dict) or set(window) != {"pages", "active", "width", "height", "maximized", "fullscreen", "settings"}
                or not isinstance(window["pages"], list) or len(window["pages"]) > 32
                or any(type(window[k]) is not int or not 1 <= window[k] <= 32768 for k in ("width", "height"))
                or any(type(window[k]) is not bool for k in ("maximized", "fullscreen"))
                or not (window["settings"] is None or isinstance(window["settings"], str)
                        and window["settings"] in {"general", "ai", "computers", "appearance", "updates", "privacy"})):
            raise ValueError("The app's saved update windows could not be read. They were kept.")
        registrations = set()
        for page in window["pages"]:
            if (not isinstance(page, dict) or set(page) != {"registration", "viewId", "binding"}
                    or not _id(page["registration"]) or not _id(page["viewId"]) or not _sha(page["binding"])
                    or page["registration"] in registrations or page["viewId"] in views):
                raise ValueError("The app's saved update views could not be read. They were kept.")
            registrations.add(page["registration"])
            views.add(page["viewId"])
        if not (window["active"] is None and not registrations or isinstance(window["active"], str)
                and window["active"] in registrations):
            raise ValueError("The app's saved selected computer could not be read. It was kept.")
    if len(views) > 128:
        raise ValueError("Keep fewer app views open before reopening for this update.")
    return json.loads(json.dumps(value))


def view_script(view_id, origin):
    if not _id(view_id):
        raise ValueError("The native view identity is invalid.")
    identity = json.dumps({"version": 1, "id": view_id, "origin": origin}, separators=(",", ":"))
    return "(()=>{const v=" + identity + ";if(window.top===window&&location.origin===v.origin)Object.defineProperty(window,'amplifierView',{value:Object.freeze(v)});})();"


def prepare_script(view_id, request, origin):
    args = json.dumps([view_id, request.operation, origin])
    return "const [v,r,o]=" + args + ";if(window.top!==window||location.origin!==o||window.amplifierView?.id!==v||window.amplifierViewLifecycle?.version!==1)return null;return await window.amplifierViewLifecycle.prepareRestart(r);"


def prepared(value, view_id, request):
    return (isinstance(value, dict) and type(value.get("version")) is int
            and value == {"version": 1, "viewId": view_id, "requestId": request.operation, "ready": True})


def cancel_script(request):
    return "window.amplifierViewLifecycle?.cancelRestart(" + json.dumps(request.operation) + ");"
