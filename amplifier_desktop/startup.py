"""The desktop app's XDG startup entry; the service owns its own startup."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import tempfile

ENTRY = "io.github.bkrabach.Amplifier.desktop"
CONTENT = """[Desktop Entry]
Type=Application
Name=Amplifier
Comment=Keep Amplifier available without opening a window
Exec=/usr/bin/amplifier-desktop --background
TryExec=/usr/bin/amplifier-desktop
Icon=io.github.bkrabach.Amplifier
Terminal=false
X-Amplifier-Managed=true
"""


class Startup:
    def __init__(self, config: Path):
        self.path = config / "autostart" / ENTRY

    def enabled(self):
        if not self.path.exists() and not self.path.is_symlink():
            return None
        info = self.path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o022 or info.st_size > 16384):
            raise ValueError("The existing Amplifier startup entry was kept. Change it in Startup Applications.")
        body = self.path.read_text()
        if body not in {CONTENT + "Hidden=false\n", CONTENT + "Hidden=true\n"}:
            raise ValueError("The existing Amplifier startup entry was kept. Change it in Startup Applications.")
        return body.endswith("Hidden=false\n")

    def set(self, enabled: bool, *, new_default=False):
        if type(enabled) is not bool:
            raise ValueError("Choose whether Amplifier opens at sign-in.")
        if new_default and (self.path.exists() or self.path.is_symlink()):
            return  # Preserve even a desktop-managed or disabled existing choice.
        self.enabled()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.path.parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("Your startup folder is not private to your account.")
        fd, name = tempfile.mkstemp(prefix=".amplifier-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w") as stream:
                stream.write(CONTENT + ("Hidden=false\n" if enabled else "Hidden=true\n"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)
