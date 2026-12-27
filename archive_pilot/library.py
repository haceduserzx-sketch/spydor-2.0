"""Разрешённые оригиналы из архива и временный кэш сообщений по ссылке."""

import asyncio
import json
import os
import re
import secrets
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from .accounts import integer
from .convert import convert
from .errors import ApiError
from .history import ProtectedChat, active_member, check_chat
from .journal import retained
from .local import scratch
from .media import attachment, permitted, resolve_link, stage
from .storage import fingerprint
from .td import TelegramError

TTL = 300


class MediaKey(NamedTuple):
    chat: int
    mid: int
    live: bool
    edit_date: int
    kind: str
    file_id: int
    remote_id: str | None
    size: int
    extension: str


def _scope(portal, token, app, cid, local_mid=None):
    if portal.current(token) is not app:
        raise ApiError("session_changed", "Откройте диалог в действующем профиле", 403)
    portal.check_scope(app, cid)
    if cid in getattr(app.api, "denied_chats", ()):
        raise ApiError("chat_restricted", "Доступ к чату изменился", 403)
    if local_mid is not None and getattr(app, "inspected", None) == (cid, local_mid):
        return
    if app.opened != cid or (
        local_mid is not None
        and local_mid not in app.visible
        and local_mid not in getattr(app, "archived_ids", ())
    ):
        raise ApiError("not_visible", "Сначала откройте нужный диалог и сообщение", 403)


def _revoke(portal, app, cid):
    """Запрет, полученный в ответ на запрос, действует и на предыдущие ссылки."""
    for view in list(portal.views.values()):
        if view.store is not app.store:
            continue
        for ticket, subject in list(view.trusted_download.items()):
            if subject == cid or isinstance(subject, tuple) and cid in subject:
                view.delivery.tickets.pop(ticket, None)
                view.trusted_download.pop(ticket, None)


@contextmanager
def _guard(api, cid, mid):
    """Запрещаем выдачу при отзыве, даже если на запрос пришёл устаревший ответ."""
    previous = api.handler
    changed = False

    async def accept(update):
        nonlocal changed
        if update.get("chat_id") == cid:
            typ = update["@type"]
            if (
                typ in ("updateChatHasProtectedContent", "updateChatMessageAutoDeleteTime")
                or typ == "updateDeleteMessages"
                and not update.get("from_cache")
                and mid in update["message_ids"]
                or typ
                in ("updateMessageEphemeralContent", "updateMessageContent", "updateMessageEdited")
                and update.get("message_id") == mid
            ):
                changed = True
        if previous:
            await previous(update)

    def check():
        if changed:
            raise ApiError("media_changed", "Условия выдачи изменились", 409)

    api.handler = accept
    try:
        yield check
    finally:
        api.handler = previous


async def _access(app, cid):
    owner = app.store.owner
    if (await app.api.call("getMe"))["id"] != owner:
        raise ApiError("session_changed", "Сессия Telegram другого профиля", 403)
    await check_chat(app.api, cid)
    if cid < 0:
        member = await app.api.call(
            "getChatMember", chat_id=cid, member_id={"@type": "messageSenderUser", "user_id": owner}
        )
        status = member.get("status", {})
        identity = member.get("member_id", {})
        if identity.get("user_id") != owner or not active_member(status):
            raise ApiError("membership_required", "Нет действующего членства в чате", 403)


async def _message(app, cid, mid, live):
    raw = await app.api.call("getMessage", chat_id=cid, message_id=mid)
    if (raw.get("chat_id"), raw.get("id")) != (cid, mid) or not await permitted(
        app.api, raw, linked=True
    ):
        raise ApiError("media_restricted", "Telegram не разрешает сохранить это сообщение", 403)
    content = raw["content"]
    has_live = content["@type"] == "messagePhoto" and bool(content.get("video"))
    if live and not has_live:
        raise ApiError("no_live_video", "Вторая часть Live Photo недоступна", 404)
    info = attachment({"@type": "messageVideo", "video": content["video"]} if live else content)
    if not info:
        raise ApiError("no_attachment", "У сообщения нет поддерживаемого вложения", 404)
    file, ext = info
    size = file.get("size", 0)
    if not isinstance(size, int) or size <= 0:
        raise ApiError("media_size_unknown", "Telegram не сообщил размер файла", 409)
    # Состояние кэша TDLib во время загрузки меняется и в идентификатор не входит.
    identity = MediaKey(
        cid,
        mid,
        live,
        raw.get("edit_date", 0),
        content["@type"],
        file["id"],
        file.get("remote", {}).get("unique_id"),
        size,
        ext,
    )
    return raw, identity, has_live


