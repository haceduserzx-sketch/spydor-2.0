"""Закрытая бета. Управляемая оператором загрузка отдельных профилей TDLib."""

import argparse
import asyncio
import os
import sqlite3
import ssl
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path

from .accounts import notice
from .capture import capture
from .config import Plan
from .download import Delivery, serve
from .export import snapshot
from .gate import Roster
from .history import (
    check_chat,
    disappearing,
    restricted_basic_group,
    restricted_supergroup,
)
from .local import home, recover_scratch, scratch, single_instance
from .portal import Portal
from .stand import Credentials, SetupError, check_origin, check_tls
from .store import Store
from .td import Client, Native, parameters

EVENTS = {
    "updateNewMessage",
    "updateMessageContent",
    "updateMessageEdited",
    "updateDeleteMessages",
    "updateMessageInteractionInfo",
    "updateMessageEphemeralContent",
    "updateChatHasProtectedContent",
    "updateChatMessageAutoDeleteTime",
}


def updates(portal, uid):
    acc = portal.accounts[uid]
    store = acc.store
    api = portal.profiles[uid][0]

    async def accept(update):
        kind = update["@type"]
        if kind in ("updateSupergroup", "updateBasicGroup"):
            basic = kind == "updateBasicGroup"
            group = update["basic_group" if basic else "supergroup"]
            chats = api.basic_group_chats if basic else api.supergroup_chats
            cid = chats.get(group["id"])
            if cid not in portal.roster.scopes[uid]:
                return
            restricted = restricted_basic_group if basic else restricted_supergroup
            if not restricted(group):
                return
            # Не делаем вложенный запрос в TDLib. Отзываем допуск до повторного запуска.
            api.denied_chats.add(cid)
            api.approved_groups.discard(cid)
            kind = "updateChatHasProtectedContent"
            update = {"@type": kind, "has_protected_content": True, "chat_id": cid}
        if kind == "updateMessageSendSucceeded":
            kind = "updateNewMessage"
            update = {"@type": kind, "message": update["message"]}
        if kind not in EVENTS:
            return
        if kind == "updateMessageContent" and disappearing(
            {"content": update.get("new_content", {})}
        ):
            # Даже после блокировки или остановки наблюдения снимаем копию с выдачи.
            kind = "updateMessageEphemeralContent"
            update = {
                "@type": kind,
                "chat_id": update["chat_id"],
                "message_id": update["message_id"],
            }
        cid = update.get("message", update).get("chat_id")
        if cid not in portal.roster.scopes[uid]:
            return
        destructive = kind in (
            "updateDeleteMessages",
            "updateChatHasProtectedContent",
            "updateChatMessageAutoDeleteTime",
            "updateMessageEphemeralContent",
        )
        if not destructive and cid in getattr(api, "denied_chats", ()):
            return
        if not destructive and (
            acc.state()["blocked"] or (cid > 0 and portal.accounts[cid].state()["blocked"])
        ):
            return
        if kind in (
            "updateDeleteMessages",
            "updateChatHasProtectedContent",
            "updateChatMessageAutoDeleteTime",
            "updateMessageEphemeralContent",
            "updateMessageContent",
        ):
            for app in list(portal.views.values()):
                if app.store == store:
                    app.delivery.tickets.clear()
                    app.cache.clear()
            if (
                (kind == "updateDeleteMessages" and not update.get("from_cache"))
                or kind == "updateMessageEphemeralContent"
                or update.get("has_protected_content")
                or update.get("message_auto_delete_time")
            ):
                with store.tx() as db:
                    db.execute(
                        """UPDATE deliveries SET revoked=1 WHERE removed IS NULL AND EXISTS
                       (SELECT 1 FROM json_each(deliveries.scope) WHERE value=?)""",
                        (cid,),
                    )
        watching = any(row["chat"] == cid for row in store.status()["watch"])
        if not watching and not destructive:
            return
        state = store.apply(update)
        if not watching:
            return
        if acc.state()["notify"] and (
            state or kind == "updateDeleteMessages" and not update.get("from_cache")
        ):
            titles = {
                "updateNewMessage": "Новое сообщение",
                "updateMessageEdited": "Изменение",
                "updateMessageContent": "Изменение",
                "updateDeleteMessages": "Удаление",
                "updateMessageInteractionInfo": "Изменение реакций",
            }
            with store.tx() as db:
                notice(
                    db,
                    f"Чат {cid} · "
                    + (
                        "Квота исчерпана" if state == "full" else titles.get(kind, "Доступ изменён")
                    ),
                )

    return accept


