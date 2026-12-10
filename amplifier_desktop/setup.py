"""Presentation adapter for the installed online setup owner."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import threading


class Setup:
    def __init__(self, launcher=Path("/usr/bin/amplifier-setup")):
        self.launcher = launcher
        self._lock = threading.Lock()

    def available(self):
        return self.launcher.is_file()

    def run(self, *, make_private=False, repair=False, home=None, no_start=False):
        if not self._lock.acquire(blocking=False):
            raise ValueError("Setup is already running. Wait for its result.")
        try:
            info = self.launcher.lstat()
            if (not self.launcher.is_absolute() or not stat.S_ISREG(info.st_mode)
                    or info.st_uid not in {0, os.getuid()} or info.st_mode & 0o022):
                raise ValueError("The installed Amplifier setup entry needs repair.")
            args = [str(self.launcher), "--yes", "--json", "--no-open", "--native-client"]
            if repair:
                args.extend(["--repair", "--adopt-existing"])
                if home is not None:
                    if not Path(home).is_absolute():
                        raise ValueError("Repair needs the saved installation’s absolute data folder.")
                    args.extend(["--existing-home", str(home)])
                if no_start:
                    args.append("--no-start")
            if make_private:
                args.append("--make-shared-private")
            # The canonical owner supplies phase limits and durable recovery.
            # An outer timeout must not kill it between valid phases.
            result = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL)
            if len(result.stdout) > 128 * 1024:
                raise ValueError("Setup could not confirm its result. Reopen setup to check saved progress.")
            try:
                value = json.loads(result.stdout)
            except (ValueError, UnicodeError) as error:
                raise ValueError("Setup could not confirm its result. Reopen setup to check saved progress.") from error
            if (not isinstance(value, dict) or value.get("schemaVersion") != 1
                    or type(value.get("ok")) is not bool
                    or result.returncode not in {0, 1, 2}
                    or (result.returncode == 1 and value.get("ok") is not False)):
                raise ValueError("Setup returned an unrecognized result. Your installation was kept.")
            if value.get("status") in {"ready", "installed"} and value.get("nativeClient") is not True:
                raise ValueError("This setup release has not confirmed native app setup. Check its saved result before continuing.")
            return value
        finally:
            self._lock.release()
