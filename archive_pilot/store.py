"""Один локальный архив на подтверждённого владельца, отдельная транзакция на действие."""

import json
import os
import re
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
CREATE TABLE IF NOT EXISTS assets(
 chat INTEGER, mid INTEGER, part TEXT, name TEXT UNIQUE NOT NULL, size INTEGER NOT NULL,
 digest TEXT NOT NULL, PRIMARY KEY(chat,mid,part),
 FOREIGN KEY(chat,mid) REFERENCES heads(chat,mid) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS pending_media(
 chat INTEGER, mid INTEGER, retry INTEGER DEFAULT 0, PRIMARY KEY(chat,mid),
 FOREIGN KEY(chat,mid) REFERENCES heads(chat,mid) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS approved_copies(
 chat INTEGER,mid INTEGER,verified INTEGER DEFAULT 0,retry INTEGER DEFAULT 0,
 PRIMARY KEY(chat,mid),FOREIGN KEY(chat,mid) REFERENCES heads(chat,mid) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS garbage(name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS incoming(name TEXT PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS retire_asset AFTER DELETE ON assets
 BEGIN INSERT OR IGNORE INTO garbage VALUES(old.name); END;
CREATE TABLE IF NOT EXISTS deliveries(
 name TEXT PRIMARY KEY,digest TEXT NOT NULL,size INTEGER NOT NULL,scope TEXT NOT NULL,
 created REAL NOT NULL,confirmed REAL,removed REAL,revoked INTEGER DEFAULT 0);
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
        self.media = self.root / "media"
        self.vault = self.root.parent / f"verified-{owner}"
        self.managed = False
        self.retained_chats = frozenset()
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
            if self.managed:
                self.collect(db)
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def asset_path(self, name):
        if not re.fullmatch(r"[a-f0-9]{32}\.[a-z0-9]+", name):
            raise PermissionError
        path = self.media / name
        if path.is_symlink() or path.resolve().parent != self.root.resolve() / "media":
            raise PermissionError
        return path

    def collect(self, db):
        # Удаление разрешено лишь после фиксации снятия ссылки в SQLite.
        for (name,) in db.execute("SELECT name FROM garbage").fetchall():
            try:
                self.asset_path(name).unlink(missing_ok=True)
                db.execute("DELETE FROM garbage WHERE name=?", (name,))
            except (OSError, sqlite3.Error):
                continue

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
        media = db.execute("SELECT coalesce(sum(size),0) FROM assets").fetchone()[0]
        pending = db.execute("SELECT count(*) FROM pending_media").fetchone()[0]
        return dict(p) | {
            "limit": self.plan.base + extra,
            "message_bytes": p["used"],
            "media_bytes": media,
            "used": p["used"] + media,
            "pending_media": pending,
        }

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

    def disk(self, session=None):
        def total(paths):
            n = 0
            seen = set()
            for path in paths:
                try:
                    if not path.is_symlink() and path.is_file():
                        stat = path.stat()
                        if stat.st_ino and stat.st_ino in seen:
                            continue
                        seen.add(stat.st_ino)
                        n += stat.st_size
                except FileNotFoundError:
                    continue
            return n

        return {
            "db_bytes": self.path.stat().st_size,
            "media_bytes": total(self.media.glob("*")),
            "zip_bytes": total(self.vault.glob("*.zip")),
            "temporary_bytes": (total(session.rglob("*")) if session else 0)
            + total(self.root.glob("spydor-*-*/**/*"))
            + total(self.vault.glob("*.part"))
            + total(self.root.glob("cache/**/*"))
            + total(self.root.glob("archive.sqlite-*")),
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

    def apply(self, update, history=False, *, verified=False):
        with self.tx() as db:
            kind = update["@type"]
            raw = update.get("message", {})
            cid = raw.get("chat_id", update.get("chat_id"))
            selected = db.execute("SELECT since FROM watch WHERE chat=?", (cid,)).fetchone()
            if not selected and not (
                self.managed
                and kind
                in (
                    "updateChatHasProtectedContent",
                    "updateChatMessageAutoDeleteTime",
                    "updateDeleteMessages",
                    "updateMessageEphemeralContent",
                )
                and db.execute("SELECT 1 FROM heads WHERE chat=?", (cid,)).fetchone()
            ):
                return
            if (kind == "updateChatHasProtectedContent" and update["has_protected_content"]) or (
                kind == "updateChatMessageAutoDeleteTime" and update["message_auto_delete_time"]
            ):
                return "protected"
            if kind == "updateDeleteMessages":
                if not update["from_cache"]:
                    for mid in update["message_ids"]:
                        if (
                            self.managed
                            and not db.execute(
                                "SELECT 1 FROM heads WHERE chat=? AND mid=?", (cid, mid)
                            ).fetchone()
                        ):
                            continue
                        if (
                            update["is_permanent"]
                            and cid in self.retained_chats
                            and db.execute(
                                "SELECT 1 FROM approved_copies WHERE chat=? AND mid=? AND verified=1",
                                (cid, mid),
                            ).fetchone()
                        ):
                            if db.execute(
                                "UPDATE heads SET status='retained' WHERE chat=? AND mid=? AND status='visible'",
                                (cid, mid),
                            ).rowcount:
                                db.execute(
                                    "DELETE FROM pending_media WHERE chat=? AND mid=?", (cid, mid)
                                )
                                db.execute(
                                    "INSERT INTO events(chat,mid,kind,received,weight) VALUES(?,?,'retained',?,0)",
                                    (cid, mid, time.time_ns()),
                                )
                                db.execute("UPDATE profile SET generation=generation+1")
                            continue
                        self.hide(db, cid, mid, "deleted" if update["is_permanent"] else "lost")
                return
            mid = raw.get("id", update.get("message_id"))
            head = db.execute(
                "SELECT h.*,e.body FROM heads h LEFT JOIN events e ON h.seq=e.seq "
                "WHERE h.chat=? AND h.mid=?",
                (cid, mid),
            ).fetchone()
            if head and head["status"] != "visible":
                if head["status"] == "retained" and kind == "updateMessageEphemeralContent":
                    self.hide(db, cid, mid, "restricted")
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
                if msg.sent < selected[0]:
                    return
                if (
                    not old
                    and db.execute(
                        "SELECT 1 FROM exported_through WHERE chat=? AND mid>=?", (cid, mid)
                    ).fetchone()
                ):
                    return
                if old and msg.edited < head["edited"]:
                    return
                same = old and replace(old, edited=msg.edited, details=msg.details) == msg
                if verified and same and cid in self.retained_chats:
                    db.execute(
                        "UPDATE approved_copies SET verified=1 WHERE chat=? AND mid=?", (cid, mid)
                    )
                if same and old.details != msg.details:
                    before = dict(old.details or {})
                    after = dict(msg.details or {})
                    before.pop("reactions", None)
                    after.pop("reactions", None)
                    if before == after:
                        return self.record(db, cid, mid, "reactions", msg, None)
                if old and replace(old, edited=msg.edited) == msg:
                    if msg.edited > head["edited"]:
                        return self.record(db, cid, mid, "edited", None, msg.edited)
                    return
                return self.record(
                    db,
                    cid,
                    mid,
                    "history" if history else "received",
                    msg,
                    msg.edited or msg.sent,
                    verified=verified,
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
                if data["@type"] not in {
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
                if changed != replace(old, edited=0) or (
                    self.managed and changed.kind != "messageText"
                ):
                    return self.record(db, cid, mid, "content", changed, None)

    def record(self, db, cid, mid, kind, msg, remote, *, verified=False):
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
            if self.managed and kind != "reactions":
                if cid in self.retained_chats:
                    db.execute(
                        "INSERT OR REPLACE INTO approved_copies(chat,mid,verified) VALUES(?,?,?)",
                        (cid, mid, int(verified)),
                    )
                db.execute("DELETE FROM assets WHERE chat=? AND mid=?", (cid, mid))
                if msg.kind != "messageText":
                    db.execute(
                        "INSERT OR REPLACE INTO pending_media(chat,mid) VALUES(?,?)", (cid, mid)
                    )
                else:
                    db.execute("DELETE FROM pending_media WHERE chat=? AND mid=?", (cid, mid))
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
        head = db.execute("SELECT seq,edited FROM heads WHERE chat=? AND mid=?", key).fetchone()
        seq = head["seq"] if head else None
        edited = head["edited"] if head else 0
        if seq is None:
            item = db.execute(
                "INSERT INTO events(chat,mid,kind,received,weight) VALUES(?,?,?,?,0)",
                (cid, mid, status, time.time_ns()),
            )
            seq = item.lastrowid
        db.execute(
            "INSERT OR REPLACE INTO heads VALUES(?,?,?,?,?)",
            (cid, mid, seq, edited, status),
        )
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
