"""Восстановление маленького искусственного профиля, без входных путей или ключей оператора."""

import json
import os
import secrets
import sqlite3
import tempfile
import unittest
from base64 import b64decode, b64encode
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from archive_pilot import accounts, store
from archive_pilot.config import Plan
from archive_pilot.demo import sample
from archive_pilot.download import Delivery
from archive_pilot.export import check_snapshot, snapshot
from archive_pilot.storage import Vault

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:
    Fernet = None


@unittest.skipUnless(Fernet, "Нужны зависимости из tests/requirements-stage7.txt")
class SyntheticRecovery(unittest.TestCase):
    # Набор ограничен собственными синтетическими строками. Без сеансов, билетов и наблюдения.
    tables = ("profile", "events", "heads", "assets", "beta", "grants", "orders", "payment_terms")
    owner = 106
    marker = "stage7-own-message-fixture-only"
    file_content = b"stage7-approved-synthetic-document"
    asset_name = "a" * 32 + ".txt"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="stage7-synthetic-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = Plan.load("pilot.toml")
        self.key = Fernet.generate_key()
        self.run_id = secrets.token_hex(16)
        self.backup = self.root / "backup" / "sample.fernet"
        self.backup.parent.mkdir(mode=0o700)
        self.restored = self.root / "new"
        self.approved = {self.owner}
        self.source = store.Store(self.root / "source" / "106", self.owner, self.plan)
        self.account = accounts.Account(self.source)
        self.account.settings(dict(field="theme", value="light"))
        self.account.manage(106, dict(op="space", value=125, request="test-gift"))
        order = self.account.quote("storage")
        self.account.checkout(dict(order=order["id"], sandbox=True, currency="XTR", stars=40))
        self.account.consume("synthetic-session-only")
        self.source.choose(self.owner, since=0)
        self.source.media.mkdir(mode=0o700)
        self.media = self.source.asset_path(self.asset_name)
        self.media.write_bytes(self.file_content)
        for mid in (1, 2):
            item = sample(self.owner, mid, self.marker, outgoing=True)
            item["sender_id"]["user_id"] = self.owner
            if mid == 2:
                item["content"] = {
                    "@type": "messageDocument",
                    "caption": {"text": "Тестовый документ"},
                    "document": {"file_name": "sample.txt"},
                }
            state = self.source.apply({"@type": "updateNewMessage", "message": item})
            self.assertEqual(state, "stored")
        with self.source.tx() as db:
            db.execute(
                "INSERT INTO assets VALUES(?,2,'asset',?,?,?)",
                (
                    self.owner,
                    self.asset_name,
                    len(self.file_content),
                    sha256(self.file_content).hexdigest(),
                ),
            )
        self.vault = Vault(self.source)
        self.name = snapshot(self.source, self.vault)
        self.receipt = check_snapshot(self.source, self.vault, self.name)
        self.delivery = Delivery(self.owner, self.vault.root)
        self.delivery.origin = "https://127.0.0.1"
        link = self.delivery.issue(self.owner, self.vault.path(self.name))["url"]
        self.old_path = link.removeprefix(self.delivery.origin)
        self.assertIsNotNone(self.delivery.find(self.old_path))

    def seal(self):
        if self.owner not in self.approved:
            raise PermissionError
        with self.source.tx() as src, closing(sqlite3.connect(":memory:")) as clean:
            self.assertEqual(
                [tuple(r) for r in src.execute("SELECT chat,mid,status FROM heads ORDER BY mid")],
                [(106, 1, "visible"), (106, 2, "visible")],
            )
            self.assertEqual(src.execute("SELECT count(*) FROM events").fetchone()[0], 2)
            clean.executescript(store.SCHEMA + accounts.SCHEMA)
            for name in self.tables:
                rows = src.execute(f"SELECT * FROM {name}")
                placeholders = ",".join("?" for _ in rows.description)
                clean.executemany(f"INSERT OR REPLACE INTO {name} VALUES({placeholders})", rows)
            clean.commit()
            data = clean.serialize()
            document = self.media.read_bytes()
            self.assertEqual(document, self.file_content)
        self.assertLess(len(data) + len(document), 2_000_000)
        payload = json.dumps(
            dict(
                owner=self.owner,
                run=self.run_id,
                db=b64encode(data).decode(),
                document=b64encode(document).decode(),
            )
        ).encode()
        # Лабораторный ключ существует только в памяти этого теста.
        cipher = Fernet(self.key)
        encrypted = cipher.encrypt(payload)
        self.plan.space(self.backup.parent, len(encrypted))
        pending = self.backup.with_suffix(".part")
        try:
            with pending.open("xb") as out:
                out.write(encrypted)
                out.flush()
                os.fsync(out.fileno())
            if cipher.decrypt(pending.read_bytes()) != payload:
                raise ValueError("Копия не проверена")
            os.replace(pending, self.backup)
        finally:
            pending.unlink(missing_ok=True)

    def restore(self, owner, key):
        if owner not in self.approved:
            raise PermissionError
        if self.restored.exists():
            raise FileExistsError
        bundle = json.loads(Fernet(key).decrypt(self.backup.read_bytes()))
        if bundle["owner"] != owner or bundle["run"] != self.run_id:
            raise PermissionError
        image = b64decode(bundle["db"], validate=True)
        document = b64decode(bundle["document"], validate=True)
        self.plan.space(self.root, len(image) + len(document))
        with closing(sqlite3.connect(":memory:")) as check:
            check.deserialize(image)
            self.assertEqual(check.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertFalse(check.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(check.execute("SELECT owner FROM profile").fetchone(), (owner,))
            self.assertEqual(
                check.execute("SELECT name,size,digest FROM assets").fetchall(),
                [(self.asset_name, len(document), sha256(document).hexdigest())],
            )
        with tempfile.TemporaryDirectory(dir=self.root) as staging:
            dest = Path(staging) / "ready"
            dest.mkdir(mode=0o700)
            (dest / "archive.sqlite").write_bytes(image)
            (dest / "media").mkdir(mode=0o700)
            (dest / "media" / self.asset_name).write_bytes(document)
            dest.rename(self.restored)
        return store.Store(self.restored, owner, self.plan)

    def test_round_trip_and_fresh_export(self):
        self.seal()
        encrypted = self.backup.read_bytes()
        for value in (self.key, self.marker.encode(), self.file_content, b"SQLite format 3"):
            self.assertNotIn(value, encrypted)
        self.assertEqual(list(self.backup.parent.iterdir()), [self.backup])
        expected = self.account.summary()
        restored = self.restore(106, self.key)
        after = accounts.Account(restored).summary()
        self.assertEqual(after["state"]["theme"], "light")
        self.assertEqual(after["limit"], 1_625_000_000)
        self.assertEqual(after["media_bytes"], len(self.file_content))
        for field in ("used", "limit", "message_bytes", "media_bytes", "orders"):
            self.assertEqual(after[field], expected[field])
        with restored.tx() as db:
            for table in ("sessions_used", "deliveries", "receipts", "watch", "pending_media"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
        destination = Vault(restored)
        self.assertIsNone(Delivery(106, destination.root).find(self.old_path))
        name = snapshot(restored, destination)
        self.assertNotEqual(name, self.name)
        check_snapshot(restored, destination, name)
        with ZipFile(destination.path(name)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn(self.marker.encode(), archive.read("part-00001.html"))
            self.assertEqual(archive.read("media/" + self.asset_name), self.file_content)
        self.assertRaises(FileExistsError, self.restore, 106, self.key)

    def test_wrong_owner_key_consent_and_truncated_copy(self):
        self.seal()
        self.approved = {107}
        self.assertRaises(PermissionError, self.restore, 106, self.key)
        self.assertRaises(PermissionError, self.restore, 107, self.key)
        self.assertRaises(PermissionError, self.seal)
        self.approved = {106}
        self.assertRaises(InvalidToken, self.restore, 106, Fernet.generate_key())
        self.backup.write_bytes(self.backup.read_bytes()[:128])
        self.assertRaises(InvalidToken, self.restore, 106, self.key)
        self.assertFalse(self.restored.exists())
        self.assertEqual(check_snapshot(self.source, self.vault, self.name), self.receipt)

    def test_interruption_preserves_previous_backup(self):
        self.seal()
        previous = self.backup.read_bytes()
        with patch("os.replace", side_effect=OSError("test interruption")):
            self.assertRaises(OSError, self.seal)
        self.assertEqual(self.backup.read_bytes(), previous)
        self.assertFalse(self.backup.with_suffix(".part").exists())
        self.assertEqual(
            self.restore(106, self.key).asset_path(self.asset_name).read_bytes(), self.file_content
        )

    def test_no_disk_space_no_partial_restore(self):
        self.seal()
        with patch.object(Plan, "space", side_effect=OSError("test reserve")):
            self.assertRaises(OSError, self.restore, 106, self.key)
        self.assertFalse(self.restored.exists())
        self.assertEqual(self.media.read_bytes(), self.file_content)
        self.assertTrue(self.restore(106, self.key).path.is_file())
