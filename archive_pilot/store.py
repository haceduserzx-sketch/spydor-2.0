"""Один локальный архив на подтверждённого владельца, отдельная транзакция на действие."""

import json
import os
import shutil
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path

from .history import Message, normalize
from .presentation import entities, reactions


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


SCHEMA = """
CREATE TABLE IF NOT EXISTS profile(
 owner INTEGER PRIMARY KEY, generation INTEGER DEFAULT 0, used INTEGER DEFAULT 0,
 blocked INTEGER DEFAULT 0, warned INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS grants(
 receipt TEXT PRIMARY KEY, bytes INTEGER NOT NULL, price INTEGER NOT NULL, plan TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS watch(
 chat INTEGER PRIMARY KEY, since INTEGER NOT NULL, checked INTEGER, gap TEXT);
CREATE TRIGGER IF NOT EXISTS five BEFORE INSERT ON watch
 WHEN (SELECT count(*) FROM watch)>=5 AND NOT EXISTS(SELECT 1 FROM watch WHERE chat=NEW.chat)
 BEGIN SELECT RAISE(ABORT,'Пять мест уже заняты'); END;
CREATE TABLE IF NOT EXISTS events(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, chat INTEGER NOT NULL, mid INTEGER NOT NULL,
 kind TEXT NOT NULL, received INTEGER NOT NULL, remote INTEGER, body BLOB, weight INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS message_history ON events(chat,mid,seq);
CREATE TABLE IF NOT EXISTS heads(
 chat INTEGER,mid INTEGER,seq INTEGER REFERENCES events(seq),edited INTEGER NOT NULL DEFAULT 0,
 status TEXT NOT NULL,PRIMARY KEY(chat,mid));
CREATE TABLE IF NOT EXISTS receipts(
 name TEXT PRIMARY KEY, generation INTEGER, digest TEXT, size INTEGER, automatic INTEGER);
CREATE TABLE IF NOT EXISTS exported_through(chat INTEGER PRIMARY KEY, mid INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS alert_cycle(id INTEGER PRIMARY KEY CHECK(id=1));
CREATE TABLE IF NOT EXISTS issued(
 name TEXT REFERENCES receipts(name), chat INTEGER, day INTEGER, amount INTEGER,
 PRIMARY KEY(chat,day,name));
"""


