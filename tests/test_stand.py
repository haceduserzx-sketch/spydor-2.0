"""Закрытый запуск без сетевых обращений. Вводы и тестовый сертификат эфемерны."""

import asyncio
import base64
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from test_beta import build, init
from test_client import Wire

from archive_pilot.beta import run, updates
from archive_pilot.gate import Roster
from archive_pilot.history import check_chat
from archive_pilot.stand import Credentials, SetupError, check_origin
from archive_pilot.td import Client, parameters


class Stand(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "stand.private.toml"
        self.path.write_text(
            'bot_token="42:synthetic"\napi_id=700\napi_hash="examplehash"\n'
            '[db_keys]\n"106"="local-synthetic-106"\n"107"="local-synthetic-107"\n'
        )
        self.path.chmod(0o600)
        self.roster = Roster.read("roster.example.toml")
        self.env = {
            "PILOT_API_ID": "504",
            "PILOT_API_HASH": "example-env",
            "SPYDOR_BOT_TOKEN": "55:env",
            "SPYDOR_DB_KEY_106": "environment-synthetic-106",
            "SPYDOR_DB_KEY_107": "environment-synthetic-107",
        }

    def test_env_config_and_hidden_credentials(self):
        owners = self.roster.scopes
        with patch.dict(os.environ, {}, clear=True):
            settings = Credentials.load(owners, self.path)
            self.assertEqual(settings.bot_token, "42:synthetic")
            self.assertNotIn("synthetic", repr(settings))
            self.assertNotIn("examplehash", repr(settings))
            os.environ.update(self.env)
            self.assertEqual(Credentials.load(owners, self.path), Credentials.load(owners))
            from_env = Credentials.load(owners)
            from_env.clear_environment()
            self.assertTrue(set(os.environ).isdisjoint(self.env))
            configs = [
                parameters(
                    self.root / str(uid),
                    api_id=from_env.api_id,
                    api_hash=from_env.api_hash,
                    password=from_env.db_keys[uid],
                )
                for uid in owners
            ]
            self.assertNotEqual(configs[0]["database_directory"], configs[1]["database_directory"])
            self.assertNotEqual(configs[0]["files_directory"], configs[1]["files_directory"])
            self.assertEqual(
                base64.b64decode(configs[1]["database_encryption_key"]).decode(),
                self.env["SPYDOR_DB_KEY_107"],
            )
            self.assertFalse(configs[0]["use_message_database"])
            self.assertFalse(configs[0]["use_secret_chats"])

    def test_secrets_fail_closed_and_fallback(self):
        owners = self.roster.scopes
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SetupError):
                Credentials.load(owners, "stand.example.toml")
            self.path.write_text("malformed=synthetic-token")
            with self.assertRaises(SetupError) as error:
                Credentials.load(owners, self.path)
            self.assertNotIn("synthetic-token", str(error.exception))
            os.environ.update(PILOT_API_ID="42", PILOT_API_HASH="synthetic")
            with patch(
                "archive_pilot.stand.getpass",
                side_effect=["42:synthetic", "one-separate-password", "two-separate-password"],
            ):
                with self.assertRaises(SetupError):
                    Credentials.load(owners)
                settings = Credentials.load(owners, interactive=True)
                self.assertEqual(settings.api_id, 42)
            os.environ.update(self.env)
            os.environ["SPYDOR_DB_KEY_107"] = os.environ["SPYDOR_DB_KEY_106"]
            with self.assertRaises(SetupError):
                Credentials.load(owners)

    def test_noninteractive_login_does_not_expose_qr(self):
        wire = Wire()
        api = Client(wire)
        with self.assertRaises(PermissionError):
            asyncio.run(api.login({}, 42, show_qr=self.fail, secret=self.fail, interactive=False))
        self.assertNotIn("requestQrCodeAuthentication", wire.methods)

    def test_developer_toggle(self):
        self.assertTrue(self.roster.developer_mode)
        sample = Path("roster.example.toml").read_text("utf8")
        path = self.root / "roster.toml"
        for invalid in [
            sample.replace("public_access = false", "public_access = true"),
            sample.replace("developer_mode = true", 'developer_mode = "no"'),
        ]:
            path.write_text(invalid, encoding="utf8")
            with self.assertRaises(ValueError):
                Roster.read(path)
        path.write_text(
            sample.replace("developer_mode = true", "developer_mode = false"), encoding="utf8"
        )
        self.assertFalse(Roster.read(path).developer_mode)
        portal = build(self.root, 2)
        self.addCleanup(portal.close)
        portal.roster = portal.gate.roster = replace(portal.roster, developer_mode=False)
        token = portal.login(init(106))
        self.assertEqual(portal.gate.subject(token, 106), 0)
        with self.assertRaises(PermissionError):
            portal.request(token, {"action": "switch", "target": 107})

    def test_supergroup_revoked(self):
        portal = build(self.root, 2)
        self.addCleanup(portal.close)
        api, store = portal.profiles[107]
        api.supergroup_chats = {8: -10}
        api.denied_chats = set()
        store.choose(-10, since=0)
        accept = updates(portal, 107)
        asyncio.run(accept({"@type": "updateNewMessage", "message": api.chats[-10][1]}))
        self.assertGreater(store.status()["used"], 0)
        asyncio.run(
            accept(
                {
                    "@type": "updateSupergroup",
                    "supergroup": {
                        "id": 8,
                        "status": {"@type": "chatMemberStatusMember"},
                        "usernames": {"active_usernames": []},
                    },
                }
            )
        )
        self.assertIn(-10, api.approved_groups)
        self.assertGreater(store.status()["used"], 0)
        asyncio.run(
            accept(
                {
                    "@type": "updateSupergroup",
                    "supergroup": {
                        "id": 8,
                        "status": {"@type": "chatMemberStatusMember"},
                        "usernames": {"active_usernames": ["published"]},
                    },
                }
            )
        )
        self.assertEqual(api.denied_chats, {-10})
        self.assertNotIn(-10, api.approved_groups)
        self.assertEqual(store.status()["watch"], [])
        self.assertEqual(store.status()["used"], 0)
        with self.assertRaises(PermissionError):
            asyncio.run(check_chat(api, -10, linked=True))

    def test_basic_group_membership_and_revocation(self):
        portal = build(self.root, 2)
        self.addCleanup(portal.close)
        api, store = portal.profiles[107]
        api.basic_group_chats = {8: -10}
        api.denied_chats = set()
        group = {"id": 8, "is_active": True, "status": {"@type": "chatMemberStatusMember"}}
        old = api.call

        async def basic(method, **kw):
            if method == "getBasicGroup":
                self.assertEqual(kw["basic_group_id"], 8)
                return group
            result = await old(method, **kw)
            if method == "getChat" and kw["chat_id"] == -10:
                result["type"] = {"@type": "chatTypeBasicGroup", "basic_group_id": 8}
            return result

        api.call = basic
        token = portal.login(init(107))
        portal.request(token, {"action": "open", "chat": -10})
        file = portal.request(
            token, {"action": "export", "chat": -10, "ids": [1], "format": "html"}
        )["file"]
        key = urlsplit(file["url"]).path
        self.assertIsNotNone(portal.find(token, key))
        store.choose(-10, since=0)
        accept = updates(portal, 107)
        asyncio.run(accept({"@type": "updateNewMessage", "message": api.chats[-10][1]}))
        self.assertGreater(store.status()["used"], 0)
        for status in (
            {},
            {"@type": "chatMemberStatusCreator", "is_member": False},
            {"@type": "chatMemberStatusLeft"},
        ):
            group["status"] = status
            with self.assertRaises(PermissionError):
                asyncio.run(check_chat(api, -10))
        asyncio.run(accept({"@type": "updateBasicGroup", "basic_group": group}))
        self.assertIn(-10, api.denied_chats)
        self.assertFalse(store.status()["watch"])
        self.assertIsNone(portal.find(token, key))
        self.assertFalse(portal.request(token, {"action": "deliveries"})["items"])
        self.assertIn(-10, portal.profiles[106][0].approved_groups)

    def test_basic_group_inactive(self):
        portal = build(self.root, 2)
        self.addCleanup(portal.close)
        api, _ = portal.profiles[107]
        api.basic_group_chats = {8: -10}
        api.denied_chats = set()
        group = {"id": 8, "is_active": False, "status": {"@type": "chatMemberStatusMember"}}
        asyncio.run(updates(portal, 107)({"@type": "updateBasicGroup", "basic_group": group}))
        self.assertIn(-10, api.denied_chats)

    def test_retention_approval(self):
        sample = Path("roster.example.toml").read_text("utf8")
        self.assertEqual(self.roster.retained_chats[106], ())
        path = self.root / "roster.toml"
        unilateral = sample.replace("retained_chats = []", "retained_chats = [107]", 1)
        for invalid in [
            unilateral,
            unilateral.replace("[107]", "[-12]", 1),
            sample.replace("retained_chats = []", "retained_chats = [-12]"),
        ]:
            path.write_text(invalid, encoding="utf8")
            with self.assertRaises(ValueError):
                Roster.read(path)
        path.write_text(
            unilateral.replace("retained_chats = []", "retained_chats = [106]"), encoding="utf8"
        )
        self.assertEqual(Roster.read(path).retained_chats, {106: (107,), 107: (106,)})

    def test_channel_cache_isolation(self):
        calls = []

        async def channel(method, **kw):
            calls.append(method)
            if method == "getChat":
                return {
                    "id": -10,
                    "type": {
                        "@type": "chatTypeSupergroup",
                        "supergroup_id": 10,
                        "is_channel": True,
                    },
                    "has_protected_content": False,
                    "message_auto_delete_time": 0,
                }
            if method == "getSupergroup":
                return {"id": 10, "status": {"@type": "chatMemberStatusMember"}, "usernames": {}}
            if method == "getChatSponsoredMessages":
                return {"messages": [] if calls.count(method) == 1 else [{"message_id": 12}]}
            self.fail(method)

        first = SimpleNamespace(approved_groups={-10}, call=channel)
        second = SimpleNamespace(approved_groups={-10}, call=channel)
        with patch("archive_pilot.history.time") as clock:
            clock.monotonic.return_value = 5
            asyncio.run(check_chat(first, -10))
            clock.monotonic.return_value = 304
            asyncio.run(check_chat(first, -10))
            with self.assertRaises(PermissionError):
                asyncio.run(check_chat(second, -10))
            clock.monotonic.return_value = 305
            with self.assertRaises(PermissionError):
                asyncio.run(check_chat(first, -10))
            with self.assertRaises(PermissionError):
                asyncio.run(check_chat(first, -10))
        self.assertEqual(calls.count("getChatSponsoredMessages"), 3)
        self.assertEqual(calls.count("getSupergroup"), 5)

    def test_expired_content_revokes_zip(self):
        portal = build(self.root, 2)
        self.addCleanup(portal.close)
        token = portal.login(init(107))
        portal.request(token, {"action": "open", "chat": 106})
        portal.request(token, {"action": "export", "chat": 106, "ids": [1], "format": "html"})
        self.assertTrue(portal.request(token, {"action": "deliveries"})["items"])
        asyncio.run(
            updates(portal, 107)(
                {
                    "@type": "updateMessageContent",
                    "chat_id": 106,
                    "message_id": 1,
                    "new_content": {"@type": "messageExpiredPhoto"},
                }
            )
        )
        self.assertFalse(portal.request(token, {"action": "deliveries"})["items"])

    def test_exact_origin(self):
        check_origin("https://127.0.0.1:8443")
        check_origin("https://beta.example.org")
        for value in [
            "http://beta.example.org",
            "https://@beta.example.org",
            "https://beta.example.org/",
            "https://beta.example.org?#",
            "https://bad host",
            "https://bad:65536",
            "https://bad:443",
            "https://bad%2fother",
            "https://name:secret@beta.example.org",
            "https://beta.example.org\n",
        ]:
            with self.subTest(value=value), self.assertRaises(SetupError):
                check_origin(value)

    def test_offline_tls_preflight(self):
        openssl = shutil.which("openssl") or Path(r"C:\Program Files\Git\usr\bin\openssl.exe")
        if not Path(openssl).is_file():
            self.skipTest("Нужен локальный OpenSSL")
        cert = self.root / "cert.pem"
        key = self.root / "key.pem"
        args = SimpleNamespace(
            roster="roster.example.toml",
            config="pilot.toml",
            check=False,
            origin="https://beta.example.org",
            port=8443,
            cert=cert,
            key=key,
            check_stand=True,
            private=self.path,
        )
        for host in ("wrong.example.org", "localhost"):
            subprocess.run(
                [
                    str(openssl),
                    "req",
                    "-x509",
                    "-nodes",
                    "-newkey",
                    "rsa:2048",
                    "-days",
                    "1",
                    "-subj",
                    "/CN=localhost",
                    "-addext",
                    "subjectAltName=DNS:" + host,
                    "-keyout",
                    key,
                    "-out",
                    cert,
                ],
                check=True,
                capture_output=True,
            )
            out = io.StringIO()
            with (
                patch.dict(os.environ, {}, clear=True),
                patch("archive_pilot.beta.home", return_value=self.root),
                patch("archive_pilot.beta.Native", side_effect=AssertionError),
                patch("archive_pilot.beta.serve", side_effect=AssertionError),
                redirect_stdout(out),
            ):
                if host != "localhost":
                    with self.assertRaises(SetupError):
                        asyncio.run(run(args))
                else:
                    asyncio.run(run(args))
                    self.assertIn("Профилей 2", out.getvalue())
                    self.assertIn("127.0.0.1:8443", out.getvalue())
                    self.assertNotIn("synthetic", out.getvalue())
                    self.assertNotIn("examplehash", out.getvalue())
                    self.assertFalse((self.root / "closed-beta").exists())
