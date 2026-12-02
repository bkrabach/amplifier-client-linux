#!/usr/bin/python3
"""Normal installed-launch check, exclusively on this project's disposable CI runner.

The guard prevents accidental invocation; it does not establish host identity.
Never run on a machine that is kept. No service or model is used.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import time


def descendants(pid):
    found = {pid}
    rows = {}
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        try:
            status = dict(line.split(":", 1) for line in (path / "status").read_text().splitlines() if ":" in line)
            rows[int(path.name)] = int(status["PPid"].strip())
        except (OSError, ValueError, KeyError):
            continue
    while True:
        new = {child for child, parent in rows.items() if parent in found} - found
        if not new:
            return found
        found.update(new)


def main():
    if (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_OS") != "Linux"
            or os.environ.get("GITHUB_REPOSITORY") != "bkrabach/amplifier-client-linux"):
        raise RuntimeError("This fixture is only for the project's disposable hosted runner.")
    sys.path.insert(0, "/usr/lib/amplifier-desktop")
    from amplifier_desktop.connections import Connection, Connections
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
    restrictions = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns").read_text().strip()
    assert restrictions == "1", "The global namespace restriction must stay enabled"
    assert "WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS" not in os.environ
    with tempfile.TemporaryDirectory(prefix="amplifier-installed-fixture-") as temporary:
        root = Path(temporary)
        certificate, key = root / "test.crt", root / "test.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(certificate)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                requests.append(True)
                self.send_response(200)
                self.end_headers()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        registry = Connections(root / "config/amplifier-desktop")
        registry.add(Connection.create("Installed fixture", f"https://127.0.0.1:{server.server_port}"))
        environment = {**os.environ, "XDG_CONFIG_HOME": str(root / "config"), "XDG_DATA_HOME": str(root / "data")}
        process = subprocess.Popen(["/usr/bin/amplifier-desktop"], env=environment,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        observed = {}
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                assert process.poll() is None, "Normal installed app exited before native workspace"
                for pid in descendants(process.pid):
                    path = Path("/proc") / str(pid)
                    try:
                        args = (path / "cmdline").read_bytes().split(b"\0")
                        name = Path(os.fsdecode(args[0])).name
                        if pid == process.pid or name in {"WebKitWebProcess", "WebKitNetworkProcess"}:
                            label = (path / "attr/current").read_text().strip()
                            assert label.startswith("amplifier-desktop "), (name, label)
                            observed["application" if pid == process.pid else name] = label
                    except (FileNotFoundError, ProcessLookupError):
                        continue
                if {"application", "WebKitWebProcess", "WebKitNetworkProcess"} <= set(observed):
                    break
                time.sleep(0.05)
            assert {"application", "WebKitWebProcess", "WebKitNetworkProcess"} <= set(observed), observed
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call_sync("io.github.bkrabach.Amplifier", "/io/github/bkrabach/Amplifier",
                          "org.gtk.Actions", "Activate", GLib.Variant("(sava{sv})", ("quit", [], {})),
                          None, Gio.DBusCallFlags.NONE, 5000, None)
            assert process.wait(timeout=10) == 0
            assert requests == [], "Untrusted fixture must not receive an HTTP request"
            assert Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns").read_text().strip() == restrictions
            print(json.dumps({"normalInstalledEntry": "passed", "profiles": observed,
                              "globalUserNamespaceRestriction": restrictions, "fixtureHTTPRequests": 0,
                              "remoteOnlyQuit": "passed", "modelCalls": 0, "serviceEffects": 0}))
        finally:
            if process.poll() is None:
                # This exact Popen is the fixture's remote-only viewer, never a host.
                process.terminate()
                process.wait(timeout=10)
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
