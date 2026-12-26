import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

from archive_pilot.config import Plan
from archive_pilot.demo import Fixture, sample
from archive_pilot.export import one_off
from archive_pilot.media import resolve_link
from archive_pilot.storage import Directory
from archive_pilot.store import Store


class Files(Fixture):
    def __init__(self, root):
        super().__init__(106)
        self.cache = root / "cache"
        self.cache.mkdir()
        self.downloads = []
        self.block = set()
        self.linked = False
        self.fail = False
        self.messages = {}
        for mid, (kind, key, sub, name) in enumerate(
            [
                ("Video", "video", "video", "test.mp4"),
                ("VideoNote", "video_note", "video", ""),
                ("VoiceNote", "voice_note", "voice", ""),
                ("Document", "document", "document", "../a.pdf"),
                ("Animation", "animation", "animation", "x.gif"),
                ("Sticker", "sticker", "sticker", ""),
                ("Photo", "photo", "sizes", ""),
                ("Document", "document", "document", "bad.exe"),
            ],
            1,
        ):
            file = dict(id=mid, size=64, local={"can_be_downloaded": mid != 8})
            item = {sub: file, "file_name": name, "format": {"@type": "stickerFormatWebm"}}
            if kind == "Photo":
                item = {
                    "sizes": [
                        dict(width=10, height=10, photo={"id": 111}),
                        dict(width=20, height=40, photo=file),
                    ]
                }
            m = sample(self.cid, mid, "")
            m["content"] = {"@type": "message" + kind, key: item}
            self.messages[mid] = m

    async def call(self, method, **params):
        if method == "getChat" and self.linked:
            return dict(await super().call(method, **params), type={"@type": "chatTypeSupergroup"})
        if method == "getMessageLinkInfo":
            return dict(message=self.messages[1], chat_id=self.cid)
        if method == "getMessage":
            return self.messages[params["message_id"]]
        if method == "getMessageProperties" and params["message_id"] in self.block:
            return dict(can_be_forwarded=False, can_be_saved=True)
        if method in ("downloadFile", "deleteFile", "cancelDownloadFile"):
            fid = params["file_id"]
            path = self.cache / str(fid)
            if method == "downloadFile":
                self.downloads.append(fid)
                path.write_bytes(bytes([fid]) * 64)
                if self.fail:
                    raise TimeoutError()
                return dict(id=fid, local=dict(path=str(path), is_downloading_completed=True))
            if method == "deleteFile":
                path.unlink()
            return {}
        return await super().call(method, **params)


