import asyncio
import copy
import hashlib
import subprocess
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from test_beta import build, init

from archive_pilot.capture import capture
from archive_pilot.errors import ApiError

URL = "https://t.me/c/10/2"


class Library(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.portal = build(Path(tmp.name), 2)
        self.addCleanup(self.portal.close)
        self.owner = self.portal.login(init(107))
        self.admin = self.portal.login(init(106))
        self.api, self.store = self.portal.profiles[107]
        self.raw = copy.deepcopy(self.api.chats[107][2])
        self.raw.update(
            chat_id=-10,
            sender_id={"@type": "messageSenderChat", "chat_id": -10},
            is_channel_post=True,
        )
        self.api.chats[-10][2] = self.raw
        self.method = self.api.call
        self.api.call = self.channel
        self.member = True
        self.downloads = 0
        self.protected = False
        self.after_download = None
        self.linkchat = -10
        self.call("open")

    async def channel(self, method, **kw):
        if method == "getChat" and kw["chat_id"] == -10:
            chat = await self.method(method, **kw)
            chat["type"].update(is_channel=True, supergroup_id=10)
            return chat
        if method == "getSupergroup":
            return {"id": 10, "status": {"@type": "chatMemberStatusMember"}}
        if method == "getChatSponsoredMessages":
            return {"messages": []}
        if method == "getChatMember":
            self.assertEqual(kw["member_id"]["user_id"], 107)
            return dict(
                member_id=kw["member_id"],
                status={
                    "@type": "chatMemberStatusMember" if self.member else "chatMemberStatusLeft"
                },
            )
        if method == "getMessageLinkInfo":
            self.assertTrue(kw["url"].startswith(URL))
            return dict(chat_id=self.linkchat, message=self.raw)
        if method == "getMessageProperties":
            return dict(can_be_saved=not self.protected, can_be_forwarded=True)
        result = await self.method(method, **kw)
        if method == "downloadFile":
            self.downloads += 1
            if self.after_download:
                self.after_download()
        return result

    def call(self, action, **kw):
        return self.portal.request(self.owner, dict(action=action, chat=-10, **kw))

    def test_channel_cache_quota_and_expiry(self):
        data = self.api.files[1]
        self.store.plan = replace(self.store.plan, base=len(data))
        ticket = self.call("link_media", url=URL)
        self.assertEqual(ticket["source"], "cache")
        self.assertEqual(ticket["size"], len(data))
        self.assertEqual(ticket["sha256"], hashlib.sha256(data).hexdigest())
        key = urlsplit(ticket["file"]["url"]).path
        self.assertIsNone(self.portal.find(self.admin, key))
        result = self.portal.find(self.owner, key)
        self.assertEqual(result[0].read_bytes(), data)
        second = self.call("link_media", url=URL + "?single")
        self.assertEqual(ticket["sha256"], second["sha256"])
        self.assertEqual(self.downloads, 1)
        self.assertEqual(self.store.status()["used"], 0)
        with self.store.tx() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM assets").fetchone()[0], 0)
        self.raw["content"]["video"] = {
            "video": dict(id=2, size=5, local={"can_be_downloaded": True})
        }
        self.api.files[2] = b"video"
        with self.assertRaises(ApiError):
            self.call("link_media", url=URL, live=True)
        self.assertEqual(self.downloads, 1)
        with patch("time.monotonic", return_value=time.monotonic() + 301):
            self.assertIsNone(self.portal.find(self.owner, key))
            self.portal.sweep()
        self.assertFalse(result[0].exists())
        live = self.call("link_media", url=URL, live=True)
        self.assertEqual(live["size"], 5)
        self.assertTrue(live["live_available"])

    def test_link_permissions_and_reserve(self):
        for url in ("http://t.me/c/10/2", "https://t.me.evil/c/10/2", "https://t.me/+invite"):
            with self.assertRaises(ApiError):
                self.call("link_media", url=url)
        self.member = False
        with self.assertRaises(ApiError):
            self.call("link_media", url=URL)
        self.member = True
        self.linkchat = 106
        with self.assertRaises((ApiError, PermissionError)):
            self.call("link_media", url=URL)
        self.linkchat = -10
        self.protected = True
        with self.assertRaises(ApiError):
            self.call("link_media", url=URL)
        self.protected = False
        self.raw["self_destruct_type"] = {"@type": "messageSelfDestructTypeImmediately"}
        with self.assertRaises((ApiError, PermissionError)):
            self.call("link_media", url=URL)
        del self.raw["self_destruct_type"]
        with patch("shutil.disk_usage") as disk:
            disk.return_value.free = 3_250_000_000
            with self.assertRaises((OSError, ApiError)):
                self.call("link_media", url=URL)
        self.assertEqual(self.downloads, 0)

    def test_access_lost_while_downloading(self):
        self.after_download = lambda: setattr(self, "member", False)
        with self.assertRaises(ApiError):
            self.call("link_media", url=URL)
        self.assertEqual(self.downloads, 1)
        self.assertFalse(list(self.portal.root.rglob("link-*")))
        self.assertFalse(list(self.portal.root.rglob("spydor-stage-*")))
        self.assertFalse(list((self.store.root / "cache").glob("*")))
        self.assertFalse(self.portal.current(self.owner).delivery.tickets)

    def test_interrupted_by_deletion_despite_stale_message(self):
        previous = self.api.call

        async def change(method, **kw):
            result = await previous(method, **kw)
            if method == "downloadFile":
                await self.api.handler(
                    {
                        "@type": "updateDeleteMessages",
                        "chat_id": -10,
                        "message_ids": [2],
                        "from_cache": False,
                        "is_permanent": True,
                    }
                )
            return result

        self.api.call = change
        original_handler = self.api.handler
        with self.assertRaises(ApiError) as err:
            self.call("link_media", url=URL)
        self.assertEqual(err.exception.code, "media_changed")
        self.assertIs(self.api.handler, original_handler)
        self.assertFalse(self.portal.current(self.owner).delivery.tickets)

    def test_local_voice_preview_and_retained_copy(self):
        import imageio_ffmpeg

        voice = self.store.root / "sine.ogg"
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=300:duration=0.1",
                "-c:a",
                "libopus",
                str(voice),
            ],
            check=True,
        )
        self.api.files[2] = voice.read_bytes()
        self.raw["content"] = {
            "@type": "messageVoiceNote",
            "voice_note": {
                "voice": dict(id=2, size=voice.stat().st_size, local={"can_be_downloaded": True})
            },
        }
        self.store.retained_chats = frozenset({-10})
        self.store.choose(-10, since=0)
        self.call("history")
        self.assertTrue(asyncio.run(capture(self.portal, 107)))
        result = self.call("local_media", mid=2, preview=True)
        self.assertEqual(result["preview_status"], "converted")
        self.assertTrue(result["preview"]["file_name"].endswith(".m4a"))
        self.assertTrue(result["file"]["file_name"].endswith(".ogg"))
        self.assertEqual(len(list(self.store.media.iterdir())), 1)
        self.store.apply(
            {
                "@type": "updateDeleteMessages",
                "chat_id": -10,
                "message_ids": [2],
                "from_cache": False,
                "is_permanent": True,
            }
        )
        del self.api.chats[-10][2]
        self.assertIn(
            2, [r["id"] for r in self.call("history", archive=True)["rows"] if r.get("retained")]
        )
        saved = self.call("local_media", mid=2)
        self.assertTrue(saved["retained"])
        self.assertEqual(result["sha256"], saved["sha256"])
        self.assertEqual(self.downloads, 1)
        self.store.apply(
            {"@type": "updateMessageEphemeralContent", "chat_id": -10, "message_id": 2}
        )
        self.assertFalse(list(self.store.media.iterdir()))

    def test_local_media_hash_and_scope(self):
        with self.assertRaises(ApiError):
            self.call("local_media", mid=2)
        self.store.choose(-10, since=0)
        self.call("history")
        self.assertTrue(asyncio.run(capture(self.portal, 107)))
        asset = next(self.store.media.iterdir())
        self.raw["content"]["photo"]["sizes"][0]["photo"]["local"]["can_be_downloaded"] = False
        ticket = self.call("local_media", mid=2)
        self.assertEqual(ticket["source"], "archive")
        self.assertEqual(self.call("link_media", url=URL)["source"], "archive")
        self.assertEqual(self.downloads, 1)
        key = urlsplit(ticket["file"]["url"]).path
        self.assertIsNone(self.portal.find(self.admin, key))
        self.assertEqual(self.portal.find(self.owner, key)[0], asset)
        self.assertEqual(asset.stat().st_nlink, 1)
        self.portal.request(self.owner, dict(action="open", chat=106))
        with self.assertRaises(ApiError):
            self.call("local_media", mid=2)
        self.assertTrue(self.call("inspect", mid=2)["local"])
        self.assertEqual(self.call("local_media", mid=2)["sha256"], ticket["sha256"])
        self.portal.request(self.admin, dict(action="switch", target=107))
        self.portal.request(self.admin, dict(action="open", chat=-10))
        read = self.portal.request(self.admin, dict(action="local_media", chat=-10, mid=2))
        self.assertEqual(read["sha256"], ticket["sha256"])
        with self.assertRaises((ApiError, PermissionError)):
            self.portal.request(self.admin, dict(action="link_media", chat=-10, url=URL))
        self.protected = True
        with self.assertRaises(ApiError):
            self.call("local_media", mid=2)
        self.assertIsNone(self.portal.find(self.owner, key))
        self.protected = False
        asset.write_bytes(b"x" * asset.stat().st_size)
        with self.assertRaises(ApiError):
            self.call("local_media", mid=2)
        self.assertIsNone(self.portal.find(self.owner, key))
