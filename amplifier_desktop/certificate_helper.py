"""One administrator-approved change to Ubuntu's existing certificate store.

This module is installed root-owned and runs under isolated system Python. It
never executes installation code or accepts a path, command, key or credential.
"""
from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import stat
import subprocess
import sys
import uuid

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

MAX_REQUEST = 48 * 1024
STORE = Path("/usr/local/share/ca-certificates")
UPDATE = "/usr/sbin/update-ca-certificates"
FIELDS = {"origin", "stableName", "caFingerprint", "leafFingerprint", "caCertificate", "leafCertificate"}


def fingerprint(certificate):
    return ":".join(f"{part:02X}" for part in certificate.fingerprint(hashes.SHA256()))


def certificate(raw):
    if (not isinstance(raw, str) or len(raw) > 16 * 1024
            or re.fullmatch(r"\s*-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----\s*", raw) is None):
        raise ValueError("Expected one public certificate.")
    return x509.load_pem_x509_certificate(raw.encode("ascii"))


def validate(value, *, adding=True):
    """Enforce the installed owner's constrained local CA/server certificate shape."""
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise ValueError("Unsupported certificate request.")
    name = value["stableName"]
    if not isinstance(name, str) or re.fullmatch(r"amplifier-[0-9a-f]{32}\.local", name) is None:
        raise ValueError("Expected this installation's local name.")
    from urllib.parse import urlsplit
    if not isinstance(value["origin"], str) or len(value["origin"]) > 255:
        raise ValueError("Expected the installation's exact local HTTPS address.")
    address = urlsplit(value["origin"])
    if (address.scheme != "https" or address.hostname not in {"localhost", name}
            or address.username is not None or address.password is not None
            or address.path or address.query or address.fragment
            or address.port is None or not 1 <= address.port <= 65535
            or value["origin"] != f"https://{address.hostname}:{address.port}"):
        raise ValueError("Expected the installation's exact local HTTPS address.")
    ca, leaf = certificate(value["caCertificate"]), certificate(value["leafCertificate"])
    if fingerprint(ca) != value["caFingerprint"] or fingerprint(leaf) != value["leafFingerprint"]:
        raise ValueError("The public certificates changed.")
    expected_names = [x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])
                      for text in ("Amplifier Local CA", "Amplifier Unified Local CA")]
    basic = ca.extensions.get_extension_for_class(x509.BasicConstraints)
    usage = ca.extensions.get_extension_for_class(x509.KeyUsage)
    constraints = ca.extensions.get_extension_for_class(x509.NameConstraints)
    if (ca.subject not in expected_names or ca.issuer != ca.subject
            or not basic.critical or not basic.value.ca or basic.value.path_length != 0
            or not usage.critical or not usage.value.key_cert_sign or not usage.value.crl_sign
            or usage.value.digital_signature or usage.value.content_commitment
            or usage.value.key_encipherment or usage.value.data_encipherment or usage.value.key_agreement
            or not constraints.critical or constraints.value.excluded_subtrees):
        raise ValueError("The certificate is not Amplifier's constrained local CA.")
    permitted = constraints.value.permitted_subtrees or []
    expected = {x509.DNSName("localhost"), x509.DNSName(name),
                x509.IPAddress(ipaddress.ip_network("127.0.0.1/32")),
                x509.IPAddress(ipaddress.ip_network("::1/128"))}
    if len(permitted) != 4 or set(permitted) != expected:
        raise ValueError("The CA permits names outside this installation.")
    # Existing consumer CAs have no EKU; their exact namespace is constrained.
    # Do not pretend that Ubuntu's CA import is a purpose-specific trust API.
    try:
        purpose = ca.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        if list(purpose) != [ExtendedKeyUsageOID.SERVER_AUTH]:
            raise ValueError("The CA has an unexpected certificate purpose.")
    except x509.ExtensionNotFound:
        pass
    ca.verify_directly_issued_by(ca)
    leaf.verify_directly_issued_by(ca)
    leaf_basic = leaf.extensions.get_extension_for_class(x509.BasicConstraints)
    leaf_usage = leaf.extensions.get_extension_for_class(x509.KeyUsage).value
    leaf_names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    if (not leaf_basic.critical or leaf_basic.value.ca or leaf_usage.key_cert_sign or leaf_usage.crl_sign
            or list(leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value)
            != [ExtendedKeyUsageOID.SERVER_AUTH]
            or len(leaf_names) != 4 or set(leaf_names) != {
                x509.DNSName("localhost"), x509.DNSName(name),
                x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                x509.IPAddress(ipaddress.ip_address("::1"))}):
        raise ValueError("The server certificate differs from the local installation.")
    now = datetime.now(timezone.utc)
    if adding and any(not item.not_valid_before.replace(tzinfo=timezone.utc) <= now
                      < item.not_valid_after.replace(tzinfo=timezone.utc) for item in (ca, leaf)):
        raise ValueError("The local certificates are not currently valid.")
    return ca.public_bytes(serialization.Encoding.PEM), ca.public_bytes(serialization.Encoding.DER)


