import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from archive_pilot.config import Plan
from archive_pilot.demo import Fixture, sample
from archive_pilot.export import one_off, snapshot
from archive_pilot.local import single_instance
from archive_pilot.monitor import watch
from archive_pilot.storage import Directory
from archive_pilot.store import Store


class Pilot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        plan = replace(Plan.load("pilot.toml"), reserve=1, auto=True, threshold=1, base=10000)
        self.dest = Directory(self.root / "out", plan)
        self.s = Store(self.root / "pilot", 0, plan)
        self.s.choose(101, since=0)

    def test_process_lock(self):
        with single_instance(self.root):
            with self.assertRaises(RuntimeError), single_instance(self.root):
                self.fail("Параллельное открытие сессии")
        with single_instance(self.root):
            pass

    async def test_auto_export_and_restart(self):
        api = Fixture(101)

        async def poll():
            await asyncio.sleep(0.05)

        api.poll = poll
        names = []

        def export(s, auto):
            names.append(snapshot(s, self.dest, auto))
            return names[-1]

        await watch(api, self.s, export, seconds=0.15)
        self.assertEqual(len(names), 1)
        self.assertTrue(self.dest.path(names[0]).is_file())
        restarted = Store(self.s.root, 0, self.s.plan)
        self.assertFalse(restarted.status()["auto_due"])
        self.assertTrue(restarted.status()["used"])

    async def test_stop_on_protection_during_history(self):
        class Protected(Fixture):
            async def call(self, method, **params):
                if method == "getChatHistory":
                    await self.handler(
                        {
                            "@type": "updateChatHasProtectedContent",
                            "chat_id": self.cid,
                            "has_protected_content": True,
                        }
                    )
                return await super().call(method, **params)

        api = Protected(106)
        with self.assertRaises(PermissionError):
            await one_off(api, self.s, self.dest, 106)
        self.assertIsNone(api.handler)
        self.assertFalse(list(self.dest.root.iterdir()))
        self.assertFalse(list(self.s.root.rglob("staging.sqlite")))

    def test_protected_chat_and_unknown_event(self):
        self.s.apply({"@type": "updateNewMessage", "message": sample(101, 3, "sample")})
        self.s.apply(
            {"@type": "updateMessageEdited", "chat_id": 101, "message_id": 4, "edit_date": 100}
        )
        self.assertEqual(self.s.status()["watch"][0]["gap"], "unknown edit")
        self.s.apply(
            {
                "@type": "updateChatMessageAutoDeleteTime",
                "chat_id": 101,
                "message_auto_delete_time": 100,
            }
        )
        self.assertFalse(self.s.status()["watch"])
        self.assertFalse(self.s.status()["used"])
        with self.assertRaises(ValueError):
            snapshot(self.s, self.dest)
