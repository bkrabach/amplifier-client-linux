"""Ordinary-user presentation adapter for exact local OS certificate consent."""
from __future__ import annotations

from html.parser import HTMLParser
import json
import os
from pathlib import Path
import stat
import subprocess

from .certificate_helper import certificate, fingerprint, validate

HELPER = Path("/usr/lib/amplifier-desktop/amplifier-certificate-setup")


def _public(path, *, limit=16 * 1024):
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError("The local certificate path changed. Check the installation first.")
    for directory in (path.parent.parent, path.parent):
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("The local certificate folder is not owned by your account.")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & 0o022 or info.st_size > limit):
            raise ValueError("The local public certificate file changed.")
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("The local public certificate file is too large.")
        return raw.decode("utf-8")


def material(local):
    with local._lock:
        observed = local._observe()
        binding = local.binding(observed)
        if observed["ok"] is not True or not binding["origin"].startswith("https://"):
            raise ValueError("Start this local Amplifier installation before setting up its secure connection.")
        directory = Path(binding["home"]) / "config/tls"
        paths = {"caCertificate": directory / "ca.crt", "leafCertificate": directory / "leaf.crt"}
        public = {key: _public(path) for key, path in paths.items()}
        ca = fingerprint(certificate(public["caCertificate"]))
        leaf = fingerprint(certificate(public["leafCertificate"]))
        if ca != binding["caFingerprint"]:
            raise ValueError("The local connection changed. Check the installation before approving it.")
        proof = local._command(["--consumer-local-browser-trust", binding["origin"], ca, leaf], read_only=True)
        expected = {"schemaVersion": 1, "action": "local-browser-trust", "ok": True,
                    "root": binding["root"], "home": binding["home"], "origin": binding["origin"],
                    "caFingerprint": ca, "leafFingerprint": leaf, "trust": "not_requested"}
        if (not isinstance(proof, dict) or any(proof.get(key) != value for key, value in expected.items())
                or {key: _public(path) for key, path in paths.items()} != public):
            raise ValueError("Amplifier could not confirm this installation's ready secure connection.")
        value = {**public, "origin": binding["origin"], "stableName": proof.get("stableName"),
                 "caFingerprint": ca, "leafFingerprint": leaf}
        validate(value)
        return value


def _helper():
    for path in reversed(HELPER.parents):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("The installed certificate setup helper needs repair.")
    info = HELPER.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0
            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o755):
        raise ValueError("The installed certificate setup helper needs repair.")
    return str(HELPER)


def approve(local):
    value = material(local)
    result = subprocess.run(["/usr/bin/pkexec", "--disable-internal-agent", _helper(), "add"],
                            input=json.dumps(value).encode("utf-8"), capture_output=True)
    if result.returncode == 126:
        return {"ok": False, "status": "cancelled", "message": "Certificate setup was cancelled. You can finish it later."}
    if result.returncode == 127:
        return {"ok": False, "status": "approval-unavailable",
                "message": "Ubuntu could not obtain administrator approval. Ask an administrator to use the instructions below."}
    try:
        if len(result.stdout) > 8192:
            raise ValueError
        outcome = json.loads(result.stdout)
        if (result.returncode != 0 or not isinstance(outcome, dict) or outcome.get("schemaVersion") != 1
                or outcome.get("action") != "add" or outcome.get("ok") is not True
                or outcome.get("status") != "installed" or outcome.get("caFingerprint") != value["caFingerprint"]):
            raise ValueError
    except (ValueError, UnicodeError):
        return {"ok": False, "status": "not-confirmed",
                "message": "Ubuntu has not confirmed certificate setup. Use the instructions below to check it before trying again."}
    # Administrator consent may outlive the original connection observation.
    # Keep the exact successful OS change, but never apply its success to a
    # replacement installation/certificate or request approval again here.
    try:
        unchanged = material(local) == value
    except Exception:
        unchanged = False
    if not unchanged:
        return {"ok": False, "status": "connection-changed", "trustStatus": "installed",
                "caFingerprint": value["caFingerprint"],
                "message": "Ubuntu approved the certificate, but Amplifier's local connection changed or could not be confirmed. Check the installation before continuing."}
    return {"ok": True, "status": "installed", "message": "Ubuntu now trusts this local connection. Quit Amplifier and reopen it to finish signing in."}


class _GuideText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"h1", "h2", "p", "pre"}:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def instructions(local):
    local._record()
    parser = _GuideText()
    parser.feed(_public(local.root / "browser-setup/index.html", limit=64 * 1024))
    return "".join(parser.parts).strip()