def _store():
    """Open fixed root-owned directories without following a substituted link."""
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in STORE.parts[1:]:
            following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = following
            info = os.fstat(fd)
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError("Ubuntu's certificate directory is not administrator-owned.")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _existing(directory, name):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0
                or info.st_nlink != 1 or info.st_mode & 0o022 or info.st_size > 16 * 1024):
            raise ValueError("The existing certificate file was kept because its ownership differs.")
        return stream.read(16 * 1024 + 1), (info.st_dev, info.st_ino)


def change(operation, value):
    if operation not in {"add", "remove"}:
        raise ValueError("Choose certificate setup or removal.")
    pem, der = validate(value, adding=operation == "add")
    name = "amplifier-" + hashlib.sha256(der).hexdigest() + ".crt"
    directory = _store()
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        existing = _existing(directory, name)
        if existing is not None and existing[0] != pem:
            raise ValueError("The existing certificate file differs; it was kept.")
        if operation == "add" and existing is None:
            temporary = ".amplifier-" + uuid.uuid4().hex
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o644, dir_fd=directory)
            try:
                with os.fdopen(fd, "wb") as stream:
                    os.fchmod(stream.fileno(), 0o644)
                    os.fchown(stream.fileno(), 0, 0)
                    stream.write(pem)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory,
                        follow_symlinks=False)
            finally:
                os.unlink(temporary, dir_fd=directory)
        elif operation == "remove" and existing is not None:
            current = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if (current.st_dev, current.st_ino) != existing[1]:
                raise ValueError("The certificate file changed; it was kept.")
            os.unlink(name, dir_fd=directory)
        os.fsync(directory)
        # The maintained distribution tool owns its bundle and generated links.
        # An interrupted/failed refresh is not success. The next explicit action
        # can reconcile this same exact anchor; no second trust ledger is needed.
        completed = subprocess.run([UPDATE], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"})
        if completed.returncode:
            raise ValueError("Ubuntu did not confirm its certificate-store update. Check this exact certificate's current trust before trying again.")
        present = der in ssl.create_default_context(
            cafile="/etc/ssl/certs/ca-certificates.crt").get_ca_certs(binary_form=True)
        if present != (operation == "add"):
            raise ValueError("Ubuntu's current certificate trust did not confirm the requested result.")
        return {"schemaVersion": 1, "action": operation, "ok": True,
                "caFingerprint": value["caFingerprint"],
                "status": "installed" if operation == "add" else "removed"}
    finally:
        os.close(directory)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        caller = os.environ.get("PKEXEC_UID", "")
        if (os.geteuid() != 0 or not caller.isdecimal() or int(caller) <= 0
                or len(args) != 1 or args[0] not in {"add", "remove"}):
            raise ValueError("Use Amplifier's administrator-approved certificate setup.")
        raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise ValueError("The public certificate request is too large.")
        value = change(args[0], json.loads(raw))
    except Exception:
        # Do not expose raw subprocess output, paths or caller-controlled values.
        value = {"schemaVersion": 1, "ok": False,
                 "message": "Ubuntu could not confirm this certificate change. Your other certificates were kept."}
    print(json.dumps(value, sort_keys=True))
    return 0 if value["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
