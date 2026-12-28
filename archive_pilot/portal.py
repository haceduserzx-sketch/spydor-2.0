"""Маршрутизация закрытой беты. Субъект определяется только проверенным входом."""

import asyncio
import json
import os
import secrets
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .accounts import Account, audit, integer, line, notice, now
from .capture import enable
from .convert import convert
from .errors import UNFINISHED, ApiError, unsupported
from .export import check_snapshot, snapshot, verify
from .gate import Gate
from .history import SponsoredChannel, check_chat, normalize
from .issued import periods, reissue
from .jobs import Jobs, avatar, day, make_plan, part_range
from .journal import configure, inspect_item
from .library import media_request
from .media import permitted, stage, sticker_thumbnail
from .messenger import Messenger
from .presentation import comparison
from .search import search
from .stars import ACTIONS as BILLING_ACTIONS
from .stars import Billing
from .storage import Vault


class Portal:
    def __init__(self, roster, profiles, token, root):
        if set(roster.scopes) != set(profiles) or any(
            uid != db.owner for uid, (_, db) in profiles.items()
        ):
            raise ValueError("Ожидается отдельный профиль каждого участника")
        self.roster = roster
        self.accounts = {k: Account(s) for k, (_, s) in profiles.items()}
        self.billing = Billing(self.accounts, roster.admin)
        self.gate = Gate(roster, self.accounts, token)
        self.profiles = profiles
        self.locks = {k: threading.RLock() for k in profiles}
        self.views = {}
        self.root = Path(root)
        self.heavy = threading.BoundedSemaphore(1)
        self.jobs = Jobs(self.heavy)
        self.origin = None
        self.mutex = threading.RLock()
        self.retired = set()
        self.vaults = {}
        for uid, (_, store) in profiles.items():
            enable(store)
            configure(store, roster.retained_chats.get(uid, ()))
            self.vaults[uid] = Vault(store)
            self.import_receipts(store, self.vaults[uid])
            self.vaults[uid].expire()

    @staticmethod
    def import_receipts(store, vault):
        # У старых снимков нет достоверного времени получения. Срок не запускаем.
        with store.tx() as db:
            for name, digest, size in db.execute("""SELECT name,digest,size FROM receipts
                   WHERE name NOT IN (SELECT name FROM deliveries)""").fetchall():
                try:
                    meta = verify(vault, name, (digest, size))
                    if meta["type"] != "snapshot" or meta["owner"] != store.owner:
                        continue
                    with (
                        ZipFile(vault.path(name)) as archive,
                        archive.open("events.jsonl") as stream,
                    ):
                        scope = {json.loads(line)["chat"] for line in stream}
                    if scope:
                        vault.register(db, name, digest, size, scope)
                except (OSError, ValueError, KeyError, BadZipFile):
                    continue

    def close(self):
        self.jobs.close()
        for app in self.views.values():
            app.delivery.tickets.clear()

    def retire(self, app):
        app.delivery.tickets.clear()
        self.retired.add(app)
        if app in self.jobs.current:
            self.jobs.current[app]["stop"].set()

    def sweep(self):
        """Отзыв ссылок немедленный, уборка — под блокировкой владельца."""
        for uid, vault in self.vaults.items():
            if self.locks[uid].acquire(False):
                try:
                    self.billing.tick(uid)
                    vault.expire()
                except (OSError, sqlite3.Error):
                    # Отказ диска не должен останавливать уборку других профилей.
                    continue
                finally:
                    self.locks[uid].release()
        with self.mutex:
            for token, app in list(self.views.items()):
                try:
                    self.current(token)
                except PermissionError:
                    self.retire(app)
                    self.views.pop(token, None)
            for app in list(self.retired) + list(self.views.values()):
                guard = self.locks[app.store.owner]
                if not guard.acquire(False):
                    continue
                try:
                    if self.jobs.current.get(app, {}).get("running") or app.uncertain:
                        continue
                    folder = app.dest.root
                    if folder.is_symlink() or folder.resolve().parent != self.root.resolve():
                        continue
                    if app in self.retired:
                        if folder.exists():
                            shutil.rmtree(folder)
                        self.jobs.current.pop(app, None)
                        self.retired.discard(app)
                        continue
                    keep = set()
                    for url, record in list(app.delivery.tickets.items()):
                        if record[1] <= time.monotonic():
                            app.delivery.tickets.pop(url, None)
                            app.trusted_download.pop(url, None)
                        else:
                            keep.add(record[0])
                    if app.pending and app.pending[1] <= time.monotonic():
                        app.discard()
                    if app.file and not app.pending and app.upload_until <= time.monotonic():
                        app.discard()
                    if app.clip:
                        keep.add(app.clip[1])
                    if app.file:
                        keep.add(app.file[1])
                    for source, target in list(app.trusted_download.items()):
                        if isinstance(source, Path):
                            if target in keep:
                                keep.add(source)
                            else:
                                app.trusted_download.pop(source, None)
                    for path in folder.rglob("*"):
                        if (
                            path.is_file()
                            and path not in keep
                            and path.resolve().is_relative_to(folder)
                        ):
                            path.unlink(missing_ok=True)
                    app.cache = {k: v for k, v in app.cache.items() if v in keep}
                except OSError:
                    continue  # Файл ещё открыт загрузчиком. Повторить на следующем проходе.
                finally:
                    guard.release()

    def login(self, raw):
        token = self.gate.login(raw)
        uid = self.gate.viewer(token)
        with self.mutex:
            for key, app in list(self.views.items()):
                if app.actor == uid:
                    self.retire(app)
                    self.views.pop(key, None)
            self.switch(token, uid)
        return token

    def switch(self, token, target):
        actor = self.gate.viewer(token)
        epoch = self.gate.subject(token, target)
        api, store = self.profiles[target]
        old = self.views.get(token)
        if old:
            if self.jobs.current.get(old, {}).get("running") or old.pending or old.uncertain:
                raise ValueError("Завершите текущую операцию")
            self.retire(old)
        chats = {cid: str(cid) for cid in self.roster.scopes[target]}
        app = Messenger(
            api,
            store,
            chats,
            self.root / secrets.token_hex(16),
            actor == target and self.roster.send,
        )
        app.delivery.origin = self.origin
        app.vault = self.vaults[target]
        app.delivery.vault = app.vault.root
        app.delivery.media = store.media.resolve()
        app.search_page = None
        app.search_lock = threading.Lock()
        app.epoch = epoch
        app.readonly = actor != target
        app.actor = actor
        app.plan = None
        app.challenge = None
        app.cache = {}
        app.trusted_download = {}
        self.views[token] = app
        if app.readonly:
            with store.tx() as db:
                audit(db, actor, "diagnostics", target)
                notice(db, "Администратор открыл ваш тестовый профиль в режиме диагностики")

    def current(self, token):
        app = self.views.get(token)
        if (
            not app
            or self.gate.subject(token, app.store.owner) != app.epoch
            or not getattr(app.api, "ready", True)
        ):
            raise PermissionError
        return app

    def find(self, token, path):
        try:
            app = self.current(token)
            cid = app.trusted_download.get(path)
            for subject in cid if isinstance(cid, tuple) else (cid,):
                if subject:
                    self.check_scope(app, subject)
            found = app.delivery.find(path)
            if found and found[0].parent == app.vault.root:
                with app.store.tx() as db:
                    app.vault.entry(db, found[0].name)
            return found
        except (PermissionError, KeyError):
            return None

    def streaming(self, token, path):
        # Полная проверка прав при GET и возобновлении. Во время чтения отзыв
        # удаляет сессию либо билет синхронно, без SQL-запроса на каждые 256 КиБ.
        with self.gate.lock:
            session = self.gate.sessions.get(token)
            app = self.views.get(token)
            ticket = app.delivery.tickets.get(path) if app else None
            return bool(
                session
                and ticket
                and getattr(app.api, "ready", True)
                and time.monotonic() < min(session[2], ticket[1])
            )

    def upload(self, token, stream, length, ext, primary=None):
        app = self.current(token)
        if app.readonly:
            raise PermissionError
        with self.locks[app.store.owner], self.heavy:
            if self.current(token) is not app:
                raise PermissionError
            self.check_scope(app, app.opened)
            return app.upload(stream, length, ext, primary)

    def admin(self, uid, p):
        if uid != self.roster.admin:
            raise PermissionError
        action = p["action"]
        if action == "members":
            entries = []
            for key, acc in self.accounts.items():
                state = acc.summary()
                entries.append(
                    dict(
                        id=key,
                        blocked=state["state"]["blocked"],
                        expires=state["state"]["expires"],
                        active=state["active"],
                        discount=state["state"]["discount"],
                        used=state["used"],
                        limit=state["limit"],
                    )
                )
            return {
                "members": entries,
                "active": sum(x["active"] for x in entries),
                "blocked": sum(x["blocked"] for x in entries),
            }
        if action == "broadcast":
            message = line(p["message"], 1000)
            group = p["group"]
            request = line(p["request"], 100)
            picks = p.get("ids", [])
            if (
                group not in ("all", "active", "expired", "selected")
                or not isinstance(picks, list)
                or any(type(v) is not int or v not in self.accounts for v in picks)
            ):
                raise ValueError
            sent = 0
            for target, acc in self.accounts.items():
                state = acc.state()
                active = state["expires"] > now()
                if (
                    state["blocked"]
                    or not state["notify"]
                    or (group == "selected" and target not in picks)
                    or (group == "active" and not active)
                    or (group == "expired" and active)
                ):
                    continue
                with acc.store.tx() as db:
                    notice(db, message, "broadcast:" + request)
                    sent += db.execute("SELECT changes()").fetchone()[0]
            return dict(delivered=sent)
        key = integer(p["target"], 1, 2**53 - 1)
        self.accounts[key].manage(uid, p)
        if p["op"] == "block":
            for app in list(self.views.values()):
                if key in (app.store.owner, app.actor) or key in app.dialogs:
                    app.delivery.tickets.clear()
                    state = self.jobs.current.get(app)
                    if state:
                        state["stop"].set()
        return {"ok": True}

    def request(self, token, p):
        viewer = self.gate.viewer(token)
        action = p["action"]
        if not isinstance(action, str):
            raise ApiError("invalid_action", "Нужна строка действия.")
        if action == "logout":
            with self.gate.lock:
                self.gate.sessions.pop(token, None)
            return {}
        if action == "switch":
            target = p.get("account_id", p.get("target"))
            if type(target) is not int or p.get("target", target) != target:
                raise PermissionError
            with self.mutex:
                with self.locks[self.views[token].store.owner]:
                    self.switch(token, target)
            return {"ok": True, "account_id": target}
        app = self.current(token)
        owner = app.store.owner
        if any(
            type(p.get(k, owner)) is not int or p.get(k, owner) != owner
            for k in ("account_id", "scope")
        ):
            raise PermissionError
        if action in ("members", "manage", "broadcast"):
            if app.readonly and action != "members":
                raise PermissionError
            return self.admin(viewer, p)
        if action == "search_all":
            if not app.search_lock.acquire(False):
                raise ApiError("search_busy", "Предыдущий поиск ещё не завершён.", 409)
            try:
                return asyncio.run(search(self, token, app, p))
            finally:
                app.search_lock.release()
        if action == "ping":
            return {"ok": True}
        if action == "job":
            return self.jobs.status(app)
        if action == "stop":
            if not self.jobs.current.get(app, {}).get("running"):
                raise ApiError("job_idle", "Нет активной выгрузки.", 409)
            self.jobs.current[app]["stop"].set()
            return {}
        if self.jobs.current.get(app, {}).get("running"):
            raise ValueError("Дождитесь выгрузки")
        with self.locks[owner]:
            if self.current(token) is not app:
                raise PermissionError
            result = asyncio.run(self.handle(token, app, p))
            if self.current(token) is not app:
                raise PermissionError
            return result

    def check_scope(self, app, cid):
        if (
            type(cid) is not int
            or cid not in app.dialogs
            or cid in getattr(app.api, "denied_chats", ())
        ):
            raise PermissionError
        if cid > 0:
            self.gate.active(cid)

    async def handle(self, token, app, p):
        op = p["action"]
        uid = app.store.owner
        acc = self.accounts[uid]
        developer = app.actor == self.roster.admin and self.roster.developer_mode
        if op in ("view_once", "unlocker", "antilock", "save_ephemeral"):
            unsupported(op)
        if op == "capabilities":
            return dict(
                account_id=uid,
                developer_mode=developer,
                readonly=app.readonly,
                todo=UNFINISHED,
                limits={"ephemeral": "telegram_only", "protected": "denied", "payments": "sandbox"},
                media=[
                    "document",
                    "photo",
                    "live_photo",
                    "video",
                    "round",
                    "audio",
                    "voice",
                    "animation",
                    "sticker",
                ],
            )
        if app.readonly and op not in (
            "list",
            "open",
            "history",
            "preview",
            "avatar",
            "diagnose",
            "read",
            "inspect",
            "local_media",
        ):
            raise PermissionError("Диагностика только для чтения")
        if op == "list":
            me = await app.api.call("getMe")
            if me["id"] != uid:
                raise PermissionError
            prefs = acc.preferences()
            dialogs = []
            unavailable = []
            for cid in app.dialogs:
                try:
                    self.check_scope(app, cid)
                    chat = await check_chat(app.api, cid)
                except SponsoredChannel:
                    unavailable.append(
                        dict(
                            chat=cid,
                            **ApiError(
                                "sponsored_channel", UNFINISHED["sponsored_channel"], 501
                            ).payload(),
                        )
                    )
                    continue
                except PermissionError:
                    continue
                title = chat.get("title") or str(cid)
                app.dialogs[cid] = title
                prefs_row = prefs.get(cid, {})
                dialogs.append(
                    dict(
                        id=cid,
                        kind="private"
                        if cid > 0
                        else "channel"
                        if chat["type"].get("is_channel")
                        else "group",
                        retained_allowed=cid in app.store.retained_chats,
                        unread=chat.get("unread_count", 0),
                        read_until=chat.get("last_read_outbox_message_id", 0),
                        muted=bool((chat.get("notification_settings") or {}).get("mute_for")),
                        title=prefs_row.get("title") or title,
                        original=title,
                        hidden=bool(prefs_row.get("hidden")) and not app.readonly,
                    )
                )
            return dict(
                dialogs=dialogs,
                unavailable=unavailable,
                account_id=uid,
                developer_mode=developer,
                accounts=[
                    dict(account_id=k, name=(me.get("first_name") if k == uid else "Профиль"))
                    for k, account in self.accounts.items()
                    if not account.state()["blocked"]
                ]
                if developer
                else [],
                owner=uid,
                actor=app.actor,
                name=me.get("first_name", ""),
                send=app.allow_send and not app.uncertain,
                quota=app.status(),
                demo=False,
                readonly=app.readonly,
                admin=app.actor == self.roster.admin,
            )
        if op == "profile":
            return acc.summary() | {
                "provider": self.billing.provider,
                "recurring_stars": app.store.plan.month_stars,
                "receipts": self.current_receipts(app),
                "disk": app.store.disk(app.dest.root),
            }
        if op == "deliveries":
            with app.store.tx() as db:
                rows = db.execute(
                    """SELECT name,size,digest,created,confirmed,scope FROM deliveries
                  WHERE revoked=0 AND removed IS NULL AND (confirmed IS NULL OR confirmed>?)
                  ORDER BY created DESC""",
                    (time.time() - app.vault.lifetime,),
                ).fetchall()
            items = []
            for row in rows:
                try:
                    for cid in json.loads(row["scope"]):
                        self.check_scope(app, cid)
                except PermissionError:
                    continue
                items.append(
                    dict(
                        name=row["name"],
                        size=row["size"],
                        digest=row["digest"],
                        created=row["created"],
                        expires=row["confirmed"] + app.vault.lifetime
                        if row["confirmed"] is not None
                        else None,
                    )
                )
            return {"items": items}
        if op in ("receive", "redownload"):
            name = p["name"]
            with app.store.tx() as db:
                row = app.vault.entry(db, name)
            scope = tuple(json.loads(row["scope"]))
            for cid in scope:
                self.check_scope(app, cid)
                await check_chat(app.api, cid)
            with self.heavy:
                meta = verify(app.vault, name, (row["digest"], row["size"]))
                if meta["owner"] != uid or self.current(token) is not app:
                    raise PermissionError
                with app.store.tx() as db:
                    app.vault.entry(db, name)
                    if op == "receive":
                        return {"expires": app.vault.confirm(db, name, line(p["digest"], 64))}
                return {"file": self.ticket(app, app.vault.path(name), scope)}
        if op == "settings":
            acc.settings(p)
            return acc.summary()
        if op == "seen":
            with app.store.tx() as db:
                db.execute("UPDATE inbox SET seen=1")
            return {}
        if op == "trial":
            acc.trial(await app.api.call("getMe"))
            return acc.summary()
        if op == "refer":
            acc.referral(self.accounts[integer(p["inviter"], 1, 2**53 - 1)])
            return acc.summary()
        if op in BILLING_ACTIONS:
            return self.billing.request(uid, p)
        if op in ("unhide_all", "forget_all"):
            return await self.archive(app, p)
        if op == "retry":
            plan = self.jobs.load(app)
            if not plan:
                raise ValueError("Нет плана")
            cid = plan["chat"]
        else:
            if op not in {
                "alias",
                "plan",
                "run",
                "snapshot",
                "clean",
                "reset",
                "forget",
                "archives",
                "copy",
                "latest",
                "avatar",
                "preview",
                "diagnose",
                "react",
                "open",
                "read",
                "history",
                "watch",
                "export",
                "typing",
                "prepare",
                "confirm",
                "cancel",
                "link_media",
                "local_media",
                "inspect",
            }:
                unsupported(op)
            cid = p["chat"]
        self.check_scope(app, cid)
        if op in ("link_media", "local_media"):
            return await media_request(self, token, app, p)
        if op == "inspect":
            return await inspect_item(app, p, developer)
        if op == "diagnose" and not developer:
            raise PermissionError
        if op in ("plan", "export") and p.get("split_bytes"):
            unsupported("split_by_bytes")
        if op == "alias":
            acc.customize(cid, p["title"], p["hidden"])
            return {}
        if op in ("plan", "run", "retry"):
            if op == "plan":
                app.plan = await make_plan(app, cid, p)
                return {
                    k: app.plan[k] for k in ("parts", "estimate", "page", "boundary", "oversized")
                } | {"total": len(app.plan["ids"])}
            if op == "run":
                plan = app.plan
                if not plan or plan["chat"] != cid or time.time() - plan["created"] > 600:
                    raise ValueError
                if plan.get("boundary") and p.get("accept_partial") is not True:
                    raise ValueError("Требуется подтверждение неполной истории")
                if p.get("part_range"):
                    lo, hi = part_range(p["part_range"], plan["parts"])
                else:
                    lo = integer(p["first"], 1, plan["parts"])
                    hi = integer(p["last"], lo, plan["parts"])
                starts = plan["starts"] + [len(plan["ids"])]
                plan = dict(
                    plan,
                    ids=plan["ids"][starts[lo - 1] : starts[hi]],
                    page_starts=[plan["ids"][i] for i in starts[lo:hi]],
                )
                del plan["starts"]
                app.plan = None

            def guard():
                if self.current(token) is not app:
                    raise PermissionError
                self.check_scope(app, cid)

            return self.jobs.start(app, plan, self.locks[uid], guard)
        if op in ("snapshot", "clean", "reset", "forget", "archives", "copy", "latest"):
            return await self.archive(app, p)
        if op in ("avatar", "preview", "diagnose", "react"):
            return await self.material(app, p)
        if op == "read" and app.readonly:
            return {}
        if op == "open" and app.readonly:
            await check_chat(app.api, cid)
            app.inspected = None
            app.visible.clear()
            app.archived_ids.clear()
            app.opened = cid
            return await app.history(cid, {})
        if op == "export":
            with self.heavy:
                result = await app.dispatch(p)
                app.trusted_download[result["file"]["url"].removeprefix(self.origin)] = cid
                return result
        return await app.dispatch(p)

    @staticmethod
    def current_receipts(app):
        with app.store.tx() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT r.* FROM receipts r
              JOIN deliveries d ON d.name=r.name JOIN profile p ON p.generation=r.generation
              WHERE d.removed IS NULL AND d.revoked=0 AND (d.confirmed IS NULL OR d.confirmed>?)
              ORDER BY r.rowid DESC LIMIT 5""",
                    (time.time() - app.vault.lifetime,),
                )
            ]

    async def material(self, app, p):
        cid = p["chat"]
        chat = await check_chat(app.api, cid)
        if app.opened != cid:
            raise PermissionError
        if p["action"] == "avatar" and p.get("mid") is None:
            status = None
            if cid > 0:
                from .td import TelegramError

                try:
                    user = await app.api.call("getUser", user_id=cid)
                    status = {
                        "userStatusOnline": "в сети",
                        "userStatusRecently": "был(а) недавно",
                        "userStatusLastWeek": "был(а) на этой неделе",
                        "userStatusLastMonth": "был(а) в этом месяце",
                        "userStatusOffline": "не в сети",
                    }.get((user.get("status") or {}).get("@type"))
                except (TelegramError, TimeoutError):
                    pass
            photo = (chat.get("photo") or {}).get("small")
            if not photo or not 0 < photo["size"] <= 512000:
                return {"presence": status} if status else {}
            folder = app.dest.root / "chat"
            folder.mkdir(exist_ok=True)
            path = folder / f"{cid}.jpg"
            if not path.exists():
                path, _ = await stage(
                    app.api, app.store, dict(id=cid, content={}), folder, override=(photo, "jpg")
                )
            return self.ticket(app, path, cid) | ({"presence": status} if status else {})
        mid = integer(p["mid"], 1, 2**53 - 1)
        if mid not in app.visible:
            raise PermissionError
        raw = await app.api.call("getMessage", chat_id=cid, message_id=mid)
        if raw["id"] != mid or raw["chat_id"] != cid or not await permitted(app.api, raw):
            raise PermissionError
        m = normalize(raw)
        if p["action"] == "diagnose":
            if app.actor != self.roster.admin:
                raise PermissionError
            with app.store.tx() as db:
                audit(db, app.actor, "compare", cid)
            report = comparison(raw, m)
            if m.kind != "messageText":
                from .media import attachment

                entry = attachment(raw["content"])
                report["source"]["bytes"] = entry[0].get("size", 0) if entry else None
                report["processed"]["extension"] = entry[1] if entry else None
                report["processed"]["live_photo"] = bool(
                    raw["content"].get("video") and m.kind == "messagePhoto"
                )
            return report
        if p["action"] == "react":
            if (
                app.readonly
                or not app.allow_send
                or p["emoji"]
                not in (
                    "👍",
                    "❤️",
                    "🔥",
                    "😂",
                    "👏",
                    "👎",
                    "💯",
                    "😍",
                    "🤔",
                    "😢",
                    "🎉",
                    "🤩",
                    "🤝",
                    "🙏",
                )
            ):
                raise PermissionError
            kw = dict(
                chat_id=cid,
                message_id=mid,
                reaction_type={"@type": "reactionTypeEmoji", "emoji": p["emoji"]},
            )
            if p.get("remove") is True:
                await app.api.call("removeMessageReaction", **kw)
            else:
                await app.api.call(
                    "addMessageReaction", is_big=False, update_recent_reactions=True, **kw
                )
            return {}
        if p["action"] == "avatar":
            path = await avatar(app.api, app.store, m.sender, app.dest.root)
            return self.ticket(app, path, cid)
        live = p.get("live") is True
        if p.get("inline") is True:
            from .media import attachment

            entry = attachment(raw["content"])
            if not entry or not 0 < entry[0].get("size", 0) <= 4_000_000:
                raise ApiError("tap_to_load", "Откройте вложение для загрузки.", 413)
        if live and not (m.kind == "messagePhoto" and raw["content"].get("video")):
            raise ValueError
        key = (cid, mid, m.edited, live)
        path = app.cache.get(key)
        if not path or not path.exists():
            with self.heavy:
                folder = app.dest.root / secrets.token_hex(12)
                folder.mkdir()
                path, reason = await stage(app.api, app.store, raw, folder, live=live)
                if not path:
                    raise ValueError("Файл недоступен")
                if not await permitted(app.api, raw):
                    path.unlink(missing_ok=True)
                    raise PermissionError
                if m.kind in ("messageSticker", "messageVoiceNote"):
                    preview = convert(path, app.store.plan)
                    if path != preview:
                        path.unlink()
                        path = preview
                    elif path.suffix == ".tgs":
                        thumb = await sticker_thumbnail(app.api, app.store, raw, folder)
                        if thumb:
                            path.unlink()
                            path = thumb
                app.cache[key] = path
        return self.ticket(app, path, cid)

    def ticket(self, app, path, cid):
        if not path:
            return {}
        if path.parent not in (app.dest.root, app.vault.root):
            target = app.dest.root / (secrets.token_hex(16) + path.suffix)
            if path in app.trusted_download and app.trusted_download[path].exists():
                target = app.trusted_download[path]
            else:
                os.link(path, target)
                app.trusted_download[path] = target
            path = target
        result = app.delivery.issue(app.store.owner, path, 300)
        app.trusted_download[result["url"].removeprefix(self.origin)] = cid
        return result

    async def archive(self, app, p):
        from .store import Store

        store = app.store
        op = p["action"]
        if op == "unhide_all":
            with store.tx() as db:
                db.execute("UPDATE aliases SET hidden=0")
            return {"ok": True}
        cid = None if op == "forget_all" else p["chat"]
        if op == "reset":
            with store.tx() as db:
                db.execute("DELETE FROM aliases")
            return {}
        if op in ("forget", "forget_all"):
            if not p.get("confirm"):
                app.challenge = (
                    cid,
                    secrets.token_hex(18),
                    time.monotonic() + 60,
                    app.status()["used"],
                    store.status()["generation"],
                )
                return {"challenge": app.challenge[1]}
            challenge = app.challenge
            app.challenge = None
            if (
                not challenge
                or challenge[0] != cid
                or challenge[1] != p["confirm"]
                or time.monotonic() > challenge[2]
            ):
                raise PermissionError
            with store.tx() as db:
                if store.quota(db)["generation"] != challenge[4]:
                    raise PermissionError
                if cid is None:
                    db.execute("DELETE FROM heads")
                    db.execute("DELETE FROM events")
                    db.execute("DELETE FROM watch")
                    db.execute("DELETE FROM aliases")
                    db.execute("DELETE FROM alert_cycle")
                    db.execute(
                        "UPDATE profile SET generation=generation+1,used=0,blocked=0,warned=0"
                    )
                else:
                    Store.purge_chat(db, cid)
                    db.execute("DELETE FROM aliases WHERE chat=?", (cid,))
                audit(db, app.actor, "privacy_delete", cid)
            for view in list(self.views.values()):
                if view.store is store:
                    view.delivery.tickets.clear()
                    view.cache.clear()
                    view.plan = None
                    view.inspected = None
                    view.archived_ids.clear()
                    view.search_page = None
            try:
                store.compact()
            except (OSError, sqlite3.Error):
                return app.status() | {"compacted": False}
            return app.status() | {"compacted": True}
        destination = app.vault
        if op in ("copy", "latest", "clean"):
            with store.tx() as db:
                destination.entry(db, p["name"])
        if op == "archives":
            return periods(store, destination, cid, day(p["start"]), day(p["end"]) + 86400)
        if op == "copy":
            with store.tx() as db:
                # Снимок может содержать несколько чатов. Учитывать всю исходную область.
                issued = tuple(
                    r[0]
                    for r in db.execute(
                        "SELECT DISTINCT chat FROM issued WHERE name=?", (p["name"],)
                    )
                )
            if cid not in issued:
                raise PermissionError
            for other in issued:
                self.check_scope(app, other)
                await check_chat(app.api, other)
            return {"file": self.ticket(app, reissue(store, destination, p["name"]), issued)}
        with store.tx() as db:
            chats = [r[0] for r in db.execute("SELECT DISTINCT chat FROM heads")]
        for chat in chats:
            self.check_scope(app, chat)
            await check_chat(app.api, chat)
        if op == "clean":
            return check_snapshot(store, destination, p["name"], confirm=line(p["digest"], 64))
        with self.heavy:
            name = p["name"] if op == "latest" else snapshot(store, destination)
            proof = check_snapshot(store, destination, name)
            file = self.ticket(app, destination.path(name), tuple(chats))
        return {"file": file, "name": name, **proof}
