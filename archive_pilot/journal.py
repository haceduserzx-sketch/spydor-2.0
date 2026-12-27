"""Чтение версий и разрешённых архивных копий внутри одного профиля."""

import json

from .accounts import audit, integer
from .errors import ApiError
from .history import Message, check_chat, disappearing, normalize
from .media import permitted
from .presentation import comparison, display
from .td import TelegramError


def configure(store, chats):
    store.retained_chats = frozenset(chats)
    with store.tx() as db:
        db.execute("CREATE TABLE IF NOT EXISTS retention_policy(chat INTEGER PRIMARY KEY)")
        old = {r[0] for r in db.execute("SELECT chat FROM retention_policy")}
        for cid in old - store.retained_chats:
            # При отзыве согласия старые копии нельзя открыть через список ZIP.
            db.execute(
                """UPDATE deliveries SET revoked=1 WHERE removed IS NULL AND EXISTS
                  (SELECT 1 FROM json_each(deliveries.scope) WHERE value=?)""",
                (cid,),
            )
            ids = db.execute(
                "SELECT mid FROM heads WHERE chat=? AND status='retained'", (cid,)
            ).fetchall()
            for (mid,) in ids:
                store.hide(db, cid, mid, "deleted")
            db.execute("DELETE FROM approved_copies WHERE chat=?", (cid,))
        if old != store.retained_chats:
            db.execute("DELETE FROM retention_policy")
            db.executemany("INSERT INTO retention_policy VALUES(?)", [(cid,) for cid in chats])


def retained(store, cid, mid):
    if cid not in store.retained_chats:
        return False
    with store.tx() as db:
        return bool(
            db.execute(
                """SELECT 1 FROM heads JOIN approved_copies USING(chat,mid)
                 WHERE chat=? AND mid=? AND status='retained' AND verified=1""",
                (cid, mid),
            ).fetchone()
        )


def archived_page(store, cid, before, query, limit):
    with store.tx() as db:
        # SQLite NOCASE не учитывает кириллицу. Запрос не подставляется в SQL.
        needle = query.casefold()
        db.create_function("matches", 1, lambda text: needle in text.casefold())
        return db.execute(
            """SELECT h.mid,h.status,e.body FROM heads h JOIN events e ON e.seq=h.seq
          WHERE h.chat=? AND (h.status='visible' OR (h.status='retained' AND ?))
          AND h.mid<? AND (?='' OR matches(json_extract(CAST(e.body AS TEXT),'$.text')))
          ORDER BY h.mid DESC LIMIT ?""",
            (cid, cid in store.retained_chats, before or 2**53, query, limit),
        ).fetchall()


def info(db, cid, mid):
    parts = {r[0] for r in db.execute("SELECT part FROM assets WHERE chat=? AND mid=?", (cid, mid))}
    count = db.execute(
        """SELECT count(*) FROM events WHERE chat=? AND mid=? AND body IS NOT NULL
       AND kind!='reactions'""",
        (cid, mid),
    ).fetchone()[0]
    return dict(local="asset" in parts, live_local="live_asset" in parts, versions=count)


def enrich(store, cid, rows):
    with store.tx() as db:
        for mid, row in rows.items():
            if row.get("restricted"):
                temp = row["temporary"]
                row.setdefault("reason", "ephemeral_restricted" if temp else "restricted")
                row.setdefault(
                    "message",
                    "Одноразовый или исчезающий материал. Откройте в Telegram."
                    if temp
                    else "Сообщение недоступно для сохранения.",
                )
                continue
            row.update(info(db, cid, mid))
            head = db.execute(
                "SELECT edited FROM heads WHERE chat=? AND mid=?", (cid, mid)
            ).fetchone()
            if head:
                row["edited"] = max(row["edited"], head[0])


def fields(m):
    return dict(id=m.mid, text=m.text, kind=m.kind, date=m.sent, out=m.outgoing, **display(m))


async def read_item(api, store, cid, mid):
    if retained(store, cid, mid):
        with store.tx() as db:
            row = db.execute(
                """SELECT body FROM heads JOIN events USING(seq,chat,mid)
                     WHERE chat=? AND mid=? AND status='retained'""",
                (cid, mid),
            ).fetchone()
            if row:
                return Message(**json.loads(row[0])), None
        raise PermissionError
    try:
        raw = await api.call("getMessage", chat_id=cid, message_id=mid)
    except TelegramError as exc:
        if exc.code not in (400, 404):
            raise
        raise ApiError(
            "message_missing", "Сообщение недоступно, подтверждённой копии нет.", 404
        ) from exc
    if not raw or (raw.get("chat_id"), raw.get("id")) != (cid, mid):
        raise PermissionError
    if disappearing(raw):
        raise ApiError(
            "ephemeral_restricted", "Одноразовый материал доступен только в Telegram.", 403
        )
    if not await permitted(api, raw):
        raise ApiError("restricted", "Telegram не разрешает доступ к материалу.", 403)
    return normalize(raw), raw


async def inspect_item(app, p, developer):
    cid = p["chat"]
    mid = integer(p["mid"], 1, 2**53 - 1)
    offset = integer(p.get("offset", 0), 0, 2**31 - 1)
    await check_chat(app.api, cid)
    current, raw = await read_item(app.api, app.store, cid, mid)
    result = dict(current=fields(current), retained=raw is None, status="ok")
    with app.store.tx() as db:
        result.update(info(db, cid, mid))
        result["versions"] = []
        rows = db.execute(
            """SELECT body,received,kind FROM events WHERE chat=? AND mid=?
          AND body IS NOT NULL AND kind!='reactions' ORDER BY seq DESC LIMIT 31 OFFSET ?""",
            (cid, mid, offset),
        ).fetchall()
        for row in rows[:30]:
            m = Message(**json.loads(row["body"]))
            stamp = m.edited or (
                row["received"] // 1_000_000_000 if row["kind"] == "content" else m.sent
            )
            result["versions"].append(fields(m) | {"date": stamp})
        result.update(more=len(rows) > 30, next=offset + len(result["versions"]))
        head = db.execute(
            """SELECT body FROM heads JOIN events USING(chat,mid,seq)
                WHERE chat=? AND mid=? AND status IN ('visible','retained')""",
            (cid, mid),
        ).fetchone()
        if head:
            last = Message(**json.loads(head[0]))
            if (last.kind, last.text) != (current.kind, current.text):
                result["status"] = "changed"
        if developer:
            audit(db, app.actor, "inspect", cid)
            if raw is not None:
                result["comparison"] = comparison(raw, current)
    app.inspected = (cid, mid)
    return result