class Store:
    def __init__(self, root, owner, plan):
        self.root = Path(root)
        self.owner = owner
        self.plan = plan
        self.path = self.root / "archive.sqlite"
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.tx() as db:
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT owner FROM profile").fetchone()
            if row and row[0] != owner:
                raise PermissionError("Чужой архив")
            db.execute("INSERT OR IGNORE INTO profile(owner) VALUES(?)", (owner,))
            # Перенос только незавершённого плана прежнего пилота.
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='history_job'").fetchone():
                pending = db.execute("SELECT * FROM history_job WHERE state='pending'").fetchone()
                if pending:
                    self.history_job(dict(pending))
                db.execute("DROP TABLE history_job")

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def choose(self, cid, add=True, since=None):
        with self.tx() as db:
            if add:
                db.execute(
                    "INSERT OR IGNORE INTO watch(chat,since) VALUES(?,?)",
                    (cid, since if since is not None else int(time.time())),
                )
            else:
                db.execute("DELETE FROM watch WHERE chat=?", (cid,))

    def test_grant(self, receipt):
        if self.owner != 0 or not receipt.strip():
            raise PermissionError("Только демонстрационный профиль")
        with self.tx() as db:
            p = self.plan
            item = db.execute(
                "INSERT OR IGNORE INTO grants VALUES(?,?,?,?)",
                (receipt, p.extra, p.price, p.version),
            )
            if item.rowcount:
                db.execute("UPDATE profile SET blocked=0")

    def quota(self, db):
        p = db.execute("SELECT * FROM profile").fetchone()
        extra = db.execute("SELECT coalesce(sum(bytes),0) FROM grants").fetchone()[0]
        return dict(p) | {"limit": self.plan.base + extra}

    def history_job(self, job=None):
        path = self.root / "retry.json"
        if job is False:
            path.unlink(missing_ok=True)
            return
        if job:
            self.plan.space(self.root, 8192)
            tmp = path.with_suffix(".pending")
            with tmp.open("wb") as out:
                out.write(encode(dict(job, owner=self.owner)))
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, path)
        if path.is_file():
            data = json.loads(path.read_bytes())
            if data["owner"] != self.owner:
                raise PermissionError("Чужое задание")
            if time.time() - data["created"] >= 86400:
                path.unlink(missing_ok=True)
                return
            return data

    def disk(self):
        return {
            "db_bytes": self.path.stat().st_size,
            "free_bytes": shutil.disk_usage(self.root).free,
            "reserved_bytes": self.plan.reserve + self.plan.shared_margin,
        }

    def compact(self):
        # VACUUM нельзя запускать в транзакции очистки.
        self.plan.space(self.root, 2 * self.path.stat().st_size + 65536)
        with self.tx() as db:
            db.commit()
            db.execute("VACUUM")

    def status(self, notify=False):
        with self.tx() as db:
            q = self.quota(db)
            percent = q["used"] * 100 // q["limit"]
            level = max((x for x in self.plan.warnings if x <= percent), default=0)
            if q["blocked"]:
                level = 100
            if notify:
                db.execute("UPDATE profile SET warned=?", (level,))
            above = percent >= self.plan.threshold or q["blocked"]
            if not above:
                db.execute("DELETE FROM alert_cycle")
            auto_done = db.execute("SELECT 1 FROM alert_cycle").fetchone()
            return q | {
                "percent": percent,
                "warning": level if level > q["warned"] else 0,
                "auto_due": bool(self.plan.auto and q["used"] and not auto_done and above),
                "watch": [dict(r) for r in db.execute("SELECT * FROM watch")],
                "receipts": [
                    dict(r)
                    for r in db.execute("SELECT * FROM receipts ORDER BY rowid DESC LIMIT 5")
                ],
            }

    def mark(self, cid, gap=None, checked=None):
        with self.tx() as db:
            if gap:
                db.execute("UPDATE watch SET gap=? WHERE chat=?", (gap, cid))
            else:
                db.execute(
                    "UPDATE watch SET checked=? WHERE chat=?", (checked or int(time.time()), cid)
                )

    def apply(self, update, history=False):
        with self.tx() as db:
            kind = update["@type"]
            raw = update.get("message", {})
            cid = raw.get("chat_id", update.get("chat_id"))
            selected = db.execute("SELECT since FROM watch WHERE chat=?", (cid,)).fetchone()
            if not selected:
                return
            if (kind == "updateChatHasProtectedContent" and update["has_protected_content"]) or (
                kind == "updateChatMessageAutoDeleteTime" and update["message_auto_delete_time"]
            ):
                self.purge_chat(db, cid)
                return "protected"
            if kind == "updateDeleteMessages":
                if not update["from_cache"]:
                    for mid in update["message_ids"]:
                        self.hide(db, cid, mid, "deleted" if update["is_permanent"] else "lost")
                return
            mid = raw.get("id", update.get("message_id"))
            head = db.execute(
                "SELECT h.*,e.body FROM heads h LEFT JOIN events e ON h.seq=e.seq "
                "WHERE h.chat=? AND h.mid=?",
                (cid, mid),
            ).fetchone()
            if head and head["status"] != "visible":
                return
            old = Message(**json.loads(head["body"])) if head else None
            if kind == "updateMessageEphemeralContent":
                if old:
                    self.hide(db, cid, mid, "restricted")
                return
            if kind == "updateNewMessage":
                msg = normalize(raw)
                if not msg:
                    if old:
                        self.hide(db, cid, mid, "restricted")
                    return
                if msg.sent < selected[0] and not old:
                    return
                if (
                    history
                    and not old
                    and db.execute(
                        "SELECT 1 FROM exported_through WHERE chat=? AND mid>=?", (cid, mid)
                    ).fetchone()
                ):
                    return
                if old and history and msg.edited < head["edited"]:
                    return
                if old and history and msg.edited == head["edited"] and old.details == msg.details:
                    return
                if old and msg.edited < head["edited"]:
                    return
                if old and replace(old, edited=msg.edited) == msg:
                    if msg.edited > head["edited"]:
                        return self.record(db, cid, mid, "edited", None, msg.edited)
                    return
                return self.record(
                    db, cid, mid, "history" if history else "received", msg, msg.edited or msg.sent
                )
            if not old:
                if kind in ("updateMessageContent", "updateMessageEdited"):
                    db.execute("UPDATE watch SET gap='unknown edit' WHERE chat=?", (cid,))
                return
            if kind == "updateMessageEdited" and update["edit_date"] > head["edited"]:
                return self.record(db, cid, mid, "edited", None, update["edit_date"])
            if kind == "updateMessageInteractionInfo":
                extra = dict(old.details or {})
                extra["reactions"] = reactions(update.get("interaction_info"))
                if not extra["reactions"]:
                    extra.pop("reactions")
                if extra != (old.details or {}):
                    return self.record(
                        db, cid, mid, "reactions", replace(old, details=extra or None), None
                    )
            if kind == "updateMessageContent":
                data = update["new_content"]
                if data.get("is_secret") or data["@type"] not in {
                    "messageText",
                    "messagePhoto",
                    "messageVideo",
                    "messageVoiceNote",
                    "messageAudio",
                    "messageDocument",
                    "messageSticker",
                    "messageAnimation",
                    "messageVideoNote",
                }:
                    self.hide(db, cid, mid, "restricted")
                    return
                text = data.get("text", data.get("caption", {})).get("text", "")
                extra = dict(old.details or {})
                extra.pop("entities", None)
                spans = entities(data.get("text") or data.get("caption") or {})
                if spans:
                    extra["entities"] = spans
                changed = replace(
                    old, text=text, kind=data["@type"], edited=0, details=extra or None
                )
                if changed != replace(old, edited=0):
                    return self.record(db, cid, mid, "content", changed, None)

    def record(self, db, cid, mid, kind, msg, remote):
        payload = encode(asdict(msg)) if msg else None
        weight = len(payload or b"") + 64
        q = self.quota(db)
        if q["used"] + weight > q["limit"]:
            db.execute("UPDATE profile SET blocked=1")
            db.execute("UPDATE watch SET gap='quota' WHERE chat=?", (cid,))
            return "full"
        self.plan.space(self.root, weight + 131072)
        cursor = db.execute(
            "INSERT INTO events(chat,mid,kind,received,remote,body,weight) VALUES(?,?,?,?,?,?,?)",
            (cid, mid, kind, time.time_ns(), remote, payload, weight),
        )
        if msg:
            db.execute(
                """INSERT INTO heads VALUES(?,?,?,?,'visible')
                ON CONFLICT(chat,mid) DO UPDATE SET seq=excluded.seq,
                edited=max(heads.edited,excluded.edited)""",
                (cid, mid, cursor.lastrowid, msg.edited),
            )
        else:
            db.execute("UPDATE heads SET edited=? WHERE chat=? AND mid=?", (remote, cid, mid))
        db.execute("UPDATE profile SET used=used+?,generation=generation+1", (weight,))
        return "stored"

    @staticmethod
    def hide(db, cid, mid, status):
        key = (cid, mid)
        old = db.execute("SELECT status FROM heads WHERE chat=? AND mid=?", key).fetchone()
        if old and old[0] in (status, "deleted"):
            return
        db.execute("DELETE FROM heads WHERE chat=? AND mid=?", key)
        db.execute("DELETE FROM events WHERE chat=? AND mid=?", key)
        item = db.execute(
            "INSERT INTO events(chat,mid,kind,received,weight) VALUES(?,?,?,?,0)",
            (cid, mid, status, time.time_ns()),
        )
        db.execute("INSERT INTO heads VALUES(?,?,?,0,?)", (*key, item.lastrowid, status))
        db.execute(
            "UPDATE profile SET generation=generation+1,used=(SELECT coalesce(sum(weight),0) "
            "FROM events),blocked=0"
        )

    @staticmethod
    def purge_chat(db, cid):
        db.execute("DELETE FROM heads WHERE chat=?", (cid,))
        db.execute("DELETE FROM events WHERE chat=?", (cid,))
        db.execute("DELETE FROM watch WHERE chat=?", (cid,))
        db.execute(
            "UPDATE profile SET generation=generation+1,used=(SELECT coalesce(sum(weight),0) "
            "FROM events),blocked=0"
        )
