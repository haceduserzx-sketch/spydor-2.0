"""Закрытая тестовая сессия. Последовательный доступ к TDLib только для выбранных диалогов."""

import asyncio
import json
import secrets
import time

from .download import Delivery, serve
from .export import one_off
from .history import check_chat, disappearing, normalize
from .local import scratch
from .media import SAFE_SUFFIXES, permitted
from .picker import original
from .presentation import display
from .storage import Directory
from .td import TelegramError

TYPES = {
    "document": ("Document", "document", None),
    "photo": ("Photo", "photo", {"jpg", "jpeg", "png"}),
    "video": ("Video", "video", {"mp4"}),
    "animation": ("Animation", "animation", {"mp4", "gif"}),
    "audio": ("Audio", "audio", {"mp3", "m4a", "flac"}),
    "voice": ("VoiceNote", "voice_note", {"ogg", "opus", "oga"}),
    "round": ("VideoNote", "video_note", {"mp4"}),
    "sticker": ("Sticker", "sticker", {"webp", "tgs", "webm"}),
}


def outgoing(text, path=None, kind="document"):
    if not isinstance(text, str) or len(text) > (1024 if path else 4096):
        raise ValueError("Проверьте длину текста")
    formatted = {"@type": "formattedText", "text": text, "entities": []}
    if not path:
        if not text.strip():
            raise ValueError("Пустое сообщение")
        return {"@type": "inputMessageText", "text": formatted, "clear_draft": False}
    typ, field, extensions = TYPES[kind]
    if extensions and path.suffix[1:] not in extensions:
        raise ValueError("Формат не соответствует типу")
    if text and kind in ("round", "sticker"):
        raise ValueError("Кружок и стикер без подписи")
    obj = {"@type": "input" + typ, field: {"@type": "inputFileLocal", "path": str(path)}}
    if kind == "document":
        obj["disable_content_type_detection"] = True
    result = {"@type": "inputMessage" + typ, field: obj}
    if text:
        result["caption"] = formatted
    return result


