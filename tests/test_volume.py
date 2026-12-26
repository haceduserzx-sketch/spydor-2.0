"""Контроль порядка, повторов и временной области для 30+ страниц источника."""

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
from archive_pilot.storage import Directory
from archive_pilot.store import Store


class LongChat(Fixture):
    async def call(self, method, **params):
        if method == "getChatHistory":
            cursor = params["from_message_id"] or 3000
            items = (
                [
                    sample(self.cid, i, f"Сообщение №{i} 🎈 " + "x" * 300)
                    for i in range(cursor, max(0, cursor - 100), -1)
                ]
                if cursor != 1
                else []
            )
            return {"messages": items}
        return await super().call(method, **params)


class Volume(unittest.IsolatedAsyncioTestCase):
    async def test_3000_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            plan = replace(Plan.load("pilot.toml"), reserve=1, part=150, max_pages=500)
            s = Store(base / "profile", 0, plan)
            dest = Directory(base / "out", plan)
            result = await one_off(LongChat(909), s, dest, 909, end=1800000000)
            with ZipFile(dest.path(result["name"])) as z:
                self.assertIsNone(z.testzip())
                manifest = json.loads(z.read("manifest.json"))
                self.assertEqual(manifest["messages"], 3000)
                self.assertEqual(s.status()["used"], 0)
                chunks = [x for x in z.namelist() if x.startswith("part-")]
                self.assertEqual(len(chunks), 20)
                ids = []
                for chunk in chunks:
                    ids.extend(map(int, re.findall('id="msg-([0-9]+)"', z.read(chunk).decode())))
                self.assertEqual(ids, list(range(1, 3001)))
            self.assertFalse(list(s.root.rglob("staging.sqlite")))
