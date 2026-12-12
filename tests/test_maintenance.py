import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from amplifier_desktop.connections import Connection, Connections
from amplifier_desktop.local_service import LocalService
from amplifier_desktop.maintenance import (Finish, Request, binding, checkpoint, process_birth,
                                          prepared, prepare_script, cancel_script, view_script)
from scripts.package import identity


class MaintenanceTest(unittest.TestCase):
    def setUp(self):
        self.request = Request("a" * 32, "b" * 64)

    def ready_frame(self, **changes):
        return json.dumps({"schemaVersion": 1, "status": "ready", "operation": self.request.operation,
                           "requestSha256": self.request.digest, **changes}).encode() + b"\n"

    def test_only_current_confirmed_original_is_offered(self):
        update = {"operation": self.request.operation, "requestSha256": self.request.digest,
                  "status": "native-ready", "readyToExit": True}
        result = {"ok": True, "maintenance": {"updates": {"phase": "checked"}, "nativeUpdate": update}}
        self.assertEqual(Request.observed(result), self.request)
        # The public CLI projects nativeUpdate beside updates, not inside its page state.
        self.assertIsNone(Request.observed({"ok": True, "maintenance": {"updates": {"nativeUpdate": update}}}))
        for value in ("preparing", "unknown", "cancelled", "installed"):
            other = copy.deepcopy(result)
            other["maintenance"]["nativeUpdate"]["status"] = value
            self.assertIsNone(Request.observed(other))
        self.assertIsNone(Request.observed({**result, "ok": False}))
        with self.assertRaises(ValueError):
            Request("../request", "b" * 64)

    def test_pipe_commits_only_exact_ready_and_cancellation_closes_input(self):
        process = SimpleNamespace(stdout=io.BytesIO(self.ready_frame()), stdin=io.BytesIO())
        finish = Finish(process, self.request).ready()
        finish.commit()
        self.assertEqual(json.loads(process.stdin.getvalue()), {"schemaVersion": 1, "action": "commit",
            "operation": self.request.operation, "requestSha256": self.request.digest})
        finish.cancel()
        self.assertFalse(process.stdin.closed)  # A sent commit cannot be relabeled cancelled.
        cancelled = SimpleNamespace(stdout=io.BytesIO(self.ready_frame()), stdin=io.BytesIO())
        Finish(cancelled, self.request).ready().cancel()
        self.assertTrue(cancelled.stdin.closed)

    def test_malformed_foreign_terminal_and_oversize_frames_never_commit(self):
        for raw in (b"private exception\n", b"x" * 1025, self.ready_frame(operation="c" * 32),
                    self.ready_frame(requestSha256="c" * 64), self.ready_frame(status="installed"),
                    self.ready_frame(schemaVersion=True), self.ready_frame(extra="private")):
            with self.subTest(raw=raw[:30]):
                process = SimpleNamespace(stdout=io.BytesIO(raw), stdin=io.BytesIO())
                with self.assertRaisesRegex(ValueError, "not confirmed"):
                    Finish(process, self.request).ready()
                self.assertTrue(process.stdin.closed)

    def test_failed_commit_remains_uncertain_without_second_write(self):
        class Broken(io.BytesIO):
            calls = 0
            def write(self, value):
                self.calls += 1
                raise BrokenPipeError
        process = SimpleNamespace(stdout=io.BytesIO(self.ready_frame()), stdin=Broken())
        finish = Finish(process, self.request).ready()
        with self.assertRaises(BrokenPipeError):
            finish.commit()
        finish.cancel()
        self.assertTrue(finish.committed)
        self.assertTrue(process.stdin.closed)
        with self.assertRaisesRegex(ValueError, "already attempted"):
            finish.commit()
        self.assertEqual(process.stdin.calls, 1)

    def test_partial_write_or_flush_failure_closes_original_pipe_without_retry(self):
        class Broken(io.BytesIO):
            calls = 0
            def write(self, value):
                self.calls += 1
                return super().write(value[:10] if partial else value)
            def flush(self):
                raise OSError("unconfirmed")
        for partial in (True, False):
            with self.subTest(partial=partial):
                process = SimpleNamespace(stdout=io.BytesIO(self.ready_frame()), stdin=Broken())
                finish = Finish(process, self.request).ready()
                with self.assertRaises(OSError):
                    finish.commit()
                self.assertTrue(process.stdin.closed)
                self.assertTrue(finish.committed)
                self.assertEqual(process.stdin.calls, 1)

    def test_parent_identity_uses_actual_linux_start_ticks(self):
        birth = process_birth()
        self.assertTrue(birth.isdecimal())
        self.assertGreater(int(birth), 0)
        raw = f"{os.getpid()} (name with ) parenthesis) S " + " ".join(["0"] * 18 + ["123"])
        with patch.object(Path, "read_text", return_value=raw):
            self.assertEqual(process_birth(), "123")
        with self.assertRaises(ValueError):
            process_birth(True)

    def test_installed_launcher_gets_only_fixed_original_and_parent_identity(self):
        local = LocalService(Path("/owned"))
        process = SimpleNamespace(stdout=io.BytesIO(self.ready_frame()), stdin=io.BytesIO())
        with patch.object(local, "_record", return_value={}), \
                patch.object(local, "_launcher", return_value=Path("/owned/bin/amplifier")), \
                patch("amplifier_desktop.maintenance.process_birth", return_value="123"), \
                patch("subprocess.Popen", return_value=process) as launch:
            local.finish_update(self.request)
        self.assertEqual(launch.call_args.args[0], ["/owned/bin/amplifier", "update", "--finish-native",
            "a" * 32, "--parent-pid", str(os.getpid()), "--parent-created", "123"])
        self.assertTrue(launch.call_args.kwargs["start_new_session"])
        self.assertEqual(launch.call_args.kwargs["bufsize"], 0)
        self.assertNotIn("shell", launch.call_args.kwargs)

    def test_cancelled_ready_child_settles_eof_before_a_later_command(self):
        import sys
        local = LocalService(Path("/owned"))
        process = subprocess.Popen([sys.executable, "-I", "-S", "-c",
            "import sys; sys.stdout.buffer.write(" + repr(self.ready_frame()) + ");sys.stdout.flush();"
            "assert sys.stdin.buffer.readline() == b''"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        try:
            local._pending = process
            Finish(process, self.request).ready().cancel()
            self.assertEqual(process.wait(timeout=5), 0)
            local._settle_pending()
            self.assertIsNone(local._pending)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    stream.close()

    def test_checkpoint_uses_existing_registry_without_content_or_another_file(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = Connections(Path(directory))
            connection = Connection.create("One", "https://one.example")
            registry.add(connection)
            page = {"registration": connection.id, "viewId": "c" * 32, "binding": binding(connection)}
            saved = {"operation": self.request.operation, "requestSha256": self.request.digest,
                     "windows": [{"pages": [page], "active": connection.id, "width": 900, "height": 700,
                                  "maximized": False, "fullscreen": False, "settings": None}]}
            registry.reopen = checkpoint(saved)
            registry.save()
            self.assertEqual(Connections(Path(directory)).reopen, saved)
            self.assertEqual([p.name for p in Path(directory).iterdir()], ["connections.json"])
            self.assertEqual(registry.path.stat().st_mode & 0o777, 0o600)
            changed = copy.deepcopy(saved)
            changed["windows"][0]["pages"][0]["url"] = "https://one.example/?chat=private"
            with self.assertRaises(ValueError):
                checkpoint(changed)
            for field, value in (("active", []), ("width", True), ("settings", {})):
                changed = copy.deepcopy(saved)
                changed["windows"][0][field] = value
                with self.assertRaises(ValueError):
                    checkpoint(changed)
            duplicated = copy.deepcopy(saved)
            duplicated["windows"] *= 2
            with self.assertRaises(ValueError):
                checkpoint(duplicated)
            self.assertNotEqual(binding(connection), binding(Connection.create("One", "https://one.example")))
            self.assertEqual(checkpoint({**saved, "windows": []})["windows"], [])

    def test_readiness_is_exact_and_failure_never_counts_as_ready(self):
        receipt = {"version": 1, "viewId": "c" * 32, "requestId": "a" * 32, "ready": True}
        self.assertTrue(prepared(receipt, "c" * 32, self.request))
        for delta in ({"ready": False}, {"version": True}, {"viewId": "d" * 32},
                      {"requestId": "d" * 32}, {"reason": "unsaved-editor"}):
            self.assertFalse(prepared({**receipt, **delta}, "c" * 32, self.request))

    @unittest.skipUnless(shutil.which("node"), "Node is required for the source JavaScript boundary")
    def test_identity_and_restart_only_reach_exact_main_frame_existing_lifecycle(self):
        program = """import vm from 'node:vm'; import assert from 'node:assert/strict';
        const script=SCRIPT, prepare=PREPARE, cancel=CANCEL;
        function context(origin, frame=false){const c={location:{origin}};c.window=c;c.top=frame?{}:c;vm.createContext(c);vm.runInContext(script,c);return c;}
        const c=context('https://one.example');assert.equal(c.amplifierView.id,'cccccccccccccccccccccccccccccccc');
        let calls=0,cancelled=0;c.amplifierViewLifecycle={version:1,prepareRestart:async id=>{calls++;return {version:1,viewId:c.amplifierView.id,requestId:id,ready:true}},cancelRestart:()=>cancelled++};
        const result=await vm.runInContext('(async()=>{'+prepare+'})()',c);assert.equal(result.ready,true);assert.equal(calls,1);
        vm.runInContext(cancel,c);assert.equal(cancelled,1);
        for(const foreign of [context('https://other.example'),context('https://one.example',true)]){
          assert.equal(foreign.amplifierView,undefined);assert.equal(await vm.runInContext('(async()=>{'+prepare+'})()',foreign),null);}
        delete c.amplifierViewLifecycle;assert.equal(await vm.runInContext('(async()=>{'+prepare+'})()',c),null);
        """.replace("SCRIPT", json.dumps(view_script("c" * 32, "https://one.example"))).replace(
            "PREPARE", json.dumps(prepare_script("c" * 32, self.request, "https://one.example"))).replace(
            "CANCEL", json.dumps(cancel_script(self.request)))
        result = subprocess.run([shutil.which("node"), "--input-type=module"], input=program,
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)


class PackageIdentityTest(unittest.TestCase):
    def test_source_stamp_requires_exact_committed_inputs_and_inventories_fixed_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            originals = {"scripts/package.py": b"package", "pyproject.toml": b"version=0", "packaging/postinst": b"post",
                         "packaging/prerm": b"pre", "packaging/amplifier-desktop": b"launch"}
            for name, content in originals.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            def git(args, **_kwargs):
                return originals[args[-1].split(":", 1)[1]]
            files = [(root / "packaging/amplifier-desktop", Path("usr/bin/amplifier-desktop"))]
            with patch("scripts.package.subprocess.check_output", side_effect=git):
                value, raw = identity(root, files, "0.1.2", "d" * 40)
                self.assertEqual(json.loads(raw), value)
                self.assertEqual(value["files"][0]["path"], "/usr/bin/amplifier-desktop")
                self.assertEqual(value["files"][0]["mode"], 0o755)
                (root / "packaging/amplifier-desktop").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "Commit"):
                    identity(root, files, "0.1.2", "d" * 40)


if __name__ == "__main__":
    unittest.main()
