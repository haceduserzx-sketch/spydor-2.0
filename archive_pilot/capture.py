"""Очередь вложений закрытой беты. Обработчик update не вызывает TDLib повторно."""

import asyncio
import json
import os
import time
from pathlib import Path
from uuid import uuid4

from .history import ProtectedChat, check_chat, normalize
from .local import scratch
from .media import attachment, permitted, stage
from .storage import fingerprint


def enable(store):
    store.managed = True
    store.media.mkdir(exist_ok=True, mode=0o700)
    # Восстанавливаем незавершённые переносы, не затрагивая посторонние файлы.
    with store.tx() as db:
        db.execute("""INSERT OR IGNORE INTO garbage SELECT name FROM incoming
           WHERE name NOT IN (SELECT name FROM assets)""")
        db.execute("DELETE FROM incoming")


def allowed(portal, uid, cid):
    if cid not in portal.roster.scopes[uid]:
        raise PermissionError
    portal.gate.active(uid)
    if cid > 0:
        portal.gate.active(cid)


def fits(store, db, cid, size):
    q = store.quota(db)
    if q["used"] + size <= q["limit"]:
        return True
    db.execute("UPDATE profile SET blocked=1")
    db.execute("UPDATE watch SET gap='quota' WHERE chat=?", (cid,))
    return False


async def capture(portal, uid):
    """Один элемент за проход, под блокировками профиля и тяжёлых операций."""
    api, store = portal.profiles[uid]
    with store.tx() as db:
        row = db.execute(
            """SELECT p.chat,p.mid,h.seq,e.body FROM pending_media p
            JOIN heads h USING(chat,mid) JOIN events e ON e.seq=h.seq
            JOIN watch w ON w.chat=p.chat
            WHERE h.status='visible' AND p.retry<=? AND
            json_extract(CAST(e.body AS TEXT),'$.sent')>=w.since
            ORDER BY p.retry,h.seq LIMIT 1""",
            (int(time.time()),),
        ).fetchone()
        if not row and store.retained_chats:
            row = db.execute(
                """SELECT a.chat,a.mid,h.seq,e.body FROM approved_copies a
                 JOIN heads h USING(chat,mid) JOIN events e ON e.seq=h.seq JOIN watch w ON w.chat=a.chat
                 WHERE a.verified=0 AND a.retry<=? AND h.status='visible'
                 AND json_extract(CAST(e.body AS TEXT),'$.kind')='messageText'
                 AND json_extract(CAST(e.body AS TEXT),'$.sent')>=w.since
                 ORDER BY a.retry,h.seq LIMIT 1""",
                (int(time.time()),),
            ).fetchone()
        if not row:
            return False
        cid, mid, seq, body = row
        db.execute(
            "UPDATE approved_copies SET retry=? WHERE chat=? AND mid=?",
            (int(time.time()) + 60, cid, mid),
        )
        db.execute(
            "UPDATE pending_media SET retry=? WHERE chat=? AND mid=?",
            (int(time.time()) + 60, cid, mid),
        )
    allowed(portal, uid, cid)
    try:
        await check_chat(api, cid)
        raw = await api.call("getMessage", chat_id=cid, message_id=mid)
        if (raw["chat_id"], raw["id"]) != (cid, mid):
            raise PermissionError
        if not await permitted(api, raw):
            store.apply(
                {"@type": "updateMessageEphemeralContent", "chat_id": cid, "message_id": mid}
            )
            return False
        m = normalize(raw)
        saved = json.loads(body)
        if (m.kind, m.text, m.sent) != (saved["kind"], saved["text"], saved["sent"]):
            store.apply({"@type": "updateNewMessage", "message": raw}, verified=True)
            return False
        if cid in store.retained_chats:
            with store.tx() as db:
                db.execute(
                    """UPDATE approved_copies SET verified=1 WHERE chat=? AND mid=?
                AND EXISTS (SELECT 1 FROM heads WHERE chat=? AND mid=? AND seq=? AND status='visible')""",
                    (cid, mid, cid, mid, seq),
                )
        if m.kind == "messageText":
            return True
        content = raw["content"]
        parts = {"asset": attachment(content)}
        if m.kind == "messagePhoto" and content.get("video"):
            parts["live_asset"] = attachment({"@type": "messageVideo", "video": content["video"]})
        if any(not info or info[0].get("size", 0) <= 0 for info in parts.values()):
            return False
        size = sum(info[0]["size"] for info in parts.values())
        with store.tx() as db:
            if not fits(store, db, cid, size):
                return False
        store.plan.space(
            store.root, size + max(info[0]["size"] for info in parts.values()) + 131072
        )
        with scratch(store.root, "stage") as tmp:
            files = []
            for key in parts:
                source, _ = await stage(api, store, raw, Path(tmp), live=key == "live_asset")
                if not source:
                    return False
                with source.open("rb+") as stream:
                    os.fsync(stream.fileno())
                    digest, length = await asyncio.to_thread(fingerprint, stream)
                if length != parts[key][0]["size"]:
                    return False
                files.append((source, key, uuid4().hex + source.suffix, length, digest))
            await check_chat(api, cid)
            if not await permitted(api, raw):
                store.apply(
                    {"@type": "updateMessageEphemeralContent", "chat_id": cid, "message_id": mid}
                )
                return False
            allowed(portal, uid, cid)
            with store.tx() as db:
                if not db.execute(
                    """SELECT 1 FROM heads h JOIN watch w USING(chat)
                  JOIN pending_media p USING(chat,mid)
                  WHERE h.chat=? AND h.mid=? AND h.seq=? AND w.since<=?""",
                    (cid, mid, seq, m.sent),
                ).fetchone():
                    return False
                if not fits(store, db, cid, sum(f[3] for f in files)):
                    return False
                store.plan.space(store.root, 131072)
                for _, _, name, _, _ in files:
                    if store.asset_path(name).exists():
                        raise FileExistsError(name)
                    db.execute("INSERT INTO incoming VALUES(?)", (name,))
                # Удерживается блокировка профиля. При сбое журнал останется до запуска.
                db.commit()
                db.execute("BEGIN IMMEDIATE")
                for source, key, name, length, digest in files:
                    os.replace(source, store.asset_path(name))
                    db.execute("DELETE FROM incoming WHERE name=?", (name,))
                    db.execute(
                        "INSERT INTO assets VALUES(?,?,?,?,?,?)",
                        (cid, mid, key, name, length, digest),
                    )
                db.execute("DELETE FROM pending_media WHERE chat=? AND mid=?", (cid, mid))
                db.execute("UPDATE profile SET generation=generation+1")
            return True
    except ProtectedChat:
        with store.tx() as db:
            store.purge_chat(db, cid)
        return False
