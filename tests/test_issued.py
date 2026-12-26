import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from archive_pilot.config import Plan
from archive_pilot.demo import sample
from archive_pilot.export import check_snapshot, snapshot
from archive_pilot.issued import DAY, periods, reissue
from archive_pilot.local import recover_scratch, single_instance
from archive_pilot.storage import Directory
from archive_pilot.store import Store


class Issued(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.plan = replace(Plan.load("pilot.toml"), reserve=1, shared_margin=0)
        self.out = Directory(base / "out", self.plan)
        self.s = Store(base / "a", 101, self.plan)
        self.other = Store(base / "b", 102, self.plan)
        for s in (self.s, self.other):
            s.choose(25, since=0)
            for i, day in enumerate([3, 3, 5], 1):
                m = sample(25, i, str(s.owner) * 1300)
                m["date"] = day * DAY + 1
                s.apply({"@type": "updateNewMessage", "message": m})

    def test_clean_ranges_and_owners(self):
        name = snapshot(self.s, self.out)
        sha = check_snapshot(self.s, self.out, name)["sha256"]
        with self.assertRaises(PermissionError):
            reissue(self.s, self.out, name)
        with self.assertRaises(ValueError):
            check_snapshot(self.other, self.out, name, confirm=sha)
        result = check_snapshot(self.s, self.out, name, confirm=sha)
        self.assertGreater(result["db_reclaimed"], 0)
        self.assertIn("free_delta", result)
        self.assertGreater(self.other.status()["used"], 0)
        self.assertEqual(periods(self.other, self.out, 25, 3 * DAY, 6 * DAY)["coverage"], "none")
        found = periods(self.s, self.out, 25, 3 * DAY, 6 * DAY)
        self.assertEqual(found["coverage"], "partial")
        self.assertEqual(found["without_receipt"], [["1970-01-05", "1970-01-05"]])
        self.assertTrue(found["copies"][name]["available"])
        with self.assertRaises(PermissionError):
            reissue(self.other, self.out, name)
        self.assertEqual(reissue(self.s, self.out, name), self.out.path(name))
        self.out.path(name).unlink()
        with self.assertRaises(FileNotFoundError):
            reissue(self.s, self.out, name)
        found = periods(self.s, self.out, 25, 3 * DAY, 4 * DAY)
        self.assertEqual(found["coverage"], "full")
        self.assertFalse(found["copies"][name]["available"])

    def test_disk_failure_before_delete(self):
        name = snapshot(self.s, self.out)
        sha = check_snapshot(self.s, self.out, name)["sha256"]
        self.s.plan = replace(self.plan, reserve=10**18)
        with self.assertRaises(OSError):
            check_snapshot(self.s, self.out, name, confirm=sha)
        self.assertTrue(self.s.status()["used"])

    def test_crash_recovery(self):
        root = self.s.root
        other = root / "spydor-stage-12345678"
        other.mkdir()
        code = """import os,sys
from pathlib import Path
from archive_pilot.local import scratch,single_instance
root=Path(sys.argv[1])
with single_instance(root), scratch(root,"stage") as tmp:
    (Path(tmp)/"staging.sqlite").write_bytes(b"test")
    os._exit(7)
"""
        self.assertEqual(subprocess.run([sys.executable, "-c", code, str(root)]).returncode, 7)
        self.assertTrue(list(root.rglob("staging.sqlite")))
        with single_instance(root):
            recover_scratch(root)
        self.assertFalse(list(root.rglob("staging.sqlite")))
        self.assertTrue(other.exists())
        self.assertGreater(self.s.status()["used"], 0)

    def test_plan_and_exact_limit(self):
        self.assertEqual(500000000, self.plan.base)
        self.assertEqual(3000000000, Plan.load("pilot.toml").reserve)
        used = self.s.status()["used"]
        self.s.plan = replace(self.plan, base=used)
        self.assertEqual(
            self.s.apply({"@type": "updateNewMessage", "message": sample(25, 6, "x")}), "full"
        )
        self.assertEqual(self.s.status()["used"], used)
        self.assertFalse(self.other.status()["blocked"])
