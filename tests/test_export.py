import tempfile
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from test_history import History, raw
from test_store import arrival

from archive_pilot.config import Plan
from archive_pilot.export import check_snapshot, one_off, snapshot
from archive_pilot.storage import Directory
from archive_pilot.store import Store


class Exports(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plan = replace(
            Plan.load("pilot.toml"), reserve=1, part=2, auto=True, threshold=1, base=10000
        )
        self.store = Store(Path(tmp.name) / "private", 0, self.plan)
        self.dest = Directory(Path(tmp.name) / "files", self.plan)
        for cid in range(10, 15):
            self.store.choose(cid, since=0)
        for i in range(3):
            self.store.apply(arrival(mid=i + 1, text="<script>bad()</script> ☀"))
        self.store.apply(arrival(mid=1, text="edited"))

    def test_checked_cleanup(self):
        self.assertTrue(self.store.status()["auto_due"])
        name = snapshot(self.store, self.dest, True)
        self.assertFalse(self.store.status()["auto_due"])
        with ZipFile(self.dest.path(name)) as z:
            self.assertIn("part-00002.html", z.namelist())
            html = z.read("part-00001.html").decode()
            self.assertIn("&lt;script&gt;", html)
            self.assertNotIn("<script>bad()", html)
            self.assertIn("themeToggle", html)
            self.assertEqual(len(z.read("events.jsonl").splitlines()), 4)
            import base64
            import re

            imgs = re.findall(r"data:image/jpeg;base64,([A-Za-z0-9+/=]+)", html)
            self.assertEqual(
                [sha256(base64.b64decode(x)).hexdigest() for x in imgs],
                [
                    "c3e522caba39830e044592dcf876af5bf62516d0c63d87a5fa13c3c5b6eb1fae",
                    "a254c51b8996363c0254bf1ce887be564afd401dc8b86ebbcab913b28a205951",
                ],
            )
        proof = check_snapshot(self.store, self.dest, name)
        with self.assertRaises(ValueError):
            check_snapshot(self.store, self.dest, name, confirm="bad")
        self.assertTrue(self.store.status()["used"])
        check_snapshot(self.store, self.dest, name, confirm=proof["sha256"])
        self.assertEqual(self.store.status()["used"], 0)
        self.assertEqual(len(self.store.status()["watch"]), 5)
        self.assertTrue(self.dest.path(name).exists())
        self.store.apply(arrival(mid=1), True)
        self.assertEqual(self.store.status()["used"], 0)
        self.store.apply(arrival(mid=10), True)
        self.assertGreater(self.store.status()["used"], 0)

    def test_corrupt_missing_stale(self):
        name = snapshot(self.store, self.dest)
        proof = check_snapshot(self.store, self.dest, name)
        self.dest.path(name).write_bytes(b"corruption")
        for error in (ValueError, FileNotFoundError):
            with self.assertRaises(error):
                check_snapshot(self.store, self.dest, name, confirm=proof["sha256"])
            self.dest.path(name).unlink(missing_ok=True)
        name = snapshot(self.store, self.dest)
        proof = check_snapshot(self.store, self.dest, name)
        self.store.apply(arrival(text="later"))
        with self.assertRaises(ValueError):
            check_snapshot(self.store, self.dest, name, confirm=proof["sha256"])
        self.assertTrue(self.store.status()["used"])

    async def test_sixth(self):
        before = self.store.status()
        result = await one_off(
            History([[raw(chat=99), raw(2, chat=99, auto_delete_in=5)], []]),
            self.store,
            self.dest,
            99,
        )
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["count"], 1)
        self.assertEqual(self.store.status(), before)
        with self.assertRaises(ValueError):
            check_snapshot(self.store, self.dest, result["name"], confirm="x")

    def test_quota_disk(self):
        self.dest.plan = replace(self.plan, reserve=10**18)
        with self.assertRaises(OSError):
            snapshot(self.store, self.dest)
        self.assertEqual(self.store.status()["receipts"], [])
        with self.assertRaises(ValueError):
            self.dest.path("../data")

    def test_one_automatic_copy_per_threshold_cycle(self):
        snapshot(self.store, self.dest, True)
        self.store.apply(arrival(mid=4))
        self.assertFalse(self.store.status()["auto_due"])
        self.store.test_grant("top-up")
        self.assertFalse(self.store.status()["auto_due"])
        self.store.plan = replace(self.plan, threshold=1)
        with self.store.tx() as db:
            self.assertIsNone(db.execute("SELECT * FROM alert_cycle").fetchone())

    async def test_interrupted_plan(self):
        self.dest.plan = replace(self.plan, reserve=10**18)
        with self.assertRaises(OSError):
            await one_off(History([[raw(chat=99)], []]), self.store, self.dest, 99, 0, 500)
        job = Store(self.store.root, 0, self.plan).history_job()
        self.assertEqual((job["chat"], job["upper"], job["state"]), (99, 500, "pending"))
        self.dest.plan = self.plan
        await one_off(History([[raw(chat=99)], []]), self.store, self.dest, 99, 0, job["upper"])
        self.assertEqual(self.store.history_job()["state"], "complete")
