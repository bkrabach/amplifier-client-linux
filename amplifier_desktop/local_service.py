"""Adapter to the installed service's authoritative launcher; never systemctl/PIDs."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import threading

from .connections import origin


class LocalService:
    def __init__(self, root: Path | None = None):
        self.root = root or Path.home() / ".local/share/amplifier-unified"
        if not self.root.is_absolute():
            raise ValueError("The installed service needs an absolute folder.")
        self.launcher = self.root / "bin/amplifier-unified"
        self._lock = threading.Lock()
        self._pending = None
        self.managed = False
        self.expected_binding = None

    @staticmethod
    def binding(value):
        """Identity from the installed owner's authenticated observation, not a URL."""
        network = value["network"]
        result = {key: value.get(key) for key in ("root", "launcher", "home")}
        result.update(origin=network["origin"], caFingerprint=network.get("caFingerprint", ""))
        from .connections import Connection
        Connection.create("This computer", result["origin"], local=True,
                          retained_local_http=network.get("mode") == "retained-loopback-http", binding=result)
        return result

    def available(self) -> bool:
        return self.launcher.is_file()

    def _command(self, args: list[str], *, structured: bool = True):
        info = self.launcher.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("The local Amplifier launcher is not owned by your account.")
        if self._pending is not None:
            if self._pending.poll() is None:
                raise ValueError("The previous service command is still running. Check again shortly.")
            self._pending.communicate()
            self._pending = None
        # Inherit the installation's ordinary environment. No token is read here.
        process = subprocess.Popen([str(self.launcher), *args], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        try:
            stdout, _ = process.communicate(timeout=120)
        except subprocess.TimeoutExpired as exc:
            # Do not kill a lifecycle command and pretend its effect was cancelled.
            self._pending = process
            raise ValueError("The service command has not finished. Its outcome is not confirmed.") from exc
        if process.returncode or len(stdout) > 1024 * 1024:
            raise ValueError("Amplifier could not confirm the service command. Open the installer to repair it.")
        if not structured:
            return None
        try:
            return json.loads(stdout.splitlines()[-1])
        except (ValueError, IndexError) as exc:
            raise ValueError("The installed service returned an unrecognized result.") from exc

    def _observe(self):
        value = self._command(["--consumer-setup-observe"])
        if (not isinstance(value, dict) or value.get("schemaVersion") != 1
                or Path(value.get("root", "")) != self.root
                or Path(value.get("launcher", "")) != self.launcher
                or not isinstance(value.get("service"), dict)
                or type(value.get("ok")) is not bool):
            raise ValueError("The local service did not confirm this installation.")
        if value["ok"] and (value["service"].get("registered") is not True
                            or value["service"].get("ready") is not True):
            raise ValueError("The local service did not confirm that it is ready.")
        network = value.get("network", {})
        url = origin(network.get("origin", ""),
                     local_http=network.get("mode") == "retained-loopback-http")
        value["network"] = {**network, "origin": url}
        binding = self.binding(value)
        if self.expected_binding is not None and self.expected_binding != binding:
            raise ValueError("The local installation changed. Its saved connection and sign-in were kept; use Computers to reconnect deliberately.")
        return value

    def observe(self):
        with self._lock:
            return self._observe()

    def start(self):
        with self._lock:
            before = self._observe()
            if before["service"].get("registered") is True:
                # An uncertain Start still belongs to this local lifecycle. Quit
                # must reconcile it rather than leave a late start unaccounted for.
                self.managed = True
            if before["ok"]:
                return before
            service = before["service"]
            if (service.get("registered") is not True
                    or service.get("health", {}).get("service") not in {"stopped", "failed"}):
                raise ValueError("The local service needs attention. Use the Amplifier installer.")
            self._command(["service", "start", "--json"])
            after = self._observe()
            if not after["ok"] or after["service"].get("ready") is not True:
                raise ValueError("Amplifier has not confirmed that it is ready.")
            return after

    def stop(self):
        with self._lock:
            before = self._observe()
            if before["service"].get("registered") is not True:
                raise ValueError("This app does not own the local service registration.")
            if before["service"].get("health", {}).get("service") != "stopped":
                self._command(["service", "stop"], structured=False)
            after = self._observe()
            if after["service"].get("health", {}).get("service") != "stopped":
                raise ValueError("Amplifier has not confirmed that the service stopped.")
            return after

    def restart(self):
        with self._lock:
            before = self._observe()
            if before["service"].get("registered") is not True:
                raise ValueError("This app does not own the local service registration.")
            self._command(["service", "restart", "--json"])
            after = self._observe()
            if not after["ok"]:
                raise ValueError("Amplifier has not confirmed that the service restarted.")
            return after
