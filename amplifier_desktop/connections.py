"""One private connection list for every window; no host credentials or chat state."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import ipaddress
import json
import os
from pathlib import Path
import stat
import tempfile
from urllib.parse import urlsplit
import uuid


def origin(value: str, *, local_http: bool = False) -> str:
    if not isinstance(value, str) or any(ord(c) < 33 for c in value) or "\\" in value:
        raise ValueError("Enter the computer's HTTPS address.")
    parsed = urlsplit(value)
    if (parsed.scheme not in {"https", "http"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise ValueError("Use the computer address without a sign-in link or credentials.")
    if parsed.scheme == "http":
        try:
            allowed = local_http and ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            allowed = False
        if not allowed:
            raise ValueError("Remote computers need HTTPS. Local HTTP must come from the installed service.")
    try:
        port = parsed.port
        host = parsed.hostname.encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError) as exc:
        raise ValueError("The computer address is not valid.") from exc
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("The computer address has an invalid port.")
    if ":" in host:
        host = "[" + host + "]"
    suffix = "" if port in {None, 443 if parsed.scheme == "https" else 80} else ":" + str(port)
    return f"{parsed.scheme}://{host}{suffix}"


def browser_url(value: str) -> bool:
    """Only ordinary web links leave the viewer; never execute a URI handler."""
    try:
        p = urlsplit(value)
        return (p.scheme in {"http", "https"} and bool(p.hostname)
                and (p.port is None or 1 <= p.port <= 65535)
                and p.username is None and p.password is None
                and not any(ord(c) < 32 for c in value) and "\\" not in value)
    except ValueError:
        return False


@dataclass(frozen=True)
class Connection:
    id: str
    name: str
    origin: str
    local: bool = False
    binding: dict | None = None

    @classmethod
    def create(cls, name: str, address: str, *, local: bool = False,
               retained_local_http: bool = False, binding=None) -> "Connection":
        if not isinstance(name, str) or type(local) is not bool:
            raise ValueError("Give this computer a short name.")
        name = name.strip()
        if not 1 <= len(name) <= 120 or any(ord(c) < 32 for c in name):
            raise ValueError("Give this computer a short name.")
        address = origin(address, local_http=local and retained_local_http)
        if binding is not None:
            if (not local or not isinstance(binding, dict)
                    or set(binding) != {"root", "launcher", "home", "origin", "caFingerprint"}
                    or binding["origin"] != address
                    or any(not isinstance(binding[k], str) or not Path(binding[k]).is_absolute()
                           for k in ("root", "launcher", "home"))
                    or binding["launcher"] not in {
                        str(Path(binding["root"]) / "bin/amplifier"),
                        str(Path(binding["root"]) / "bin/amplifier-unified")}
                    or any(any(ord(c) < 32 for c in binding[k]) for k in ("root", "launcher", "home"))
                    or not isinstance(binding["caFingerprint"], str)):
                raise ValueError("The saved local installation binding is invalid.")
        return cls(uuid.uuid4().hex, name, address, local, binding)

    def owns(self, url: str) -> bool:
        try:
            p = urlsplit(url)
            return browser_url(url) and origin(
                f"{p.scheme}://{p.netloc}", local_http=self.local
            ) == self.origin
        except (TypeError, ValueError):
            return False


def private_directory(path: Path) -> Path:
    """Create only our own application folders; never chmod an existing folder."""
    if not path.is_absolute():
        raise ValueError("Amplifier's settings folder must have an absolute path.")
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Amplifier's desktop settings folder must be private to your account.")
    return path


class Connections:
    def __init__(self, directory: Path):
        self.directory = private_directory(directory)
        self.path = directory / "connections.json"
        self.items: dict[str, Connection] = {}
        self.preferred: str | None = None
        self.tempo_visible = False  # New users start quietly; no overlay is implemented yet.
        self.reopen = None
        if self.path.exists() or self.path.is_symlink():
            flags = os.O_RDONLY | os.O_NOFOLLOW
            with os.fdopen(os.open(self.path, flags), "r", encoding="utf-8") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_mode & 0o077 or info.st_size > 1024 * 1024):
                    raise ValueError("Amplifier's saved computers are not a private settings file.")
                value = json.load(stream)
            if (not isinstance(value, dict) or value.get("schemaVersion") != 1
                    or not isinstance(value.get("computers"), list)):
                raise ValueError("The saved computer list needs a newer Amplifier app.")
            for row in value["computers"]:
                try:
                    item = Connection(**row)
                    checked = Connection.create(item.name, item.origin, local=item.local,
                                                retained_local_http=item.local, binding=item.binding)
                    valid = (uuid.UUID(hex=item.id).hex == item.id and item.id not in self.items
                             and checked.origin == item.origin and checked.name == item.name)
                except (TypeError, ValueError, AttributeError):
                    valid = False
                if not valid:
                    raise ValueError("The saved computer list is not valid; it was preserved.")
                if item.local and any(x.local for x in self.items.values()):
                    raise ValueError("The saved computer list has more than one local installation.")
                self.items[item.id] = item
            self.preferred = value.get("preferred")
            self.tempo_visible = value.get("tempoVisible", False) is True
            if self.preferred not in self.items:
                self.preferred = None
            if "reopen" in value:
                from .maintenance import checkpoint
                self.reopen = checkpoint(value["reopen"])

    def save(self):
        content = {"schemaVersion": 1, "computers": [asdict(x) for x in self.items.values()],
                   "preferred": self.preferred, "tempoVisible": self.tempo_visible}
        if self.reopen is not None:
            from .maintenance import checkpoint
            content["reopen"] = checkpoint(self.reopen)
        fd, name = tempfile.mkstemp(prefix=".connections-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(content, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def add(self, connection: Connection):
        if connection.id in self.items:
            raise ValueError("This computer is already saved.")
        if connection.local and any(x.local for x in self.items.values()):
            raise ValueError("This computer already has a local connection.")
        self.items[connection.id] = connection
        if self.preferred is None:
            self.preferred = connection.id
        self.save()

    def rename(self, ident: str, name: str):
        current = self.items[ident]
        checked = Connection.create(name, current.origin, local=current.local,
                                    retained_local_http=current.local)
        self.items[ident] = Connection(ident, checked.name, current.origin, current.local, current.binding)
        self.save()

    def forget(self, ident: str):
        self.items.pop(ident)
        if self.preferred == ident:
            self.preferred = None
        self.save()
