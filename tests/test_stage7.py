"""Офлайн-проверки границ доступа. Только временные учётные записи и вымышленные файлы."""

import json
import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import test_download
from test_beta import build, init

from archive_pilot.download import serve
from archive_pilot.gate import Roster
from archive_pilot.stand import Credentials, SetupError, private_settings


class PrivateConfig(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "example.private.toml"
        self.source.touch(mode=0o600)
        self.source.write_text("api_id=700\n", encoding="utf-8")

    def test_owner_only_and_no_content_in_errors(self):
        self.assertEqual(private_settings(self.source), {"api_id": 700})
        self.source.write_text("canary-invalid-toml", encoding="utf-8")
        with self.assertRaises(SetupError) as caught:
            private_settings(self.source)
        self.assertNotIn("canary", str(caught.exception))
        self.assertNotIn(self.root.name, str(caught.exception))
        self.assertRaises(SetupError, private_settings, self.root)
        self.assertRaises(SetupError, private_settings, self.root / "no-file.toml")

    def test_no_inherited_readers(self):
        # Только пустой файл в закрытой временной папке. В нём нет даже фиктивного ключа.
        empty = self.root / "empty.toml"
        empty.touch(mode=0o600)
        self.assertEqual(private_settings(empty), {})
        if os.name == "nt":
            subprocess.run(
                [
                    str(Path(os.environ["SystemRoot"]) / "System32" / "icacls.exe"),
                    str(empty),
                    "/grant",
                    "*S-1-5-32-545:(R)",
                ],
                check=True,
                capture_output=True,
            )
        else:
            empty.chmod(0o644)
        self.assertRaises(SetupError, private_settings, empty)

    def test_config_has_one_path_and_a_size_limit(self):
        second = self.root / "alias.toml"
        second.hardlink_to(self.source)
        for file in (self.source, second):
            self.assertRaises(SetupError, private_settings, file)
        second.unlink()
        self.source.write_bytes(b"#" + b"x" * 65536)
        self.assertRaises(SetupError, private_settings, self.source)

    def test_child_environment(self):
        dummy = {
            "SPYDOR_PRIVATE": "synthetic-filename",
            "SPYDOR_BOT_TOKEN": "42:fake",
            "PILOT_API_ID": "42",
            "PILOT_API_HASH": "synthetic-api",
            "SPYDOR_DB_KEY_106": "synthetic-password-one",
            "SPYDOR_DB_KEY_107": "synthetic-password-two",
        }
        with patch.dict(os.environ, dummy, clear=True):
            credentials = Credentials.load((106, 107))
            os.environ["KEEP"] = "untouched"
            credentials.clear_environment()
            self.assertEqual(dict(os.environ), {"KEEP": "untouched"})
            for name, value in dummy.items():
                if name != "PILOT_API_ID":
                    self.assertNotIn(value, repr(credentials))


class ApprovedProfiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_explicit_consent_for_every_profile(self):
        source = Path("roster.example.toml").read_text("utf8")
        path = self.root / "test.toml"
        path.write_text(source, encoding="utf8")
        roster = Roster.read(path)
        self.assertFalse(roster.send)
        self.assertEqual(roster.scopes, {106: (107,), 107: (106,)})
        self.assertFalse(any(roster.retained_chats.values()))
        line = "diagnostic_consent = true"
        self.assertEqual(source.count(line), 2)
        for uid in (106, 107):
            before, after = source.split(f"id = {uid}\n", 1)
            for substitute in ("", "diagnostic_consent=false", "diagnostic_consent=1"):
                with self.subTest(uid=uid, substitute=substitute):
                    path.write_text(
                        before + f"id = {uid}\n" + after.replace(line, substitute, 1),
                        encoding="utf8",
                    )
                    self.assertRaises(ValueError, Roster.read, path)
        for old, new in [
            ("id = 107", "id = 106"),
            ("chats = [106]", "chats = [999]"),
            ("public_access = false", "public_access = true"),
            ("admin = 106", "admin = 999"),
        ]:
            path.write_text(source.replace(old, new), encoding="utf8")
            self.assertRaises(ValueError, Roster.read, path)

    def test_concurrent_profile_scope_and_revocation(self):
        portal = build(self.root, 5)
        self.addCleanup(portal.close)
        tokens = {uid: portal.login(init(uid)) for uid in portal.accounts}
        folders = {portal.current(token).dest.root for token in tokens.values()}
        self.assertEqual(len(folders), len(tokens))

        def check(uid):
            token = tokens[uid]
            peer = 106 if uid != 106 else 107
            portal.request(token, {"action": "profile", "account_id": uid})
            for key in ("account_id", "scope"):
                with self.assertRaises(PermissionError):
                    portal.request(token, {"action": "profile", key: peer})
            if uid != 106:
                for action in ("switch", "payments", "manage"):
                    with self.assertRaises(PermissionError):
                        portal.request(token, {"action": action, "target": peer})
            with self.assertRaises(PermissionError):
                portal.check_scope(portal.current(token), 999)
            return portal.current(token).store.owner

        ids = list(tokens) * 4
        with ThreadPoolExecutor(5) as pool:
            self.assertEqual(list(pool.map(check, ids)), ids)
        for state in (True, False):
            portal.request(
                tokens[106],
                dict(action="manage", op="block", value=state, target=109, request=f"step-{state}"),
            )
            self.assertRaises(PermissionError, portal.current, tokens[109])
            self.assertEqual(portal.current(tokens[110]).store.owner, 110)
        self.assertEqual(portal.current(portal.login(init(109))).store.owner, 109)

    def test_session_replay_after_restart(self):
        first = build(self.root, 2)
        data = init(107)
        try:
            token = first.login(data)
        finally:
            first.close()
        second = build(self.root, 2)
        self.addCleanup(second.close)
        self.assertRaises(PermissionError, second.login, data)
        self.assertRaises(PermissionError, second.current, token)
        self.assertEqual(second.current(second.login(init(107))).store.owner, 107)


class Transfer(unittest.TestCase):
    def setUp(self):
        self.tls = test_download.Download()
        self.addCleanup(self.tls.doCleanups)
        self.tls.setUp()

    def test_logout_clears_cookie_and_server_session(self):
        t = self.tls
        portal = build(t.path, 2)
        self.addCleanup(portal.close)
        with serve(t.d, t.cert, t.key, portal=portal) as http:

            def post(path, body, cookie=""):
                return t.request(
                    http.origin + path,
                    "POST",
                    {"Origin": http.origin, "Cookie": cookie},
                    json.dumps(body),
                )

            response = post("/session", {"initData": init(107)})
            self.assertEqual(response.status, 200)
            raw = response.getheader("Set-Cookie")
            for value in ("__Host-spydor=", "HttpOnly", "Secure", "SameSite=Strict", "Path=/"):
                self.assertIn(value, raw)
            cookie = raw.split(";")[0]
            self.assertNotIn(cookie.encode(), response.read())
            logout = post("/select", {"action": "logout"}, cookie)
            self.assertEqual(logout.status, 200)
            self.assertEqual(post("/select", {"action": "profile"}, cookie).status, 401)
            self.assertIn("Max-Age=0", logout.getheader("Set-Cookie") or "")
            self.assertEqual(logout.getheader("Cache-Control"), "no-store")

    def test_file_unchanged_between_validation_and_open(self):
        t = self.tls
        sample = t.folder / "example.zip"
        sample.write_bytes(b"synthetic A")
        updated = t.folder / "recreated.zip"
        updated.write_bytes(b"synthetic B")
        with serve(t.d, t.cert, t.key):
            url = t.d.issue(t.d.owner, sample)["url"]
            self.assertEqual(t.request(url, "HEAD").status, 200)
            before = t.d.find

            def concurrent_replace(ticket):
                found = before(ticket)
                updated.replace(sample)
                return found

            with patch.object(t.d, "find", side_effect=concurrent_replace):
                response = t.request(url)
            self.assertEqual(response.status, 404)
            self.assertNotIn(b"synthetic", response.read())

    def test_range_privacy_and_owner_type(self):
        t = self.tls
        sample = t.folder / "example.zip"
        sample.write_bytes(b"synthetic")
        with serve(t.d, t.cert, t.key):
            url = t.d.issue(t.d.owner, sample)["url"]
            for requested, code in (("bytes=1-3", 206), ("bytes=25-", 416)):
                response = t.request(url, headers={"Range": requested})
                self.assertEqual(response.status, code)
                self.assertIn("no-store", response.getheader("Cache-Control") or "")
                self.assertEqual(response.getheader("Referrer-Policy"), "no-referrer")
            self.assertRaises(PermissionError, t.d.issue, float(t.d.owner), sample)
