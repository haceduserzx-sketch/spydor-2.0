"""Страницы TDLib. В постоянный архив допускается лишь явно разрешённое содержимое."""

import time
from dataclasses import dataclass

from .presentation import details
from .td import TelegramError


class ProtectedChat(PermissionError):
    """Положительно подтверждён запрет. Ошибка сети не является запретом."""


class SponsoredChannel(PermissionError):
    """Канал требует специального интерфейса показа рекламы."""


@dataclass(frozen=True)
class Message:
    chat: int
    mid: int
    sent: int
    edited: int
    sender: int
    outgoing: bool
    kind: str
    text: str
    details: dict | None = None


def allowed_chat(chat):
    return (
        chat.get("type", {}).get("@type") == "chatTypePrivate"
        and chat.get("has_protected_content") is False
        and chat.get("message_auto_delete_time") == 0
    )


def active_member(status):
    role = (status or {}).get("@type")
    return role in ("chatMemberStatusMember", "chatMemberStatusAdministrator") or (
        role == "chatMemberStatusCreator" and status.get("is_member") is True
    )


def restricted_basic_group(group):
    return group.get("is_active") is not True or not active_member(group.get("status"))


def restricted_supergroup(group):
    return bool(
        (group.get("usernames") or {}).get("active_usernames")
        or group.get("restriction_info")
        or group.get("has_location")
        or not active_member(group.get("status"))
    )


async def check_chat(client, cid, *, linked=False):
    if cid in getattr(client, "denied_chats", ()):
        raise ProtectedChat("Отозван доступ к этому чату")
    try:
        chat = await client.call("getChat", chat_id=cid)
    except TelegramError as error:
        # После нового запуска без кэша локальный getChat может не знать диалог.
        if error.code not in (400, 404):
            raise
        async for entry in client.dialogs():
            if entry["id"] == cid:
                break
        else:
            raise PermissionError("Диалог не найден в доступных списках") from error
        chat = await client.call("getChat", chat_id=cid)
    if chat["id"] == cid and (
        chat.get("has_protected_content") or chat.get("message_auto_delete_time")
    ):
        raise ProtectedChat("Диалог защищён или настроено автоудаление")
    typ = chat.get("type", {})
    group_ok = cid in getattr(client, "approved_groups", ()) and (
        typ.get("@type") == "chatTypeBasicGroup" or typ.get("@type") == "chatTypeSupergroup"
    )
    if group_ok and typ["@type"] == "chatTypeBasicGroup":
        if not typ.get("basic_group_id"):
            raise PermissionError("ID группы недоступен")
        group = await client.call("getBasicGroup", basic_group_id=typ["basic_group_id"])
        if group.get("id") != typ["basic_group_id"] or restricted_basic_group(group):
            raise ProtectedChat("Нет членства в действующей группе")
    elif group_ok:
        if not typ.get("supergroup_id"):
            raise PermissionError("ID супергруппы недоступен")
        group = await client.call("getSupergroup", supergroup_id=typ["supergroup_id"])
        if group.get("id") != typ["supergroup_id"] or restricted_supergroup(group):
            raise ProtectedChat("Разрешены только закрытые каналы и группы без ограничений")
    if group_ok and typ.get("is_channel"):
        if not typ.get("supergroup_id"):
            raise PermissionError("ID канала недоступен")
        # Кэш принадлежит только текущей сессии, проверка членства выполняется всегда.
        if not hasattr(client, "sponsored_cache"):
            client.sponsored_cache = {}
        until, sponsored = client.sponsored_cache.get(cid, (0, None))
        if sponsored is None or time.monotonic() >= until:
            sponsored = await client.call("getChatSponsoredMessages", chat_id=cid)
            client.sponsored_cache[cid] = (time.monotonic() + 300, sponsored)
        if sponsored.get("messages") != []:
            # TODO Реализовать полный цикл показа и отчётности до допуска таких каналов.
            raise SponsoredChannel("Канал требует поддержки спонсорских сообщений")
    if cid in getattr(client, "denied_chats", ()):
        raise ProtectedChat("Условия доступа изменились")
    if (
        (linked or group_ok)
        and chat["id"] == cid
        and chat.get("has_protected_content") is False
        and chat.get("message_auto_delete_time") == 0
        and chat.get("type", {}).get("@type") in ("chatTypeBasicGroup", "chatTypeSupergroup")
    ):
        return chat
    if chat["id"] != cid or not allowed_chat(chat):
        raise PermissionError("Нужен доступный личный диалог без защиты и автоудаления")
    return chat


def disappearing(raw):
    content = raw.get("content", {})
    return bool(
        raw.get("auto_delete_in", 0)
        or raw.get("self_destruct_type") is not None
        or raw.get("self_destruct_in", 0)
        or raw.get("ephemeral_content") is not None
        or raw.get("ephemeral_message_id", 0)
        or content.get("is_secret")
        or content.get("@type", "").startswith("messageExpired")
    )


def normalize(raw, *, linked=False):
    if (
        raw.get("can_be_saved") is not True
        or raw.get("auto_delete_in") != 0
        or disappearing(raw)
        or raw.get("restriction_info")
        or raw.get("has_protected_content")
        or raw.get("sending_state")
        or raw.get("scheduling_state")
    ):
        return None
    sender = raw.get("sender_id", {})
    if sender.get("@type") == "messageSenderUser":
        sender_id = sender["user_id"]
    elif (
        (linked or (raw.get("is_channel_post") is True and raw["chat_id"] < 0))
        and sender.get("@type") == "messageSenderChat"
        and sender.get("chat_id") == raw["chat_id"]
    ):
        sender_id = sender["chat_id"]
    else:
        return None
    content = raw["content"]
    t = content["@type"]
    if t == "messageText":
        text = content["text"]["text"]
    elif t in {
        "messagePhoto",
        "messageVideo",
        "messageAudio",
        "messageVoiceNote",
        "messageDocument",
        "messageAnimation",
        "messageVideoNote",
        "messageSticker",
    }:
        text = content.get("caption", {}).get("text", "")
    else:
        return None
    return Message(
        raw["chat_id"],
        raw["id"],
        raw["date"],
        raw.get("edit_date", 0),
        sender_id,
        raw["is_outgoing"],
        t,
        text,
        details(raw) or None,
    )


async def pages(client, cid, start=0, end=None, max_pages=500):
    """Границы UTC [start, end). Одна включительная позиция повторяется на соседних страницах."""
    await check_chat(client, cid)
    upper = end if end is not None else int(time.time()) + 1
    anchor = 0
    for _ in range(max_pages):
        page = await client.call(
            "getChatHistory",
            chat_id=cid,
            from_message_id=anchor,
            offset=0,
            limit=100,
            only_local=False,
        )
        rows = page["messages"]
        if not rows:
            return
        if any(m["chat_id"] != cid for m in rows):
            raise PermissionError("История содержит другой диалог")
        fresh = {m["id"]: m for m in rows if not anchor or m["id"] < anchor}
        if not fresh:
            # TDLib может вернуть только самый старый якорь. Результат не доказывает полноту.
            yield [], "boundary"
            return
        anchor = min(fresh)
        items = sorted(fresh.values(), key=lambda m: m["id"], reverse=True)
        selected = [m for m in items if start <= m["date"] < upper]
        yield selected, "page"
        if min(m["date"] for m in items) < start:
            return
    raise RuntimeError("Достигнут лимит прохода. Сузьте период")