async def idle(portal):
    next_check = 0
    next_media = {}
    while True:
        check = time.monotonic() >= next_check
        if check:
            next_check = time.monotonic() + 30
            await asyncio.to_thread(portal.sweep)
        for uid, (api, store) in portal.profiles.items():
            guard = portal.locks[uid]
            if not guard.acquire(False):
                continue
            try:
                if not api.ready:
                    continue
                await api.poll(immediate=True)
                if time.monotonic() >= next_media.get(uid, 0) and portal.heavy.acquire(False):
                    try:
                        next_media[uid] = time.monotonic() + 1
                        if not portal.accounts[uid].state()["blocked"]:
                            if await capture(portal, uid):
                                next_media[uid] = 0
                    finally:
                        portal.heavy.release()
                if not check or portal.accounts[uid].state()["blocked"]:
                    continue
                q = store.status(True)
                if q["warning"]:
                    with store.tx() as db:
                        notice(db, f"Архив заполнен на {q['percent']}%")
                if q["auto_due"] and portal.heavy.acquire(False):
                    try:
                        with store.tx() as db:
                            chats = [r[0] for r in db.execute("SELECT DISTINCT chat FROM heads")]
                        for cid in chats:
                            if cid not in portal.roster.scopes[uid]:
                                raise PermissionError
                            if cid > 0:
                                portal.gate.active(cid)
                            await check_chat(api, cid)
                        dest = portal.vaults[uid]
                        name = await asyncio.to_thread(snapshot, store, dest, True)
                        with store.tx() as db:
                            notice(db, "Проверен автоматический снимок " + name)
                    finally:
                        portal.heavy.release()
            except (OSError, RuntimeError, ValueError, sqlite3.Error) as err:
                print("Проверка профиля", uid, type(err).__name__, flush=True)
            finally:
                guard.release()
        await asyncio.sleep(0.05)


async def run(args):
    roster = Roster.read(args.roster)
    plan = Plan.load(args.config)
    check_stand = getattr(args, "check_stand", False)
    if check_stand and not args.origin:
        raise SetupError("Укажите --origin для проверки стенда")
    if args.origin:
        check_origin(args.origin)
    if not 1 <= args.port <= 65535:
        raise SetupError("Некорректный порт")
    if args.cert or args.key or not args.check:
        if not (args.cert and args.key):
            raise SetupError("Нужны --cert и --key")
        try:
            check_tls(args.cert, args.key, handshake=check_stand)
        except (ssl.SSLError, OSError):
            raise SetupError("Проверьте внутренний сертификат, ключ и SAN localhost") from None
    base = home() / "closed-beta"
    disk = next(p for p in (base, *base.parents) if p.is_dir())
    plan.space(disk, 5_000_000 * len(roster.scopes))
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if not args.check:
        credentials = Credentials.load(
            roster.scopes,
            getattr(args, "private", None) or os.environ.get("SPYDOR_PRIVATE"),
            interactive=interactive and not check_stand,
        )
    if args.check or check_stand:
        print(
            f"Профилей {len(roster.scopes)}, разрешённых связей {sum(map(len, roster.scopes.values()))}, "
            f"квота {plan.base} байт, резерв {plan.reserve + plan.shared_margin} байт. "
            f"Разработчик {'включён' if roster.developer_mode else 'выключен'}. "
            f"Привязка 127.0.0.1:{args.port}. "
            f"TLS {'проверена пара' if args.cert else 'пара не указана'}. "
            f"{'Локальный TLS и заполнение секретов проверены. ' if check_stand else ''}"
            "Без входа и запуска сервера."
        )
        return
    credentials.clear_environment()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    async with AsyncExitStack() as stack:
        stack.enter_context(single_instance(base))
        recover_scratch(base)
        temp = stack.enter_context(scratch(base, "messenger"))
        profiles = {}
        for uid, dialogs in roster.scopes.items():
            store = Store(base / str(uid), uid, plan)
            plan.space(base, 5_000_000)
            recover_scratch(store.root)
            print("Профиль TDLib", uid, flush=True)
            api = Client(Native())
            stack.push_async_callback(api.close)
            await api.login(
                parameters(
                    store.root,
                    api_id=credentials.api_id,
                    api_hash=credentials.api_hash,
                    password=credentials.db_keys[uid],
                ),
                uid,
                interactive=interactive,
            )
            api.approved_groups = {cid for cid in dialogs if cid < 0}
            for cid in dialogs:
                chat = await check_chat(api, cid)
                if chat["type"]["@type"] == "chatTypeSupergroup":
                    api.supergroup_chats[chat["type"]["supergroup_id"]] = cid
                elif chat["type"]["@type"] == "chatTypeBasicGroup":
                    api.basic_group_chats[chat["type"]["basic_group_id"]] = cid
            profiles[uid] = (api, store)
        portal = Portal(roster, profiles, credentials.bot_token, temp)
        del credentials
        stack.callback(portal.close)
        for uid, (api, store) in profiles.items():
            api.handler = updates(portal, uid)
        with serve(
            Delivery(0, temp),
            args.cert,
            args.key,
            portal=portal,
            port=args.port,
            origin=args.origin,
        ):
            print("Закрытый вход Mini App", portal.origin, flush=True)
            await idle(portal)


def main():
    parser = argparse.ArgumentParser(description="Закрытая бета Spydor")
    parser.add_argument("--roster", type=Path, required=True)
    parser.add_argument(
        "--config", type=Path, default=Path(__file__).resolve().parent.parent / "pilot.toml"
    )
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument(
        "--check",
        action="store_true",
        help="Проверить настройки и резерв без входа и запуска сервера",
    )
    checks.add_argument(
        "--check-stand",
        action="store_true",
        help="Проверить также локальный TLS и заполнение секретов офлайн",
    )
    parser.add_argument("--private", type=Path, help="Локальный файл секретов TOML вне проекта")
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--origin", help="Доверенный HTTPS origin закрытого прокси")
    if os.name != "nt":
        os.umask(0o077)
    try:
        asyncio.run(run(parser.parse_args()))
    except KeyboardInterrupt:
        print("Сеансы закрыты")
    except SetupError as error:
        print("Настройки стенда.", error)
        raise SystemExit(1) from None
    except Exception as error:
        print("Ошибка запуска закрытой беты", type(error).__name__)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
