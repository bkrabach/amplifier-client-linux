#!/usr/bin/python3
"""Check exact package contents and import extracted source without installing it."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile


EXECUTABLES = {"usr/bin/amplifier-desktop",
               "usr/lib/amplifier-desktop/amplifier-certificate-setup"}


def check(directory: Path):
    receipt = json.loads((directory / "package.json").read_text())
    package = directory / receipt["file"]
    assert hashlib.sha256(package.read_bytes()).hexdigest() == receipt["sha256"]
    expected = receipt["sourceFiles"]
    raw = subprocess.check_output(["dpkg-deb", "--fsys-tarfile", str(package)])
    observed = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for member in archive:
            assert member.uid == member.gid == 0
            assert member.isfile() or member.isdir(), "Unexpected link or special file"
            name = member.name.removeprefix("./")
            if member.isfile():
                assert name in expected and name not in observed
                assert member.mode == (0o755 if name in EXECUTABLES else 0o644)
                observed[name] = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
                if name == "usr/lib/amplifier-desktop/identity.json":
                    native = json.loads(archive.extractfile(member).read())
            else:
                assert member.mode == 0o755
    assert observed == expected
    assert observed["usr/lib/amplifier-desktop/identity.json"] == receipt["manifestSha256"]
    assert native["product"] == "amplifier-client-linux"
    assert native["source"] == receipt["source"] and native["version"] == receipt["version"]
    assert native["entrypoint"] == "/usr/bin/amplifier-desktop"
    assert {row["path"].removeprefix("/"): row["sha256"] for row in native["files"]} == {
        name: digest for name, digest in observed.items() if name != "usr/lib/amplifier-desktop/identity.json"}
    controls = subprocess.check_output(["dpkg-deb", "--ctrl-tarfile", str(package)])
    with tarfile.open(fileobj=io.BytesIO(controls), mode="r:") as archive:
        observed_controls = {}
        for member in archive:
            assert member.uid == member.gid == 0
            if member.isfile():
                name = member.name.removeprefix("./")
                assert member.mode == (0o755 if name in {"postinst", "prerm"} else 0o644)
                observed_controls[name] = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
            else:
                assert member.isdir()
        assert observed_controls == receipt["controlFiles"]
    with tempfile.TemporaryDirectory(prefix="amplifier-desktop-readback-") as temporary:
        subprocess.run(["dpkg-deb", "-x", str(package), temporary], check=True)
        library = str(Path(temporary) / "usr/lib/amplifier-desktop")
        subprocess.run(["/usr/bin/python3", "-I", "-c",
                        "import sys;sys.path.insert(0,sys.argv[1]);"
                        "from amplifier_desktop.ui import Amplifier;"
                        "from amplifier_desktop.connections import Connection;"
                        "assert Connection.create('Fixture','https://example.org').origin=='https://example.org'",
                        library], check=True)
    return {"package": package.name, "sha256": receipt["sha256"],
            "files": len(observed), "sourceImport": "passed", "installed": False}


if __name__ == "__main__":
    print(json.dumps(check(Path(sys.argv[1] if len(sys.argv) > 1 else "dist"))))
