import io
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from scripts.check_package import check
from scripts.package import SETTINGS, build


SOURCE = Path(__file__).resolve().parents[1]
HELPER = "usr/lib/amplifier-desktop/amplifier-certificate-setup"
POLICY = "usr/share/polkit-1/actions/com.microsoft.amplifier.certificate-setup.policy"


class CertificatePackageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="amplifier-certificate-package-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.directory = Path(cls.temporary.name)
        cls.package = build(cls.directory)

    def test_package_has_exact_root_owned_helper_policy_and_dependencies(self):
        result = check(self.directory)
        self.assertFalse(result["installed"])
        raw = subprocess.check_output(["dpkg-deb", "--fsys-tarfile", str(self.package)])
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            files = {member.name.removeprefix("./"): member for member in archive if member.isfile()}
            for relative in SETTINGS:
                member = files["usr/lib/amplifier-desktop/" + relative]
                self.assertEqual(archive.extractfile(member).read(),
                                 (SOURCE / "output/web-client/dist" / relative).read_bytes())
            for name, original, mode in (
                (HELPER, "packaging/amplifier-certificate-setup", 0o755),
                (POLICY, "packaging/com.microsoft.amplifier.certificate-setup.policy", 0o644),
            ):
                with self.subTest(path=name):
                    member = files[name]
                    self.assertEqual((member.uid, member.gid, member.mode), (0, 0, mode))
                    self.assertEqual(archive.extractfile(member).read(), (SOURCE / original).read_bytes())
            self.assertEqual([name for name in files if "/polkit-1/" in name], [POLICY])
        depends = subprocess.check_output(
            ["dpkg-deb", "--field", str(self.package), "Depends"], text=True)
        packages = {item.strip().split()[0] for item in depends.strip().split(",")}
        self.assertTrue({"pkexec", "ca-certificates", "python3-cryptography"} <= packages)
        self.assertNotIn("policykit-1", packages)

    def test_policy_requires_each_active_session_administrator_approval(self):
        policy = ET.parse(SOURCE / "packaging/com.microsoft.amplifier.certificate-setup.policy").getroot()
        actions = policy.findall("action")
        self.assertEqual(len(actions), 1)
        action = actions[0]
        self.assertEqual(action.attrib, {"id": "com.microsoft.amplifier.certificate-setup"})
        self.assertEqual({node.tag: node.text for node in action.find("defaults")},
                         {"allow_any": "no", "allow_inactive": "no", "allow_active": "auth_admin"})
        annotations = action.findall("annotate")
        self.assertEqual([(node.attrib, node.text) for node in annotations],
                         [({"key": "org.freedesktop.policykit.exec.path"}, "/" + HELPER)])
        self.assertEqual({node.tag for node in action}, {"description", "message", "defaults", "annotate"})

    def test_wrapper_uses_isolated_python_and_fixed_distribution_source(self):
        wrapper = SOURCE / "packaging/amplifier-certificate-setup"
        self.assertEqual(wrapper.read_text().splitlines()[0], "#!/usr/bin/python3 -I")
        helper = types.ModuleType("amplifier_desktop.certificate_helper")
        calls = []
        helper.main = lambda: calls.append(sys.path[0]) or 0
        with patch.dict(sys.modules, {helper.__name__: helper}), patch.object(sys, "path", list(sys.path)):
            with self.assertRaises(SystemExit) as result:
                runpy.run_path(str(wrapper), run_name="__main__")
        self.assertEqual(result.exception.code, 0)
        self.assertEqual(calls, ["/usr/lib/amplifier-desktop"])


if __name__ == "__main__":
    unittest.main()
