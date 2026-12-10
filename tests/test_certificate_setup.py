from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from amplifier_desktop import certificate_helper as helper, certificate_setup as setup


def request(*, broad=False, expired=False, ca_purpose=None, leaf_purpose=ExtendedKeyUsageOID.SERVER_AUTH):
    now = datetime.now(timezone.utc)
    name = "amplifier-" + "a" * 32 + ".local"
    key, leaf_key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Amplifier Local CA")])
    permitted = [x509.DNSName("localhost"), x509.DNSName(name),
                 x509.IPAddress(ipaddress.ip_network("127.0.0.1/32")),
                 x509.IPAddress(ipaddress.ip_network("::1/128"))]
    if broad:
        permitted.append(x509.DNSName("example.com"))
    ca_builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                  .public_key(key.public_key()).serial_number(x509.random_serial_number())
                  .not_valid_before(now - timedelta(days=2))
                  .not_valid_after(now + timedelta(days=-1 if expired else 100))
                  .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                  .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
                  .add_extension(x509.NameConstraints(permitted, None), critical=True))
    if ca_purpose:
        ca_builder = ca_builder.add_extension(x509.ExtendedKeyUsage([ca_purpose]), critical=False)
    ca = ca_builder.sign(key, hashes.SHA256())
    leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
            .issuer_name(subject).public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=2)).not_valid_after(now + timedelta(days=-1 if expired else 10))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([leaf_purpose]), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.DNSName(name),
                x509.IPAddress(ipaddress.ip_address("127.0.0.1")), x509.IPAddress(ipaddress.ip_address("::1"))]), critical=False)
            .sign(key, hashes.SHA256()))
    return {"origin": "https://localhost:8941", "stableName": name,
            "caFingerprint": helper.fingerprint(ca), "leafFingerprint": helper.fingerprint(leaf),
            "caCertificate": ca.public_bytes(serialization.Encoding.PEM).decode(),
            "leafCertificate": leaf.public_bytes(serialization.Encoding.PEM).decode()}


