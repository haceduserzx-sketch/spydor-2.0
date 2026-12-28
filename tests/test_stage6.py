"""Регрессии визуальной части этапа 6. Ни Telegram, ни микрофон не нужны."""

import json
import re
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

import imageio_ffmpeg

from archive_pilot.config import Plan
from archive_pilot.convert import voice_recording
from archive_pilot.demo import Fixture, sample
from archive_pilot.export import one_off, view
from archive_pilot.legacy_html import build_html_export
from archive_pilot.messenger import outgoing
from archive_pilot.storage import Directory
from archive_pilot.store import Store


def row(mid, kind="messageText", text="", **values):
    message = (
        dict(mid=mid, sender=107, sent=1_800_000_000 + mid, kind=kind, text=text, outgoing=False)
        | values
    )
    return view([json.dumps(message)])


class StageSix(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = replace(Plan.load("pilot.toml"), reserve=1, shared_margin=0)

    async def test_standalone_parts_and_reply_out_of_range(self):
        class Dialog(Fixture):
            async def call(self, method, **params):
                result = await super().call(method, **params)
                if method == "getChat":
                    result["title"] = 'Команда <1> & "2"'
                return result

        plan = replace(self.plan, part=2)
        store = Store(self.root / "profile", 106, plan)
        directory = Directory(self.root / "out", plan)
        api = Dialog(107)
        api.data[0] = [sample(107, i, f"Сообщение {i}", i % 2 == 0) for i in [4, 3, 2, 1]]
        api.data[0][1]["reply_to"] = {"message_id": 2}
        api.data[0][2]["reply_to"] = {"message_id": 1}
        result = await one_off(api, store, directory, 107, ids=[2, 3, 1, 1])
        self.assertEqual(result["count"], 3)
        with ZipFile(directory.path(result["name"])) as z:
            self.assertEqual(
                sorted(n for n in z.namelist() if n.startswith("part-")),
                ["part-00001.html", "part-00002.html"],
            )
            parts = [z.read(f"part-{i:05d}.html").decode() for i in (1, 2)]
            self.assertEqual(re.findall('id="msg-([0-9]+)"', "".join(parts)), ["1", "2", "3"])
            index = z.read("index.html").decode()
            self.assertIn('href="#msg-1"', parts[0])
            self.assertNotIn('href="#msg-2"', parts[1])
            self.assertIn("Вне этой части", parts[1])
            for i, page in enumerate(parts, 1):
                self.assertIn(f'href="part-{i:05d}.html"', index)
                self.assertIn('href="index.html"', page)
                self.assertIn("Команда &lt;1&gt; &amp; &quot;2&quot;", page)
                self.assertNotIn("Сообщение 4", page)
                self.assertNotRegex(
                    page, r'<(?:link|script|img|video|audio)[^>]+(?:src|href)="https?://'
                )
                self.assertNotRegex(page, r'id="(?:send|compose|prepare|mic|file|stickers)"')
                self.assertIn("backdrop-filter", page)
                self.assertIn("prefers-reduced-motion", page)
                self.assertIn("safe-area-inset-bottom", page)
                self.assertIn("searchToggle", page)
                self.assertIn("filterToggle", page)
                self.assertIn('aria-label="Закрыть"', page)
        self.assertEqual(store.status()["used"], 0)

    def test_group_avatar_quotes_and_all_media(self):
        items = []
        embed = {}
        for i, (kind, ext) in enumerate(
            (
                ("Photo", "jpg"),
                ("Sticker", "webp"),
                ("VideoNote", "mp4"),
                ("Video", "mp4"),
                ("Animation", "gif"),
                ("VoiceNote", "ogg"),
                ("Audio", "m4a"),
                ("Document", "pdf"),
            ),
            1,
        ):
            path = f"media/{i}.{ext}"
            embed[path] = path
            items.append(
                row(
                    i,
                    "message" + kind,
                    asset=path,
                    details={"sticker_emoji": "😏"} if i == 2 else {},
                )
            )
        items += [
            row(9, text="<текст>", details={"reply": 2, "reactions": {"⭐": 2}}),
            row(10, "messagePhoto", failure="unavailable"),
        ]
        embed["__avatar__107"] = "media/user.jpg"
        html = build_html_export("Группа", items, 106, embed_map=embed, group=True)
        for path in embed.values():
            self.assertIn(path, html)
        self.assertIn('class="header-avatar glass-icon glass"><span class="initials">Г', html)
        self.assertIn('class="avatar av107"', html)
        self.assertIn('class="round-wrap"', html)
        self.assertIn("файл недоступен", html)
        self.assertIn("Стикер 😏", html)
        self.assertIn("⭐ <b>2</b>", html)
        self.assertIn("&lt;текст&gt;", html)
        self.assertNotIn('class="header-avatar glass-icon glass"><img src="media/user.jpg"', html)

    def test_voice_from_chrome_and_iphone_formats(self):
        for ext, codec in (("webm", "libopus"), ("m4a", "aac")):
            with self.subTest(ext=ext):
                src = self.root / f"synthetic-{ext}.{ext}"
                subprocess.run(
                    [
                        imageio_ffmpeg.get_ffmpeg_exe(),
                        "-nostdin",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "sine=frequency=440:duration=1",
                        "-c:a",
                        codec,
                        "-threads",
                        "1",
                        str(src),
                    ],
                    check=True,
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                ogg = voice_recording(src, self.plan)
                self.assertFalse(src.exists())
                self.assertTrue(ogg.read_bytes().startswith(b"OggS"))
                self.assertIn(b"OpusHead", ogg.read_bytes()[:512])
                self.assertEqual(outgoing("", ogg, "voice")["@type"], "inputMessageVoiceNote")

    def test_reject_broken_voice_and_do_not_lose_original(self):
        for name in ("broken.webm", "broken.m4a", "bad.txt"):
            src = self.root / name
            src.write_bytes(b"synthetic")
            with self.assertRaises(ValueError):
                voice_recording(src, self.plan)
            self.assertEqual(src.read_bytes(), b"synthetic")
            self.assertFalse(src.with_suffix(".ogg").exists())
