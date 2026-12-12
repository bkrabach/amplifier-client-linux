#!/usr/bin/python3
"""Compose a small Debian package using Ubuntu's system GTK/WebKit dependencies."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib


EXECUTABLES = {"usr/bin/amplifier-desktop",
               "usr/lib/amplifier-desktop/amplifier-certificate-setup"}
IDENTITY = "usr/lib/amplifier-desktop/identity.json"


SETTINGS = {
    "native-settings.html": "b8dde4a6e4e63d6365847e080c18794e9986ab6a7f69541b740e7b34aa4063a0",
    "assets/native-settings/native-settings.css": "456df98df413d99f72e0c6848f9debb7fa08894184b4188599eafd52b2af4d9c",
    "assets/native-settings/native-settings.js": "04773b26dfe397efa3f2de17f2ce03f09a05dc975b85ac5374b6bcdee5263627",
}


def identity(source, files, version, revision=None):
    """Bind installed native files to their exact original authoring revision."""
    revision = revision or subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("Choose the exact native source revision")
    originals = set()
    for original, target in files:
        name = target.as_posix().removeprefix("usr/lib/amplifier-desktop/")
        if name in SETTINGS:
            if not original.is_file() or hashlib.sha256(original.read_bytes()).hexdigest() != SETTINGS[name]:
                raise ValueError("Build the selected Settings client as described in CONTRIBUTING.md")
        else:
            originals.add(original)
    originals.update(source / name for name in ("pyproject.toml", "packaging/postinst", "packaging/prerm", "scripts/package.py"))
    for original in originals:
        expected = subprocess.check_output(
            ["git", "show", revision + ":" + original.relative_to(source).as_posix()], cwd=source)
        if original.read_bytes() != expected:
            raise ValueError("Commit the native package inputs before binding their source")
    value = {"schemaVersion": 1, "product": "amplifier-client-linux", "source": revision,
             "version": version, "entrypoint": "/usr/bin/amplifier-desktop",
             "files": [{"path": "/" + target.as_posix(), "size": original.stat().st_size,
                        "sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
                        "mode": 0o755 if target.as_posix() in EXECUTABLES else 0o644}
                       for original, target in sorted(files, key=lambda item: item[1].as_posix())]}
    return value, (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def build(destination: Path, *, revision=None):
    source = Path(__file__).resolve().parents[1]
    version = tomllib.loads((source / "pyproject.toml").read_text())["project"]["version"]
    destination.mkdir(parents=True, exist_ok=True)
    result = destination / f"amplifier-desktop_{version}_all.deb"
    if result.exists():
        raise ValueError("The package already exists. Keep it or select a new output folder.")
    with tempfile.TemporaryDirectory(prefix="amplifier-desktop-package-") as temporary:
        root = Path(temporary)
        files = [(p, Path("usr/lib/amplifier-desktop/amplifier_desktop") / p.name)
                 for p in sorted((source / "amplifier_desktop").glob("*.py"))]
        files += [(source / "packaging/amplifier-desktop", Path("usr/bin/amplifier-desktop")),
                  (source / "packaging/amplifier-certificate-setup",
                   Path("usr/lib/amplifier-desktop/amplifier-certificate-setup")),
                  (source / "packaging/com.microsoft.amplifier.certificate-setup.policy",
                   Path("usr/share/polkit-1/actions/com.microsoft.amplifier.certificate-setup.policy")),
                  (source / "packaging/io.github.bkrabach.Amplifier.desktop",
                   Path("usr/share/applications/io.github.bkrabach.Amplifier.desktop")),
                  (source / "assets/amplifier-icon-256.png",
                   Path("usr/share/icons/hicolor/256x256/apps/io.github.bkrabach.Amplifier.png")),
                  (source / "LICENSE", Path("usr/share/doc/amplifier-desktop/copyright")),
                  (source / "assets/LICENSE", Path("usr/share/doc/amplifier-desktop/branding-license")),
                  (source / "assets/origin.json", Path("usr/share/doc/amplifier-desktop/branding-origin.json")),
                  (source / "packaging/amplifier-desktop.apparmor", Path("etc/apparmor.d/amplifier-desktop"))]
        files += [(source / "output/web-client/dist" / name, Path("usr/lib/amplifier-desktop") / name)
                  for name in SETTINGS]
        native, native_raw = identity(source, files, version, revision)
        for original, target in files:
            target = root / target
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, target)
            target.chmod(0o755 if target.relative_to(root).as_posix() in EXECUTABLES else 0o644)
        (root / IDENTITY).write_bytes(native_raw)
        (root / IDENTITY).chmod(0o644)
        for folder in [root, *(p for p in root.rglob("*") if p.is_dir())]:
            folder.chmod(0o755)
        control = root / "DEBIAN"
        control.mkdir(mode=0o755)
        control.chmod(0o755)
        (control / "control").write_text(
            f"Package: amplifier-desktop\nVersion: {version}\nArchitecture: all\n"
            "Maintainer: Amplifier contributors <noreply@github.com>\n"
            "Section: utils\nPriority: optional\n"
            "Depends: python3 (>= 3.12), python3-gi, python3-cryptography, gir1.2-gtk-4.0 (>= 4.10), "
            "gir1.2-webkit-6.0, apparmor (>= 4.0), pkexec, ca-certificates\n"
            "Homepage: https://github.com/bkrabach/amplifier-client-linux\n"
            "Description: Amplifier's Ubuntu desktop workspace\n"
            " Native windows for local and remote Amplifier computers, using the system WebKit engine.\n")
        (control / "control").chmod(0o644)
        (control / "conffiles").write_text("/etc/apparmor.d/amplifier-desktop\n")
        (control / "conffiles").chmod(0o644)
        for script in ("postinst", "prerm"):
            shutil.copyfile(source / "packaging" / script, control / script)
            (control / script).chmod(0o755)
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(root), str(result)], check=True)
        receipt = {"version": version, "file": result.name, "bytes": result.stat().st_size,
                   "sha256": hashlib.sha256(result.read_bytes()).hexdigest(),
                   "source": native["source"], "manifestSha256": hashlib.sha256(native_raw).hexdigest(),
                   "kind": "unreleased-source-preview", "architecture": "all",
                   "sourceFiles": {str(target): hashlib.sha256(original.read_bytes()).hexdigest()
                                   for original, target in files},
                   "controlFiles": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                    for p in control.iterdir() if p.is_file()}}
        receipt["sourceFiles"][IDENTITY] = receipt["manifestSha256"]
        (destination / "package.json").write_text(json.dumps(receipt, indent=2) + "\n")
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist"))
    parser.add_argument("--source", help="Exact native source revision (defaults to HEAD)")
    args = parser.parse_args()
    print(build(args.output.resolve(), revision=args.source))
