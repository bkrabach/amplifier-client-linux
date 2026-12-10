import json
import os
from pathlib import Path
import tempfile
import unittest

from amplifier_desktop.connections import Connection, Connections, browser_url, origin, private_directory


class ConnectionsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "settings"

    def test_remote_origins_are_canonical(self):
        self.assertEqual(origin("https://EXAMPLE.org:443/"), "https://example.org")
        self.assertEqual(origin("https://[::1]:8451/"), "https://[::1]:8451")
        self.assertEqual(origin("https://bücher.example"), "https://xn--bcher-kva.example")

    def test_untrusted_origin_forms_are_refused(self):
        for value in ["http://host", "https://user:pass@host", "https://host/chat", "https://host/?token=x",
                      "https://host/#secret", "https://host:99999", "https://host:bad", "file:///tmp/file",
                      "javascript:alert(1)", "https://host\\evil", "https://host\n", "https://"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                origin(value)

    def test_only_installed_numeric_loopback_can_use_http(self):
        self.assertEqual(origin("http://127.0.0.1:8123", local_http=True), "http://127.0.0.1:8123")
        self.assertEqual(origin("http://[::1]:8123", local_http=True), "http://[::1]:8123")
        for value in ["http://localhost", "http://192.168.1.4", "http://127.0.0.1.evil"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                origin(value, local_http=True)
        with self.assertRaises(ValueError):
            Connection.create("Remote", "http://127.0.0.1", retained_local_http=True)

    def test_external_links_never_invoke_uri_handlers(self):
        for value in ["file:///tmp/file", "javascript:alert(1)", "custom:run", "https://a:bad/",
                      "https://u:p@a", "https://a\n/path", "https://a\\evil"]:
            self.assertFalse(browser_url(value), value)
        self.assertTrue(browser_url("https://example.org/chat?id=123#reply"))

    def test_connection_destination_is_independent_of_preference_and_name(self):
        registry = Connections(self.directory)
        first = Connection.create("One", "https://one.example")
        second = Connection.create("Two", "https://two.example")
        registry.add(first)
        registry.add(second)
        registry.rename(first.id, "Renamed")
        self.assertTrue(first.owns("https://one.example/chat/123"))
        self.assertFalse(first.owns("https://two.example/chat/123"))
        self.assertFalse(first.owns("https://one.example.evil/"))
        self.assertFalse(first.owns("https://one.example:444/"))
        self.assertEqual(registry.preferred, first.id)
        self.assertEqual(Connections(self.directory).preferred, first.id)
        registry.preferred = second.id
        registry.save()
        self.assertEqual(Connections(self.directory).preferred, second.id)
        self.assertEqual(registry.items[first.id].id, first.id)

    def test_two_accounts_at_one_address_have_distinct_registration_ids(self):
        first = Connection.create("Work", "https://host.example")
        second = Connection.create("Personal", "https://host.example")
        self.assertNotEqual(first.id, second.id)

    def test_current_and_legacy_local_bindings_roundtrip_without_renaming(self):
        for command in ("amplifier", "amplifier-unified"):
            with self.subTest(command=command):
                registry = Connections(self.directory / command)
                root = str(Path(self.temp.name) / command)
                binding = {"root": root, "launcher": root + "/bin/" + command,
                           "home": root + "/app", "origin": "https://localhost:8941",
                           "caFingerprint": "fixture-root"}
                connection = Connection.create("This computer", binding["origin"], local=True, binding=binding)
                registry.add(connection)
                reopened = Connections(self.directory / command)
                self.assertEqual(reopened.items[connection.id], connection)
                self.assertEqual(reopened.items[connection.id].binding, binding)
                for invalid in (root + "/other/amplifier", "/usr/bin/amplifier", root + "/bin/other"):
                    with self.assertRaises(ValueError):
                        Connection.create("This computer", binding["origin"], local=True,
                                          binding={**binding, "launcher": invalid})

    def test_registry_persists_existing_preferences_without_host_credentials(self):
        registry = Connections(self.directory)
        self.assertFalse(registry.tempo_visible)
        connection = Connection.create("Personal", "https://host.example")
        registry.add(connection)
        registry.tempo_visible = True
        registry.save()
        reopened = Connections(self.directory)
        self.assertEqual(reopened.items, registry.items)
        self.assertTrue(reopened.tempo_visible)
        self.assertEqual(reopened.preferred, connection.id)
        self.assertEqual(registry.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(set(json.loads(registry.path.read_text())),
                         {"schemaVersion", "computers", "preferred", "tempoVisible"})

    def test_forget_removes_only_selected_registration(self):
        registry = Connections(self.directory)
        a, b = [Connection.create(name, "https://host.example") for name in ["A", "B"]]
        registry.add(a)
        registry.add(b)
        registry.forget(a.id)
        self.assertEqual(list(Connections(self.directory).items), [b.id])

    def test_does_not_repair_nonprivate_directory_or_follow_symlink(self):
        self.directory.mkdir(mode=0o755)
        self.directory.chmod(0o755)
        with self.assertRaises(ValueError):
            Connections(self.directory)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o755)
        alias = self.directory.parent / "alias"
        alias.symlink_to(self.directory)
        with self.assertRaises(ValueError):
            private_directory(alias)

    def test_relative_environment_directory_is_refused(self):
        with self.assertRaises(ValueError):
            private_directory(Path("relative"))

    def test_saved_file_alias_or_nonprivate_file_is_refused_without_changes(self):
        registry = Connections(self.directory)
        registry.save()
        before = registry.path.read_bytes()
        registry.path.chmod(0o644)
        with self.assertRaises(ValueError):
            Connections(self.directory)
        self.assertEqual(registry.path.read_bytes(), before)
        registry.path.unlink()
        target = self.directory.parent / "target"
        target.write_bytes(before)
        registry.path.symlink_to(target)
        with self.assertRaises(OSError):
            Connections(self.directory)
        self.assertEqual(target.read_bytes(), before)

    def test_bad_registry_kept_for_recovery(self):
        registry = Connections(self.directory)
        registry.save()
        for value in [[], {"schemaVersion": 2, "computers": []},
                      {"schemaVersion": 1, "computers": [{"id": "bad", "name": "a", "origin": "https://a"}]}]:
            registry.path.write_text(json.dumps(value))
            before = registry.path.read_bytes()
            with self.assertRaises(ValueError):
                Connections(self.directory)
            self.assertEqual(registry.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