class CertificateBoundaryTest(unittest.TestCase):
    def test_existing_constrained_ca_and_server_leaf(self):
        for purpose in (None, ExtendedKeyUsageOID.SERVER_AUTH):
            value = request(ca_purpose=purpose)
            pem, der = helper.validate(value)
            self.assertEqual(pem.decode(), value["caCertificate"])
            self.assertEqual(hashlib.sha256(der).hexdigest(), value["caFingerprint"].replace(":", "").lower())

    def test_broader_ca_nonserver_leaf_and_invalid_dates_refused(self):
        for kwargs in ({"broad": True}, {"expired": True},
                       {"ca_purpose": ExtendedKeyUsageOID.CLIENT_AUTH},
                       {"leaf_purpose": ExtendedKeyUsageOID.CLIENT_AUTH}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                helper.validate(request(**kwargs))
        # An expired exact anchor can still be removed deliberately.
        helper.validate(request(expired=True), adding=False)

    def test_foreign_host_mismatched_fingerprints_extra_fields_and_multiple_pem_refused(self):
        value = request()
        for change in ({"origin": "https://foreign.example:8941"}, {"origin": "https://localhost:8941/path"},
                       {"origin": "http://localhost:8941"}, {"origin": "https://user@localhost:8941"},
                       {"origin": "https://localhost:99999"}, {"caFingerprint": "00"},
                       {"destination": "/etc/passwd"}, {"caCertificate": value["caCertificate"] * 2}):
            with self.subTest(change=tuple(change)), self.assertRaises((ValueError, TypeError)):
                helper.validate({**value, **change})

    def test_leaf_signed_by_another_ca_refused_before_store_access(self):
        first, other = request(), request()
        first.update(leafCertificate=other["leafCertificate"], leafFingerprint=other["leafFingerprint"])
        with patch.object(helper, "_store") as store, self.assertRaises(InvalidSignature):
            helper.change("add", first)
        store.assert_not_called()

    def test_root_entry_requires_pkexec_caller_and_never_logs_input(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(helper.os, "geteuid", return_value=1000), \
                patch.object(helper, "change") as change, patch("builtins.print") as printed:
            self.assertEqual(helper.main(["add"]), 1)
        change.assert_not_called()
        self.assertEqual(json.loads(printed.call_args.args[0])["ok"], False)


class CertificateStoreTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.value = request()
        self.pem, self.der = helper.validate(self.value)
        self.anchor = self.root / ("amplifier-" + hashlib.sha256(self.der).hexdigest() + ".crt")
        self.context = Mock()
        self.context.get_ca_certs.return_value = [self.der]
        real_fstat = os.fstat
        def root_owned(fd):
            info = list(real_fstat(fd))
            info[4] = info[5] = 0
            return os.stat_result(info)
        patches = [patch.object(helper, "_store", side_effect=lambda: os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)),
                   patch.object(helper.os, "fstat", side_effect=root_owned), patch.object(helper.os, "fchown"),
                   patch.object(helper.ssl, "create_default_context", return_value=self.context),
                   patch.object(helper.subprocess, "run", return_value=subprocess.CompletedProcess([], 0))]
        self.mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)

    def test_add_reuse_remove_only_exact_anchor_and_fixed_tool(self):
        unrelated = self.root / "another-product.crt"
        unrelated.write_bytes(b"unrelated")
        self.assertTrue(helper.change("add", self.value)["ok"])
        self.assertEqual(self.anchor.read_bytes(), self.pem)
        identity = self.anchor.stat().st_ino
        helper.change("add", self.value)
        self.assertEqual(self.anchor.stat().st_ino, identity)
        self.context.get_ca_certs.return_value = []
        self.assertTrue(helper.change("remove", self.value)["ok"])
        self.assertFalse(self.anchor.exists())
        self.assertEqual(unrelated.read_bytes(), b"unrelated")
        for call in self.mocks[-1].call_args_list:
            self.assertEqual(call.args[0], ["/usr/sbin/update-ca-certificates"])
            self.assertNotIn("timeout", call.kwargs)
        self.assertEqual([p.name for p in self.root.iterdir()], ["another-product.crt"])

    def test_foreign_contents_symlink_and_hardlink_are_never_replaced(self):
        foreign = self.root / "saved.crt"
        foreign.write_bytes(b"saved")
        self.anchor.write_bytes(b"different")
        with self.assertRaises(ValueError): helper.change("add", self.value)
        self.assertEqual(self.anchor.read_bytes(), b"different")
        self.anchor.unlink()
        self.anchor.symlink_to(foreign)
        with self.assertRaises(OSError): helper.change("add", self.value)
        self.anchor.unlink()
        os.link(foreign, self.anchor)
        with self.assertRaises(ValueError): helper.change("remove", self.value)
        self.assertEqual(foreign.read_bytes(), b"saved")
        self.mocks[-1].assert_not_called()

    def test_tool_failure_retains_exact_anchor_without_claiming_success(self):
        self.mocks[-1].return_value = subprocess.CompletedProcess([], 1)
        with self.assertRaisesRegex(ValueError, "did not confirm"):
            helper.change("add", self.value)
        self.assertEqual(self.anchor.read_bytes(), self.pem)
        self.assertEqual(list(self.root.iterdir()), [self.anchor])

    def test_successful_tool_without_expected_system_trust_is_not_success(self):
        self.context.get_ca_certs.return_value = []
        with self.assertRaisesRegex(ValueError, "did not confirm"):
            helper.change("add", self.value)


class CertificateAdapterTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.value = request()
        directory = self.root / "app/config/tls"
        directory.mkdir(parents=True)
        (directory / "ca.crt").write_text(self.value["caCertificate"])
        (directory / "leaf.crt").write_text(self.value["leafCertificate"])
        self.binding = {"root": str(self.root), "home": str(self.root / "app"),
                        "launcher": str(self.root / "bin/amplifier"),
                        "origin": self.value["origin"], "caFingerprint": self.value["caFingerprint"]}
        proof = {"schemaVersion": 1, "action": "local-browser-trust", "ok": True,
                 "root": self.binding["root"], "home": self.binding["home"], "trust": "not_requested",
                 **{key: self.value[key] for key in ("origin", "stableName", "caFingerprint", "leafFingerprint")}}
        self.local = SimpleNamespace(root=self.root, _lock=threading.Lock(),
            _observe=Mock(return_value={"ok": True}), binding=lambda _: self.binding,
            _command=Mock(return_value=proof), _record=Mock())

    def test_exact_installed_read_only_proof_precedes_public_only_approval(self):
        outcome = {"schemaVersion": 1, "action": "add", "ok": True, "status": "installed",
                   "caFingerprint": self.value["caFingerprint"]}
        with patch.object(setup, "_helper", return_value=str(setup.HELPER)), \
                patch.object(setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(outcome).encode(), b"")) as run:
            self.assertTrue(setup.approve(self.local)["ok"])
        self.assertEqual(self.local._command.call_args.args[0],
                         ["--consumer-local-browser-trust", self.value["origin"],
                          self.value["caFingerprint"], self.value["leafFingerprint"]])
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), self.value)
        self.assertEqual(run.call_args.args[0], ["/usr/bin/pkexec", "--disable-internal-agent", str(setup.HELPER), "add"])
        self.assertNotIn("timeout", run.call_args.kwargs)

    def test_read_only_refusal_even_exit_zero_stops_before_approval(self):
        self.local._command.return_value = {"schemaVersion": 1, "ok": False}
        with patch.object(setup.subprocess, "run") as run, self.assertRaises(ValueError):
            setup.approve(self.local)
        run.assert_not_called()

    def test_connection_change_during_consent_keeps_exact_trust_result_without_replay(self):
        outcome = {"schemaVersion": 1, "action": "add", "ok": True, "status": "installed",
                   "caFingerprint": self.value["caFingerprint"]}
        changed = {**self.value, "origin": "https://localhost:8942"}
        for later in (changed, OSError("connection unavailable")):
            with self.subTest(unavailable=isinstance(later, Exception)), \
                    patch.object(setup, "material", side_effect=[self.value, later]) as material, \
                    patch.object(setup, "_helper", return_value=str(setup.HELPER)), \
                    patch.object(setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(outcome).encode(), b"")) as run:
                result = setup.approve(self.local)
                self.assertFalse(result["ok"])
                self.assertEqual(result["status"], "connection-changed")
                self.assertEqual(result["trustStatus"], "installed")
                self.assertEqual(result["caFingerprint"], self.value["caFingerprint"])
                self.assertEqual(material.call_count, 2)
                self.assertEqual(run.call_count, 1)

    def test_cancel_no_agent_and_unknown_results_are_not_retried(self):
        for code, body, status in [(126, b"", "cancelled"), (127, b"", "approval-unavailable"),
                                   (0, b"private raw output", "not-confirmed"), (1, b"{}", "not-confirmed")]:
            with self.subTest(code=code), patch.object(setup, "material", return_value=self.value), \
                    patch.object(setup, "_helper", return_value=str(setup.HELPER)), \
                    patch.object(setup.subprocess, "run", return_value=subprocess.CompletedProcess([], code, body, b"private")) as run:
                outcome = setup.approve(self.local)
                self.assertFalse(outcome["ok"])
                self.assertEqual(outcome["status"], status)
                self.assertNotIn("private", json.dumps(outcome))
                self.assertEqual(run.call_count, 1)

    def test_public_symlink_and_connection_change_are_refused(self):
        path = self.root / "app/config/tls/ca.crt"
        original = path.read_text()
        path.unlink()
        target = self.root / "other.crt"
        target.write_text(original)
        path.symlink_to(target)
        with self.assertRaises(ValueError): setup.material(self.local)
        self.local._command.assert_not_called()

    def test_manual_guide_is_readable_without_browser_or_active_content(self):
        folder = self.root / "browser-setup"
        folder.mkdir()
        (folder / "index.html").write_text("<h1>Secure connection</h1><p>Use the administrator's approval.</p>"
            "<pre>sudo update-ca-certificates</pre><script>doNotExecute()</script>")
        text = setup.instructions(self.local)
        self.assertIn("sudo update-ca-certificates", text)
        self.assertNotIn("doNotExecute", text)
        self.local._command.assert_not_called()