def _archive(store, cid, mid, live, raw):
    with store.tx() as db:
        if (
            raw
            and db.execute(
                "SELECT 1 FROM heads WHERE chat=? AND mid=? AND status!='visible'", (cid, mid)
            ).fetchone()
        ):
            raise ApiError("media_restricted", "Исходное сообщение уже недоступно", 403)
        row = db.execute(
            """SELECT a.name,a.size,a.digest,e.body,h.edited,
             EXISTS(SELECT 1 FROM assets v WHERE v.chat=a.chat AND v.mid=a.mid AND v.part='live_asset') AS live
             FROM assets a JOIN heads h USING(chat,mid) JOIN events e ON e.seq=h.seq
             WHERE a.chat=? AND a.mid=? AND a.part=? AND h.status=?""",
            (cid, mid, "live_asset" if live else "asset", "visible" if raw else "retained"),
        ).fetchone()
    if not row:
        return None
    data = json.loads(row["body"])
    if raw and (data["kind"], data["sent"], row["edited"], data["text"]) != (
        raw["content"]["@type"],
        raw["date"],
        raw.get("edit_date", 0),
        (raw["content"].get("caption") or {}).get("text", ""),
    ):
        raise ApiError("media_changed", "Сообщение изменилось, обновите историю", 409)
    return (
        store.asset_path(row["name"]),
        row["size"],
        row["digest"],
        data["kind"],
        bool(row["live"]),
    )


def _budget(portal, app, extra):
    # Все выдачи одного владельца сериализованы блокировкой профиля и portal.heavy.
    # Не расходуем постоянную квоту сообщений и не оставляем запись о ссылке.
    views = list(portal.views.values()) + list(portal.retired)
    folders = {v.dest.root for v in views if v.store.owner == app.store.owner}
    pending = 0
    for folder in folders:
        for path in folder.glob("link-*"):
            try:
                if path.is_file() and not path.is_symlink():
                    pending += path.stat().st_size
            except FileNotFoundError:
                continue
    with app.store.tx() as db:
        q = app.store.quota(db)
    if q["used"] + pending + extra > q["limit"]:
        raise ApiError("media_quota", "Для кэша недостаточно свободной квоты профиля", 409)


def _cached(app, key):
    path = app.cache.get(key)
    if path and any(
        item[0] == path and app.delivery.find(url)
        for url, item in list(app.delivery.tickets.items())
    ):
        return path
    return None


def _signature(path):
    if path.is_symlink():
        raise PermissionError
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def _digest(path):
    with path.open("rb") as stream:
        return fingerprint(stream)


def _preview(path, folder, plan):
    # Конвертер пишет рядом с входным файлом. Архив никогда не содержит превью.
    source = path
    try:
        if path.parent != folder:
            plan.space(folder, path.stat().st_size + 40_000_000)
            source = folder / ("input" + path.suffix)
            with path.open("rb") as inp, source.open("xb") as out:
                while block := inp.read(256 * 1024):
                    plan.space(folder, len(block))
                    out.write(block)
        result = convert(source, plan)
        return result if result != source else None
    except OSError:
        return None


async def media_request(portal, token, app, p):
    """Вызывается при удерживаемой блокировке владельца после проверки области."""
    cid = p["chat"]
    linked = p["action"] == "link_media"
    live = p.get("live", False)
    preview = p.get("preview", False)
    if type(live) is not bool or type(preview) is not bool:
        raise ApiError("invalid_part", "Проверьте выбранное вложение")
    mid = None if linked else integer(p["mid"], 1, 2**53 - 1)
    _scope(portal, token, app, cid, mid)
    if linked:
        if app.readonly or app.actor != app.store.owner:
            raise ApiError("owner_required", "Загрузить файл по ссылке может только владелец", 403)
        url = p.get("url")
        if not isinstance(url, str) or not 1 <= len(url) <= 2048 or any(c.isspace() for c in url):
            raise ApiError("invalid_link", "Вставьте прямую ссылку на сообщение t.me")
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc.lower() != "t.me"
            or not re.fullmatch(r"/(?:c/[0-9]+|[a-zA-Z0-9_]+)/(?:[0-9]+/)?[0-9]+/?", parsed.path)
        ):
            raise ApiError("invalid_link", "Нужна HTTPS-ссылка t.me на сообщение")
    try:
        with portal.heavy:
            await _access(app, cid)
            if linked:
                try:
                    mid = await resolve_link(app.api, cid, url)
                except PermissionError as error:
                    raise ApiError(
                        "link_unavailable", "Сообщение недоступно или относится к другому чату", 403
                    ) from error
            with _guard(app.api, cid, mid) as check:
                return await _issue(portal, token, app, cid, mid, live, linked, preview, check)
    except ApiError as error:
        if error.code in (
            "membership_required",
            "media_restricted",
            "media_changed",
            "media_corrupt",
            "chat_restricted",
        ):
            _revoke(portal, app, cid)
        raise
    except ProtectedChat:
        _revoke(portal, app, cid)
        raise
    except TelegramError as error:
        if error.code not in (400, 403, 404) or error.delay:
            raise
        _revoke(portal, app, cid)
        raise ApiError(
            "media_unavailable", "Сообщение или вложение недоступно в Telegram", 403
        ) from error
    except FileNotFoundError as error:
        raise ApiError("local_missing", "Сохранённый файл недоступен", 404) from error


