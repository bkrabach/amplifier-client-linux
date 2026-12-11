"""Adapter to the installed service's authoritative launcher; never systemctl/PIDs."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import threading

from .connections import origin


class LocalService:
    def __init__(self, root: Path | None = None):
        self._root = root
        if root is not None and not root.is_absolute():
            raise ValueError("The installed service needs an absolute folder.")
        self._lock = threading.Lock()
        self._pending = None
        self.managed = False
        self.expected_binding = None
        self.issue = None

    @property
    def root(self):
        if self._root is not None:
            return self._root
        roots = [Path.home() / ".local/share" / name for name in
                 ("amplifier", "amplifier-unified", "amplifier-host")]
        present = [root for root in roots if os.path.lexists(root)]
        if len(present) > 1:
            raise ValueError("More than one Amplifier folder exists. Use the installer to choose the installation; all folders were kept.")
        return present[0] if present else roots[0]

    def _record(self):
        # Existence identifies where to inspect, never which command to try.
        # The installation's own launcher still validates its full payload.
        root = self.root
        if root.resolve() != root:
            raise ValueError("The Amplifier installation folder is not a direct path.")
        for folder in (root, root / "bin"):
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise ValueError("The Amplifier installation folder is not owned by your account.")
        fd = os.open(root / "consumer-installation.json", os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > 1024 * 1024):
                raise ValueError("The Amplifier installation record is not private to your account.")
            raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("The Amplifier installation record is too large.")
            value = json.loads(raw)
        if (not isinstance(value, dict) or value.get("schemaVersion") != 1
                or value.get("kind") != "packaged-posix-host" or value.get("phase") != "complete"
                or value.get("root") != str(root)
                or value.get("launcher") not in {str(root / "bin/amplifier"), str(root / "bin/amplifier-unified")}
                or not isinstance(value.get("home"), str) or not Path(value["home"]).is_absolute()
                or not isinstance(value.get("launcherSha256"), str)):
            raise ValueError("The installed Amplifier command could not be confirmed. Use the installer to repair it.")
        if self.expected_binding and any(value.get(key) != self.expected_binding[key]
                                         for key in ("root", "launcher", "home")):
            raise ValueError("The local installation changed. Its saved connection was kept.")
        return value

    @property
    def launcher(self):
        return Path(self._record()["launcher"])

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
        self.issue = None
        try:
            if not os.path.lexists(self.root):
                return False
            self._launcher(self._record())
            return True
        except (OSError, ValueError) as error:
            self.issue = str(error)
            return False

    @staticmethod
    def _launcher(record):
        launcher = Path(record["launcher"])
        with os.fdopen(os.open(launcher, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700
                    or info.st_size > 1024 * 1024):
                raise ValueError("The local Amplifier launcher is not owned by your account.")
            raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024 or hashlib.sha256(raw).hexdigest() != record["launcherSha256"]:
                raise ValueError("The installed Amplifier command changed. Use the installer to repair it.")
        return launcher

    def _command(self, args: list[str], *, structured: bool = True, result_codes=(0,), read_only=False):
        launcher = self._launcher(self._record())
        self._settle_pending()
        # Inherit the installation's ordinary environment. No token is read here.
        process = subprocess.Popen([str(launcher), *args], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        try:
            # The installed owner bounds its own phases. Keep an issued effect
            # busy until it returns, rather than detaching a still-running child.
            stdout, _ = process.communicate(timeout=120) if read_only else process.communicate()
        except subprocess.TimeoutExpired as exc:
            # Retain a slow read and drain it before another command can run.
            self._pending = process
            raise ValueError("The service status read has not finished. Its outcome is not confirmed.") from exc
        if process.returncode not in result_codes or len(stdout) > 1024 * 1024:
            raise ValueError("Amplifier could not confirm the service command. Open the installer to repair it.")
        if not structured:
            return None
        try:
            return json.loads(stdout.splitlines()[-1])
        except (ValueError, IndexError) as exc:
            raise ValueError("The installed service returned an unrecognized result.") from exc

    def _settle_pending(self):
        if self._pending is not None:
            if self._pending.poll() is None:
                raise ValueError("The previous service command is still running. Check again shortly.")
            if self._pending.stdin is not None and self._pending.stdin.closed:
                self._pending.stdin = None  # EOF already sent; communicate must not flush it again.
            self._pending.communicate()
            self._pending = None

    def _observe(self):
        value = self._command(["--consumer-setup-observe"], read_only=True)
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

    def observe_maintenance(self):
        """One serialized owner observation for the passive health/status pair."""
        with self._lock:
            value = self._observe()
            try:
                status = self._maintenance_result(["service", "status", "--json"], read_only=True) if value["ok"] else None
            except (OSError, ValueError):
                status = None  # A maintenance read cannot erase independently observed health.
            return value, status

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

    def maintenance(self, action, *, request_id=None):
        """Present existing CLI outcomes; this adapter owns no update policy."""
        commands = {"status": ["service", "status", "--json"],
                    "check": ["update", "--check", "--json"],
                    "update": ["update", "--json"]}
        if action not in commands:
            raise ValueError("Choose an existing Amplifier maintenance action.")
        if request_id is not None:
            from .maintenance import _id
            if action != "update" or not _id(request_id):
                raise ValueError("Use the original Update request identity.")
            commands[action] += ["--request-id", request_id]
        with self._lock:
            before = self._observe()
            if before["service"].get("registered") is not True:
                raise ValueError("This app does not own the local service registration.")
            if action in {"check", "update"} and before["ok"] is not True:
                raise ValueError("Start Amplifier before checking or installing updates. Repair remains available.")
            return self._maintenance_result(commands[action], read_only=action == "status")

    def _maintenance_result(self, command, *, read_only):
        result = self._command(command, result_codes=(0, 1), read_only=read_only)
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise ValueError("Amplifier could not confirm the request. Refresh status before trying again.")
        return result

    def finish_update(self, request):
        """Ask the same installed owner to finish its original desktop request."""
        from .maintenance import Finish, process_birth
        with self._lock:
            launcher = self._launcher(self._record())
            self._settle_pending()
            process = subprocess.Popen([str(launcher), "update", "--finish-native", request.operation,
                "--parent-pid", str(os.getpid()), "--parent-created", process_birth()],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True, bufsize=0)
            self._pending = process
        return Finish(process, request).ready()
