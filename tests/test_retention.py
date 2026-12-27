import asyncio
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from test_beta import build, init
from test_media import Files

from archive_pilot.beta import updates
from archive_pilot.capture import capture
from archive_pilot.demo import sample
from archive_pilot.export import snapshot
from archive_pilot.history import check_chat
from archive_pilot.local import scratch


class BetaStorage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.start()

    def start(self):
        self.h = build(self.root, 2)
        self.addCleanup(self.h.close)
        self.token = self.h.login(init(107))
        self.admin = self.h.login(init(106))
        self.api, self.db = self.h.profiles[107]
        self.vault = self.h.vaults[107]

    def call(self, action, chat=106, **params):
        return self.h.request(self.token, dict(action=action, chat=chat, **params))

    def event(self, raw, kind="updateNewMessage"):
        asyncio.run(updates(self.h, 107)({"@type": kind, "message": raw}))

    def capture(self):
        return asyncio.run(capture(self.h, 107))

    def test_channels_groups_start_and_stop(self):
        old = self.api.call
        public = False

        async def channel(method, **kw):
            if method == "getSupergroup":
                return {
                    "id": 10,
                    "status": {"@type": "chatMemberStatusMember"},
                    "usernames": {"active_usernames": ["test"] if public else []},
                }
            if method == "getChatSponsoredMessages":
                return {"messages": []}
            value = await old(method, **kw)
            if method == "getChat" and kw["chat_id"] == -10:
                value["type"]["is_channel"] = True
                value["type"]["supergroup_id"] = 10
            return value

        self.api.call = channel
        self.call("open", chat=-10)
        self.call("watch", chat=-10, enabled=True)
        since = self.db.status()["watch"][0]["since"]
        post = dict(
            sample(-10, 6, "пост"),
            is_channel_post=True,
            date=since - 1,
            sender_id={"@type": "messageSenderChat", "chat_id": -10},
        )
        self.event(post)
        self.event(dict(post, date=since, self_destruct_in=10))
        self.event(dict(post, date=since, has_protected_content=True))
        self.event(dict(post, date=since, chat_id=-99))
        self.assertEqual(self.db.status()["used"], 0)
        self.event(dict(post, date=since))
        before = self.db.status()["used"]
        self.assertGreater(before, 0)
        self.call("watch", chat=-10, enabled=False)
        self.event(dict(post, id=7, date=since + 30))
        self.assertEqual(self.db.status()["used"], before)
        public = True
        with self.assertRaises(PermissionError):
            asyncio.run(check_chat(self.api, -10))
        self.api.approved_groups = set()
        with self.assertRaises(PermissionError):
            asyncio.run(check_chat(self.api, -10))
        self.api.call = old
        self.api.approved_groups = {-10}
        self.db.choose(-10, since=since)
        self.event(dict(sample(-10, 10, "группа"), date=since), "updateMessageSendSucceeded")
        self.assertGreater(self.db.status()["used"], before)

    def test_all_media_snapshot_and_clean(self):
        api = Files(self.db.root)
        self.h.profiles[107] = (api, self.db)
        self.db.choose(106, since=0)
        api.messages[7]["content"]["video"] = api.messages[1]["content"]["video"]
        api.messages[9] = dict(
            sample(106, 9, ""),
            content={
                "@type": "messageAudio",
                "audio": {
                    "file_name": "track.mp3",
                    "audio": dict(id=9, size=64, local={"can_be_downloaded": True}),
                },
            },
        )
        for raw in api.messages.values():
            self.event(raw)
            self.event(raw)
        for _ in api.messages:
            self.capture()
        q = self.call("profile")
        self.assertEqual(q["pending_media"], 1)
        self.assertEqual(q["media_bytes"], 9 * 64)
        self.assertEqual(q["used"], q["message_bytes"] + 9 * 64)
        self.assertEqual(q["disk"]["media_bytes"], 9 * 64)
        self.assertFalse(list(self.db.root.glob("spydor-stage-*")))
        s = self.call("snapshot")
        path = self.vault.path(s["name"])
        with ZipFile(path) as z:
            media = [k for k in z.namelist() if k.startswith("media/")]
            self.assertCountEqual([z.read(k)[0] for k in media], [1, 2, 3, 4, 5, 6, 7, 1, 9])
            self.assertEqual(
                {Path(k).suffix for k in media},
                {".mp4", ".ogg", ".pdf", ".gif", ".webm", ".jpg", ".mp3"},
            )
            html = z.read("part-00001.html").decode()
            for k in media:
                self.assertIn(k, html)
        self.assertEqual(s["missing"], 1)
        self.assertEqual(path.stat().st_nlink, 1)
        self.assertEqual(self.db.disk()["zip_bytes"], path.stat().st_size)
        with self.assertRaises(ValueError):
            self.call("clean", name=s["name"], digest="0" * 64)
        self.assertEqual(self.db.status()["media_bytes"], 9 * 64)
        r = self.call("clean", name=s["name"], digest=s["sha256"])
        self.assertEqual(r["media_reclaimed"], 9 * 64)
        self.assertEqual(self.db.status()["used"], 0)
        self.assertTrue(path.exists())
        expires = self.call("deliveries")["items"][0]["expires"]
        with patch("time.time", return_value=expires):
            self.h.sweep()
        self.assertFalse(path.exists())
        periods = self.call("archives", start="2026-01-01", end="2026-01-01")
        self.assertFalse(periods["copies"][s["name"]]["available"])

    def test_quota_retry_reserve_and_restriction(self):
        self.db.choose(107, since=0)
        raw = self.api.chats[107][2]
        self.event(raw)
        size = len(self.api.files[1])
        used = self.db.status()["message_bytes"]
        self.db.plan = replace(self.db.plan, base=used + size - 1)
        self.assertFalse(self.capture())
        self.assertTrue(self.db.status()["blocked"])
        self.assertEqual(self.db.status()["media_bytes"], 0)
        self.db.plan = replace(self.db.plan, base=used + size)

        def retry():
            with self.db.tx() as db:
                db.execute("UPDATE pending_media SET retry=0")
            return self.capture()

        with patch("shutil.disk_usage") as disk:
            disk.return_value.free = 3_250_000_000
            with self.assertRaises(OSError):
                retry()
        self.assertEqual(self.db.status()["used"], used)
        self.assertTrue(retry())
        self.event(raw)
        self.assertFalse(self.capture())
        self.assertEqual(self.db.status()["used"], used + size)
        asyncio.run(
            updates(self.h, 107)(
                {"@type": "updateMessageEphemeralContent", "chat_id": 107, "message_id": 2}
            )
        )
        self.assertEqual(self.db.status()["used"], 0)
        self.assertEqual(list(self.db.media.iterdir()), [])

    def test_capture_restart_and_corruption(self):
        self.db.choose(107, since=0)
        self.event(self.api.chats[107][2])
        self.h.close()
        self.start()
        self.assertTrue(self.capture())
        file = next(self.db.media.iterdir())
        data = file.read_bytes()
        file.write_bytes(b"x" * len(data))
        with self.assertRaises(ValueError):
            self.call("snapshot")
        self.assertEqual(self.call("deliveries")["items"], [])
        self.assertEqual(self.db.disk()["zip_bytes"], 0)
        self.assertEqual(self.db.status()["media_bytes"], len(data))
        file.write_bytes(data)
        name = snapshot(self.db, self.vault, True)
        path = self.vault.path(name)
        entry = self.call("deliveries")["items"][0]
        self.assertIsNone(entry["expires"])
        path.write_bytes(b"damaged")
        for op in ("clean", "receive"):
            with self.assertRaises(ValueError):
                self.call(op, name=name, digest=entry["digest"])
        self.assertTrue(file.exists())
        self.assertIsNone(self.call("deliveries")["items"][0]["expires"])

    def test_interrupted_pair_preserves_unknown_files(self):
        unknown = self.db.media / ("f" * 32 + ".jpg")
        unknown.write_bytes(b"untouched")
        raw = self.api.chats[107][2]
        raw["content"]["video"] = {"video": raw["content"]["photo"]["sizes"][0]["photo"]}
        self.db.choose(107, since=0)
        self.event(raw)
        import os

        move = os.replace

        def fail_second(source, target):
            if target.suffix == ".mp4":
                raise OSError("interrupted")
            return move(source, target)

        with (
            patch("archive_pilot.capture.os.replace", side_effect=fail_second),
            self.assertRaises(OSError),
        ):
            self.capture()
        self.assertEqual(self.db.status()["media_bytes"], 0)
        self.assertEqual(len(list(self.db.media.iterdir())), 2)
        self.h.close()
        self.start()
        self.assertEqual(list(self.db.media.iterdir()), [unknown])
        self.assertEqual(self.db.status()["pending_media"], 1)

    def test_one_off_interrupt_restart_confirm_and_expire(self):
        self.call("open", chat=107)
        file = self.call("export", chat=107, ids=[2], format="both")["file"]
        name = file["file_name"]
        url = urlsplit(file["url"]).path
        self.assertIsNone(self.h.find(self.admin, url))
        path = self.h.find(self.token, url)[0]
        with path.open("rb") as stream:
            self.assertEqual(stream.read(2), b"PK")
        with scratch(self.db.root, "stage") as tmp:
            (Path(tmp) / "active").write_bytes(b"x" * 100)
            self.assertGreaterEqual(self.call("profile")["disk"]["temporary_bytes"], 100)
        self.assertEqual(self.db.status()["used"], 0)
        with self.db.tx() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)
        self.call("logout")
        with patch("time.time", return_value=time.time() + 9 * 86400):
            self.h.sweep()
        self.assertTrue(path.exists())
        self.h.close()
        self.start()
        item = self.call("deliveries")["items"][0]
        self.assertIsNone(item["expires"])
        with self.assertRaises(PermissionError):
            self.h.request(self.admin, dict(action="redownload", name=name))
        with self.assertRaises(ValueError):
            self.call("receive", name=name, digest="0" * 64)
        self.assertIsNone(self.call("deliveries")["items"][0]["expires"])
        self.assertTrue(self.call("redownload", name=name)["file"])
        t = time.time()

        def confirm():
            return self.call("receive", name=name, digest=item["digest"])["expires"]

        with patch("time.time", return_value=t):
            self.assertEqual(confirm(), t + 86400)
        with patch("time.time", return_value=t + 86399):
            self.assertEqual(confirm(), t + 86400)
            self.h.sweep()
            self.assertTrue(path.exists())
        with patch("time.time", return_value=t + 86400):
            with patch.object(Path, "unlink", side_effect=PermissionError):
                self.h.sweep()
            self.assertTrue(path.exists())
            with self.assertRaises(PermissionError):
                self.call("redownload", name=name)
            self.h.sweep()
            self.h.sweep()
        self.assertFalse(path.exists())
        with self.db.tx() as db:
            receipt = dict(db.execute("SELECT * FROM deliveries").fetchone())
            self.assertEqual(receipt["scope"], "[]")
            self.assertEqual(receipt["removed"], t + 86400)

    def test_block_and_protection_revoke_zip(self):
        self.call("open")
        file = self.call("export", ids=[1], format="html")["file"]
        url = urlsplit(file["url"]).path
        self.h.request(
            self.admin, dict(action="manage", target=107, op="block", value=True, request="b")
        )
        self.assertIsNone(self.h.find(self.token, url))
        self.h.request(
            self.admin, dict(action="manage", target=107, op="block", value=False, request="u")
        )
        self.token = self.h.login(init(107))
        self.assertTrue(self.call("redownload", name=file["file_name"]))
        asyncio.run(
            updates(self.h, 107)(
                {
                    "@type": "updateChatHasProtectedContent",
                    "chat_id": 106,
                    "has_protected_content": True,
                }
            )
        )
        with self.assertRaises(PermissionError):
            self.call("redownload", name=file["file_name"])
        self.assertEqual(self.call("deliveries")["items"], [])

    def test_existing_receipts_without_confirm_time(self):
        from archive_pilot.storage import Directory

        self.db.choose(106, since=0)
        self.event(sample(106, 14, "тест"))
        name = snapshot(self.db, Directory(self.db.vault, self.db.plan))
        self.h.close()
        self.start()
        item = self.call("deliveries")["items"][0]
        self.assertIsNone(item["expires"])
        self.assertEqual(self.call("redownload", name=name)["file"]["file_name"], name)
        self.assertTrue(self.call("receive", name=name, digest=item["digest"])["expires"])
        self.assertGreater(self.db.status()["used"], 0)
