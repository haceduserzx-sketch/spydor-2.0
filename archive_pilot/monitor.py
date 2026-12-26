"""Контрольная сверка дополняет поток событий, без имитации открытия чата."""

import asyncio
import time

from .history import ProtectedChat, check_chat, pages
from .td import TelegramError


async def watch(client, store, export, seconds=0, interval=120):
    async def run(fn, *args):
        return await asyncio.to_thread(fn, *args)

    deadline = time.monotonic() + seconds if seconds else float("inf")
    chats = {r["chat"]: r for r in (await run(store.status))["watch"]}
    if not chats:
        raise ValueError("Сначала добавьте диалог")
    active = set()
    kinds = {
        "updateNewMessage",
        "updateMessageEdited",
        "updateMessageInteractionInfo",
        "updateMessageContent",
        "updateMessageEphemeralContent",
        "updateDeleteMessages",
        "updateChatHasProtectedContent",
        "updateChatMessageAutoDeleteTime",
    }

    async def handle(obj):
        if obj["@type"] not in kinds:
            return
        cid = obj.get("message", obj).get("chat_id")
        if cid in active:
            if await run(store.apply, obj) == "protected":
                active.discard(cid)
                print("Защита диалога. Наблюдение остановлено", cid)

    client.handler = handle
    check_at = 0
    notify_at = 0
    try:
        for cid in chats:
            try:
                await check_chat(client, cid)
                active.add(cid)
            except ProtectedChat:
                await run(
                    store.apply,
                    {
                        "@type": "updateChatHasProtectedContent",
                        "chat_id": cid,
                        "has_protected_content": True,
                    },
                )
            except (PermissionError, TelegramError):
                await run(store.mark, cid, "access")
                print("Не удалось проверить доступ к диалогу", cid, flush=True)
        if not active:
            raise RuntimeError("Нет доступных диалогов для мониторинга")
        while active and time.monotonic() < deadline:
            if time.monotonic() >= check_at:
                for cid in list(active):
                    cursor = chats[cid]
                    start = max(cursor["since"], (cursor["checked"] or 0) - 300)
                    began = int(time.time())
                    try:
                        async for pack, note in pages(
                            client, cid, start, max_pages=store.plan.max_pages
                        ):
                            if note == "boundary":
                                await run(store.mark, cid, "unconfirmed boundary")
                            for raw in pack:
                                state = await run(
                                    store.apply, {"@type": "updateNewMessage", "message": raw}, True
                                )
                                if state == "full":
                                    break
                            else:
                                continue
                            break
                        else:
                            cursor["checked"] = began
                            await run(store.mark, cid, None, began)
                    except ProtectedChat:
                        await handle(
                            {
                                "@type": "updateChatHasProtectedContent",
                                "chat_id": cid,
                                "has_protected_content": True,
                            }
                        )
                    except (TimeoutError, RuntimeError) as error:
                        await run(store.mark, cid, "incomplete")
                        if not isinstance(error, TelegramError) or error.code != 429:
                            raise
                        break
                check_at = time.monotonic() + interval
            if time.monotonic() >= notify_at:
                q = await run(store.status, True)
                if q["warning"]:
                    print(
                        f"Квота {q['percent']}%. Проверьте выгрузку или увеличьте объём.",
                        "Есть пропуски!" if q["blocked"] else "",
                        flush=True,
                    )
                if q["auto_due"]:
                    try:
                        result = await run(export, store, True)
                        print("Автовыгрузка проверена", result, flush=True)
                    except (OSError, ValueError) as exc:
                        print("Автовыгрузка не подтверждена. Данные сохранены.", exc, flush=True)
                        notify_at = time.monotonic() + 60
                        continue
                notify_at = time.monotonic() + 5
            await client.poll()
    finally:
        client.handler = None