async def _issue(portal, token, app, cid, mid, live, linked, preview, check):
    saved = not linked and retained(app.store, cid, mid)
    raw = key = None
    if not saved:
        raw, key, has_live = await _message(app, cid, mid, live)
        size = key.size
        kind = key.kind
    asset = _archive(app.store, cid, mid, live, raw)
    if not asset and not linked:
        raise ApiError("local_missing", "Вложение ещё не сохранено в архиве", 404)
    cached = expected = None
    if not asset:
        for cache_key in app.cache:
            if cache_key[:2] == ("link", key) and (cached := _cached(app, cache_key)):
                expected = cache_key[2]
                break
    _scope(portal, token, app, cid, None if linked else mid)
    check()
    with scratch(app.dest.root, "stage") as tmp:
        if asset:
            path, stored_size, expected, kind, has_live = asset
            if not saved and size != stored_size:
                raise ApiError("media_changed", "Размер вложения изменился", 409)
            size = stored_size
        elif cached:
            path = cached
        else:
            _budget(portal, app, size)
            path, reason = await stage(app.api, app.store, raw, Path(tmp), live=live)
            if not path:
                raise ApiError(
                    "media_" + reason, "Не удалось получить полный файл из Telegram", 409
                )
            expected = None
        signature = _signature(path)
        digest, actual = await asyncio.to_thread(_digest, path)
        if size != actual or (expected and digest != expected):
            raise ApiError("media_corrupt", "Не совпадают размер или SHA-256 вложения", 409)
        preview_path = None
        preview_status = "original"
        preview_key = ("converted", cid, mid, digest)
        if (
            preview
            and kind in ("messageSticker", "messageAudio", "messageVoiceNote")
            and path.suffix in (".tgs", ".ogg", ".oga", ".opus")
        ):
            preview_path = _cached(app, preview_key)
            if not preview_path:
                preview_path = await asyncio.to_thread(_preview, path, Path(tmp), app.store.plan)
            preview_status = "converted" if preview_path else "unavailable"
        await _access(app, cid)
        current = after = None
        if saved:
            if not retained(app.store, cid, mid):
                raise ApiError("media_restricted", "Разрешение на локальную копию отозвано", 403)
        else:
            current, after, _ = await _message(app, cid, mid, live)
        _scope(portal, token, app, cid, None if linked else mid)
        check()
        if (
            key != after
            or _archive(app.store, cid, mid, live, current) != asset
            or signature != _signature(path)
        ):
            raise ApiError("media_changed", "Вложение изменилось во время проверки", 409)
        if not asset and not cached:
            _budget(portal, app, size)
            target = app.dest.root / ("link-" + secrets.token_hex(16) + path.suffix)
            os.replace(path, target)
            path = target
            app.cache[("link", key, digest)] = path
        if preview_path and preview_path.parent != app.dest.root:
            target = app.dest.root / ("converted-" + secrets.token_hex(16) + preview_path.suffix)
            os.replace(preview_path, target)
            preview_path = target
            app.cache[preview_key] = target

        def ticket(source):
            file = app.delivery.issue(app.store.owner, source, TTL)
            app.trusted_download[file["url"].removeprefix(portal.origin)] = cid
            return file

        return dict(
            file=ticket(path),
            preview=ticket(preview_path) if preview_path else None,
            preview_status=preview_status,
            kind=kind,
            retained=saved,
            live_available=has_live,
            source="archive" if asset else "cache",
            size=size,
            sha256=digest,
            expires_in=TTL,
        )
