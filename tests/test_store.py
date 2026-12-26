import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from test_history import History, raw

from archive_pilot.config import Plan
from archive_pilot.monitor import watch
from archive_pilot.store import Store


def arrival(**opts):
    return {"@type": "updateNewMessage", "message": raw(**opts)}


class Archive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.plan = replace(Plan.load("pilot.toml"), reserve=1)
        self.s = Store(self.tmp.name, 0, self.plan)
        self.s.choose(10, since=0)

    def test_limit(self):
        for i in range(3):
            self.s.choose(i)

        def add(cid):
            try:
                self.s.choose(cid)
                return 1
            except sqlite3.IntegrityError:
                return 0

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(add, [20, 21])), 1)
        self.s.choose(10)
        self.assertEqual(len(self.s.status()["watch"]), 5)
        self.s.apply(arrival(chat=55))
        self.assertEqual(self.s.status()["used"], 0)

    def test_versions(self):
        for value in ("A", "A", "B", "A"):
            self.s.apply(arrival(text=value))
        self.s.apply(
            {"@type": "updateMessageEdited", "chat_id": 10, "message_id": 1, "edit_date": 101}
        )
        self.s.apply(
            {
                "@type": "updateMessageContent",
                "chat_id": 10,
                "message_id": 1,
                "new_content": raw(text="C")["content"],
            }
        )
        s = Store(self.tmp.name, 0, self.plan)
        s.apply(arrival(text="older"), True)
        self.assertEqual(s.status()["generation"], 5)
        with s.tx() as db:
            self.assertEqual(db.execute("SELECT count(body) FROM events").fetchone()[0], 4)
        with self.assertRaises(PermissionError):
            Store(self.tmp.name, 1, self.plan)

    def test_delete(self):
        self.s.apply(arrival())
        deletion = {
            "@type": "updateDeleteMessages",
            "chat_id": 10,
            "message_ids": [1, 2],
            "from_cache": True,
            "is_permanent": True,
        }
        self.s.apply(deletion)
        self.assertGreater(self.s.status()["used"], 0)
        deletion["from_cache"] = False
        self.s.apply(deletion)
        self.s.apply(deletion)
        self.s.apply(arrival(mid=2))
        self.assertEqual(self.s.status()["used"], 0)
        self.assertEqual(self.s.status()["generation"], 3)

    def test_warning_and_topup(self):
        self.s.plan = replace(self.plan, base=220, auto=True, threshold=50)
        self.s.apply(arrival())
        self.assertGreater(self.s.status(True)["warning"], 0)
        self.assertEqual(self.s.status(True)["warning"], 0)
        self.assertEqual(self.s.apply(arrival(mid=2)), "full")
        self.assertTrue(self.s.status()["auto_due"])
        self.s.test_grant("1")
        self.s.test_grant("1")
        self.assertEqual(self.s.status()["limit"], self.plan.extra + 220)
        self.assertEqual(self.s.apply(arrival(mid=2)), "stored")


class Sync(unittest.IsolatedAsyncioTestCase):
    async def test_monitor(self):
        import asyncio

        with tempfile.TemporaryDirectory() as root:
            store = Store(root, 0, replace(Plan.load("pilot.toml"), reserve=1))
            store.choose(10, since=0)
            api = History([[raw()], []])

            async def poll():
                await api.handler(arrival(mid=2))
                await asyncio.sleep(0.03)

            api.poll = poll
            await watch(api, store, None, seconds=0.2)
            status = store.status()
            self.assertEqual(status["generation"], 2)
            self.assertTrue(status["watch"][0]["checked"])