class Media(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        plan = replace(Plan.load("pilot.toml"), part=3)
        self.store = Store(base / "store", 42, plan)
        self.dest = Directory(base / "out", plan)
        self.api = Files(self.store.root)

    async def export(self, ids, mode="both", **kw):
        return await one_off(self.api, self.store, self.dest, 106, ids=ids, mode=mode, **kw)

    async def test_originals_and_order(self):
        initial = self.store.path.read_bytes()
        result = await self.export([8, 3, 1, 7, 3, 4, 5, 6, 2])
        self.assertEqual(self.api.downloads, list(range(1, 8)))
        self.assertEqual(result["missing"], {"8": "unavailable"})
        self.assertEqual(result["media_bytes"], 448)
        self.assertFalse(list(self.api.cache.iterdir()))
        self.assertFalse(list(self.store.root.rglob("staging.sqlite")))
        self.assertEqual(self.store.path.read_bytes(), initial)
        self.assertIsNone(self.store.history_job())
        with ZipFile(self.dest.path(result["name"])) as z:
            self.assertEqual(json.loads(z.read("manifest.json"))["missing"], result["missing"])
            html = "".join(z.read(f"part-{i:05d}.html").decode() for i in range(1, 4))
            self.assertEqual(re.findall('id="msg-([0-9]+)"', html), list("12345678"))
            self.assertIn("файл недоступен", html)
            for mid, ext in enumerate(["mp4", "mp4", "ogg", "pdf", "gif", "webm", "jpg"], 1):
                asset = f"media/{mid}.{ext}"
                self.assertEqual(z.read(asset), bytes([mid]) * 64)
                self.assertIn(asset, html, msg=asset)

    async def test_link(self):
        api = self.api
        api.linked = True
        api.messages[1]["sender_id"] = {"@type": "messageSenderChat", "chat_id": 106}
        url = "https://t.me/c/12/34"
        with self.assertRaises(PermissionError):
            await resolve_link(api, 999, url)
        with self.assertRaises(ValueError):
            await resolve_link(api, 106, "https://t.me.example/c/12/34")
        with self.assertRaises(PermissionError):
            await self.export([1])
        mid = await resolve_link(api, 106, url)
        result = await self.export([mid], "media", linked=True)
        with ZipFile(self.dest.path(result["name"])) as z:
            self.assertFalse(any(x.startswith("part-") for x in z.namelist()))
            self.assertEqual(z.read("media/1.mp4"), bytes([1]) * 64)

    async def test_denied(self):
        self.api.messages[1]["content"]["is_secret"] = True
        self.api.messages[2]["can_be_saved"] = False
        self.api.block.add(3)
        with self.assertRaises(PermissionError):
            await self.export([1, 2, 3])
        self.assertFalse(self.api.downloads)
        self.assertFalse(list(self.dest.root.iterdir()))
        self.assertEqual(self.store.status()["used"], 0)

    async def test_interrupt_and_retry(self):
        self.api.fail = True
        with self.assertRaises(TimeoutError):
            await self.export([3])
        self.assertFalse(list(self.api.cache.iterdir()))
        self.assertFalse(list(self.store.root.rglob("staging.sqlite")))
        job = self.store.history_job()
        self.assertEqual(job["ids"], [3])
        self.api.fail = False
        result = await self.export(job["ids"], job["mode"])
        self.assertEqual(result["media_bytes"], 64)
        self.assertIsNone(self.store.history_job())

    async def test_legacy_formats(self):
        m = self.api.messages

        def file(fid):
            return dict(id=fid, size=64, local={"can_be_downloaded": True})

        m[7]["content"]["video"] = {"video": file(9), "file_name": "clip.mov"}
        m[8]["content"] = {
            "@type": "messageAudio",
            "audio": {"audio": file(10), "file_name": "test.mp3"},
        }
        for ext, fmt in [("tgs", "Tgs"), ("webp", "Webp")]:
            m[6]["content"]["sticker"]["format"] = {"@type": "stickerFormat" + fmt}
            m[6]["content"]["sticker"]["thumbnail"] = {
                "format": {"@type": "thumbnailFormatWebp"},
                "file": file(11),
            }
            result = await self.export([6, 7, 8])
            with ZipFile(self.dest.path(result["name"])) as z:
                for asset, fid in [(f"6.{ext}", 6), ("7.jpg", 7), ("7-live.mov", 9), ("8.mp3", 10)]:
                    self.assertEqual(z.read("media/" + asset), bytes([fid]) * 64)
                self.assertIn(b"media/7-live.mov", z.read("part-00001.html"))
                if ext == "tgs":
                    self.assertEqual(z.read("thumbs/6.webp"), bytes([11]) * 64)
                    self.assertIn(b"thumbs/6.webp", z.read("part-00001.html"))
        self.api.downloads.clear()
        m[8]["content"]["caption"] = {"text": "Подпись"}
        result = await self.export([8], "txt")
        with ZipFile(self.dest.path(result["name"])) as z:
            self.assertIn("<audio> Подпись", z.read("part-00001.txt").decode())
        self.assertFalse(self.api.downloads)

    async def test_disappearing_never_downloaded(self):
        for i, field in enumerate(
            [
                {"self_destruct_type": {"@type": "messageSelfDestructTypeImmediately"}},
                {"self_destruct_in": 5},
                {"ephemeral_content": {}},
                {"ephemeral_message_id": 123},
                {
                    "self_destruct_type": {
                        "@type": "messageSelfDestructTypeTimer",
                        "self_destruct_time": 20,
                    }
                },
                {"auto_delete_in": 10},
            ],
            1,
        ):
            self.api.messages[i].update(field)
        self.api.messages[7]["content"]["is_secret"] = True
        for mode in ["both", "html", "txt", "media"]:
            with self.assertRaises(PermissionError):
                await self.export(list(range(1, 8)), mode)
        self.assertEqual(self.api.downloads, [])
        self.assertEqual(list(self.dest.root.iterdir()), [])