class Messenger:
    def __init__(self, client, store, dialogs, directory, allow_send=False):
        self.api = client
        self.store = store
        self.dialogs = dialogs
        self.dest = Directory(directory, store.plan)
        self.delivery = Delivery(store.owner, directory)
        self.allow_send = allow_send
        self.opened = None
        self.visible = set()
        self.pending = None
        self.file = None
        self.uncertain = False
        self.readonly = False

    def upload(self, stream, size, ext):
        if not self.allow_send or self.uncertain or self.opened is None or self.pending:
            raise PermissionError
        if not 0 < size <= 500_000_000:
            raise ValueError("Максимум 500 МБ в тестовом интерфейсе")
        self.discard()
        ext = ext.lower() if ext.lower() in SAFE_SUFFIXES else "bin"
        token = secrets.token_urlsafe(24)
        path = self.dest.root / ("upload-" + token + "." + ext)
        self.store.plan.space(path.parent, size + 65536)
        try:
            with path.open("xb") as out:
                while size:
                    chunk = stream.read(min(size, 262144))
                    if not chunk:
                        raise ValueError("Обрыв загрузки")
                    self.store.plan.space(path.parent, len(chunk))
                    out.write(chunk)
                    size -= len(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        self.file = (token, path)
        return {"upload": token}

    def discard(self):
        self.pending = None
        if self.file and not self.uncertain:
            self.file[1].unlink(missing_ok=True)
            self.file = None

    def status(self):
        q = self.store.status()
        return {
            **{k: q[k] for k in ("used", "limit", "percent", "blocked", "warning")},
            "watch": [r["chat"] for r in q["watch"] if r["chat"] in self.dialogs],
        }

    def request(self, payload):
        return asyncio.run(self.dispatch(payload))

    async def dispatch(self, p):
        action = p["action"]
        if action == "list":
            return {
                "dialogs": [{"id": k, "title": v} for k, v in self.dialogs.items()],
                "quota": self.status(),
                "send": self.allow_send and not self.uncertain,
                "demo": not self.store.owner,
                "owner": self.store.owner,
            }
        cid = p["chat"]
        if type(cid) is not int or cid not in self.dialogs:
            raise PermissionError
        if action == "cancel" and cid == self.opened:
            self.discard()
            return {}
        await check_chat(self.api, cid)
        if action == "open":
            if self.opened != cid:
                self.discard()
                if self.opened is not None:
                    await self.api.call("closeChat", chat_id=self.opened)
                self.opened = None
                self.visible.clear()
                await self.api.call("openChat", chat_id=cid)
                self.opened = cid
            return await self.history(cid, {})
        if self.opened != cid:
            raise PermissionError
        if action == "history":
            return await self.history(cid, p)
        if action == "read":
            ids = p["ids"]
            if (
                not isinstance(ids, list)
                or not 1 <= len(ids) <= 50
                or any(type(i) is not int or i not in self.visible for i in ids)
            ):
                raise PermissionError
            await self.api.call(
                "viewMessages",
                chat_id=cid,
                message_ids=ids,
                source={"@type": "messageSourceChatHistory"},
                force_read=False,
            )
            return {}
        if action == "watch":
            if type(p["enabled"]) is not bool:
                raise ValueError
            if (
                p["enabled"]
                and cid not in self.status()["watch"]
                and len(self.store.status()["watch"]) >= 5
            ):
                raise ValueError("Все места заняты")
            self.store.choose(cid, p["enabled"])
            return self.status()
        if action == "export":
            ids = p["ids"]
            if not isinstance(ids, list) or any(
                type(i) is not int or i not in self.visible for i in ids
            ):
                raise PermissionError
            single = p["format"] == "media" and len(ids) == 1
            destination = self.dest if single else getattr(self, "vault", self.dest)
            result = await one_off(
                self.api, self.store, destination, cid, ids=ids, mode=p["format"], retryable=False
            )
            path = destination.path(result["name"])
            if p["format"] == "media":
                if not result["media_bytes"]:
                    if destination is self.dest:
                        path.unlink()
                    raise ValueError("Нет файлов")
                if len(ids) == 1:
                    path = original(path, self.store.plan)
            return {
                "file": self.delivery.issue(self.store.owner, path),
                "skipped": result["skipped"],
                "missing": len(result["missing"]),
            }
        if not self.allow_send or self.uncertain:
            raise PermissionError
        if action == "typing":
            await self.api.call("sendChatAction", chat_id=cid, action={"@type": "chatActionTyping"})
            return {}
        if action == "prepare":
            reply = p.get("reply")
            if reply is not None and (type(reply) is not int or reply not in self.visible):
                raise PermissionError
            if (self.file[0] if self.file else None) != p.get("upload"):
                raise PermissionError
            content = outgoing(
                p["text"], self.file[1] if self.file else None, p.get("kind", "document")
            )
            token = secrets.token_urlsafe(32)
            self.pending = (token, time.monotonic() + 60, cid, reply, content)
            return {
                "token": token,
                "title": self.dialogs[cid],
                "chat": cid,
                "reply": reply,
                "text": p["text"],
                "type": content["@type"],
                "bytes": self.file[1].stat().st_size if self.file else 0,
            }
        if action != "confirm" or not self.pending:
            raise PermissionError
        token, until, target, reply, content = self.pending
        if (
            cid != target
            or time.monotonic() >= until
            or not secrets.compare_digest(token, p["token"])
        ):
            raise PermissionError
        self.pending = None
        args = dict(chat_id=cid, input_message_content=content)
        if reply is not None:
            raw = await self.api.call("getMessage", chat_id=cid, message_id=reply)
            if raw["id"] != reply or raw["chat_id"] != cid or not await permitted(self.api, raw):
                raise PermissionError
            args["reply_to"] = {"@type": "inputMessageReplyToMessage", "message_id": reply}
        return await self.send(args)

    async def send(self, args):
        # При потере ответа не повторять отправку. TDLib может ещё читать файл.
        self.uncertain = True
        previous = self.api.handler
        results = {}

        async def receive(update):
            if previous:
                await previous(update)
            if (
                update["@type"] in ("updateMessageSendSucceeded", "updateMessageSendFailed")
                and update["message"]["chat_id"] == self.opened
            ):
                results[update["old_message_id"]] = update["@type"]

        self.api.handler = receive
        try:
            msg = await self.api.call("sendMessage", **args)
            if msg.get("chat_id") != self.opened:
                raise RuntimeError("Не подтверждён получатель")
            state = (msg.get("sending_state") or {}).get("@type")
            if state == "messageSendingStatePending":
                end = time.monotonic() + 40
                while msg["id"] not in results and time.monotonic() < end:
                    await self.api.poll()
                state = results.get(msg["id"], "unknown")
            if state not in (
                None,
                "updateMessageSendSucceeded",
                "updateMessageSendFailed",
                "messageSendingStateFailed",
            ):
                return {"state": "unknown"}
            self.uncertain = False
            self.discard()
            return {"state": "sent" if state in (None, "updateMessageSendSucceeded") else "failed"}
        finally:
            self.api.handler = previous

    async def history(self, cid, p):
        before = p.get("before", 0)
        query = p.get("query", "")
        if (
            type(before) is not int
            or not 0 <= before < 2**53
            or not isinstance(query, str)
            or len(query) > 200
        ):
            raise ValueError
        archived = p.get("archive") is True
        selected = cid in self.status()["watch"]
        saved = {}
        missing = set()
        if archived:
            with self.store.tx() as db:
                heads = db.execute(
                    """SELECT h.mid,e.body FROM heads h JOIN events e ON e.seq=h.seq
                       WHERE h.chat=? AND h.status='visible' AND h.mid<? ORDER BY h.mid DESC LIMIT 30""",
                    (cid, before or 2**53),
                ).fetchall()
            raw = []
            for h in heads:
                mid = h["mid"]
                try:
                    current = await self.api.call("getMessage", chat_id=cid, message_id=mid)
                except TelegramError as error:
                    if error.code not in (400, 404):
                        raise
                    missing.add(mid)
                    continue
                if current["id"] != mid:
                    raise PermissionError
                saved[mid] = json.loads(h["body"])
                raw.append(current)
        else:
            args = dict(chat_id=cid, from_message_id=before, offset=0, limit=30)
            if query:
                page = await self.api.call("searchChatMessages", query=query, **args)
            else:
                page = await self.api.call("getChatHistory", only_local=False, **args)
            raw = page["messages"]
        rows = {mid: {"restricted": True, "temporary": False} for mid in missing}
        cursor = min(missing, default=0)
        for item in raw:
            if item["chat_id"] != cid:
                raise PermissionError
            mid = item["id"]
            if before and mid >= before:
                continue
            cursor = min(mid, cursor or mid)
            m = normalize(item)
            if not m or not await permitted(self.api, item):
                if selected and not self.readonly and disappearing(item):
                    self.store.apply(
                        {
                            "@type": "updateMessageEphemeralContent",
                            "chat_id": cid,
                            "message_id": mid,
                        }
                    )
                rows[mid] = {"restricted": True, "temporary": disappearing(item)}
                continue
            if archived and (saved[mid]["text"] != m.text or saved[mid]["kind"] != m.kind):
                rows[mid] = {"restricted": True, "temporary": False}
                continue
            if selected and not archived and not self.readonly:
                self.store.apply({"@type": "updateNewMessage", "message": item}, True)
            rows[mid] = dict(
                id=mid,
                text=saved[mid]["text"] if archived else m.text,
                kind=m.kind,
                live=bool(m.kind == "messagePhoto" and item["content"].get("video")),
                date=m.sent,
                out=m.outgoing,
                **display(m),
            )
        self.visible = {i for i, r in rows.items() if not r.get("restricted")}
        return {"rows": [rows[i] for i in sorted(rows)], "before": cursor, "quota": self.status()}


async def launch_messenger(args, store, client):
    if not 1 <= args.seconds <= 1800 or not 1 <= len(args.chats) <= 20:
        raise ValueError("До 20 тестовых чатов и 1800 секунд")
    dialogs = {}
    for cid in dict.fromkeys(args.chats):
        chat = await check_chat(client, cid)
        dialogs[cid] = chat.get("title") or str(cid)
    with scratch(store.root, "messenger") as tmp:
        app = Messenger(client, store, dialogs, tmp, args.allow_send)
        try:
            with serve(app.delivery, args.cert, args.key, app.request, messenger=app):
                print(app.delivery.origin + "/#" + app.delivery.access, flush=True)
                await asyncio.sleep(args.seconds)
        finally:
            if store.owner and app.uncertain:
                await client.close()
