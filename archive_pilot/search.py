"""Поиск без объединения клиентских сессий или общего индекса переписки."""

import time

from .accounts import audit, integer, line, notice
from .errors import ApiError
from .history import check_chat, normalize
from .journal import archived_page, fields, info, read_item
from .media import permitted
from .presentation import comparison
from .td import TelegramError


async def page(api, store, cid, query, source, before, limit, compare):
    entries = []

    def add(m, raw):
        hit = fields(m) | {"retained": raw is None}
        if compare and raw is not None:
            hit["comparison"] = comparison(raw, m)
        entries.append(hit)

    if source == "archive":
        rows = archived_page(store, cid, before, query, limit + 1)
        for row in rows[:limit]:
            try:
                m, raw = await read_item(api, store, cid, row["mid"])
            except ApiError:
                continue
            if query.casefold() in m.text.casefold():
                add(m, raw)
        cursor = rows[limit - 1]["mid"] if len(rows) > limit else 0
    else:
        response = await api.call(
            "searchChatMessages",
            chat_id=cid,
            from_message_id=before,
            query=query,
            offset=0,
            limit=limit + 1,
        )
        messages = response["messages"]
        seen = set()
        cursor = 0
        for raw in messages:
            if raw["chat_id"] != cid:
                raise PermissionError
            mid = raw["id"]
            if mid in seen or before and mid >= before:
                continue
            seen.add(mid)
            if len(seen) > limit:
                break
            cursor = mid
            if await permitted(api, raw):
                add(normalize(raw), raw)
        if len(messages) < limit + 1 and not response.get("next_from_message_id"):
            cursor = 0
    with store.tx() as db:
        for hit in entries:
            hit.update(info(db, cid, hit["id"]), chat=cid, mid=hit["id"])
    return entries, cursor


async def search(portal, token, app, p):
    query = line(p["query"], 200)
    source = p.get("source", "archive")
    all_profiles = p.get("all", False)
    offset = integer(p.get("offset", 0), 0, 2**31 - 1)
    if source not in ("archive", "telegram") or type(all_profiles) is not bool:
        raise ApiError("bad_search", "Выберите поиск по Telegram или архиву.")
    if all_profiles and (app.actor != portal.roster.admin or not portal.roster.developer_mode):
        raise PermissionError
    targets = tuple(portal.profiles) if all_profiles else (app.store.owner,)
    key = (query, source, targets, offset)
    if offset and (
        not app.search_page or app.search_page[0] != key or app.search_page[2] < time.monotonic()
    ):
        raise ApiError("search_expired", "Запустите поиск заново.", 409)
    previous = app.search_page[1] if offset else {}
    more = {}
    groups = []
    epochs = {}
    # Один запрос не удерживает одновременно блокировки нескольких профилей.
    limit = max(1, min(10, 100 // sum(len(portal.roster.scopes[k]) for k in targets)))
    for uid in targets:
        if portal.current(token) is not app:
            raise PermissionError
        api, store = portal.profiles[uid]
        group = dict(account_id=uid, name=str(uid), status="unavailable", hits=[])
        groups.append(group)
        try:
            epoch = portal.gate.subject(token, uid)
        except PermissionError:
            continue
        if not getattr(api, "ready", True) or not portal.locks[uid].acquire(False):
            continue
        try:
            me = await api.call("getMe")
            if me["id"] != uid:
                continue
            group.update(name=me.get("first_name") or str(uid), status="ok")
            if uid != app.actor:
                with store.tx() as db:
                    audit(db, app.actor, "search_" + source, uid)
                    notice(db, "Администратор выполнил поиск по вашему профилю")
            prefs = portal.accounts[uid].preferences()
            epochs[uid] = epoch
            for cid in portal.roster.scopes[uid]:
                if offset and (uid, cid) not in previous:
                    continue
                try:
                    if cid > 0:
                        epochs[cid] = portal.gate.active(cid)
                    chat = await check_chat(api, cid)
                    title = prefs.get(cid, {}).get("title") or chat.get("title") or str(cid)
                    hits, cursor = await page(
                        api,
                        store,
                        cid,
                        query,
                        source,
                        previous.get((uid, cid), 0),
                        limit,
                        all_profiles,
                    )
                    if cid in getattr(api, "denied_chats", ()):
                        raise PermissionError
                    group["hits"].extend(hit | {"title": title} for hit in hits)
                    if cursor:
                        more[uid, cid] = cursor
                except (PermissionError, TelegramError, TimeoutError, ApiError):
                    group["status"] = "partial"
            group["hits"].sort(key=lambda row: (row["date"], row["mid"]), reverse=True)
        except (PermissionError, TelegramError, TimeoutError):
            group.update(hits=[], status="unavailable")
        finally:
            portal.locks[uid].release()
    if portal.current(token) is not app or any(
        portal.gate.active(k) != v for k, v in epochs.items()
    ):
        raise PermissionError
    app.search_page = (
        ((query, source, targets, offset + 1), more, time.monotonic() + 300) if more else None
    )
    return dict(groups=groups, more=bool(more), next=offset + 1)
