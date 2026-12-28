"""Белый список полей TDLib, доступных интерфейсу, диагностике и архиву."""

import json

from .legacy_html import _render_saved_text

ENTITY = {
    x: x.lower()
    for x in (
        "Bold",
        "Italic",
        "Underline",
        "Strikethrough",
        "Code",
        "Spoiler",
        "Pre",
        "Url",
        "Mention",
    )
}
ENTITY.update(
    PreCode="pre",
    BlockQuote="blockquote",
    ExpandableBlockQuote="expandable_blockquote",
    TextUrl="text_link",
    MentionName="text_mention",
    CustomEmoji="custom_emoji",
)


def entities(formatted):
    spans = []
    for item in formatted.get("entities", [])[:256]:
        obj = item.get("type", {})
        name = ENTITY.get(obj.get("@type", "").removeprefix("textEntityType"))
        if not name or item["offset"] < 0 or item["length"] <= 0:
            continue
        span = dict(type=name, offset=item["offset"], length=item["length"])
        if name == "text_link":
            span["url"] = obj.get("url", "")
        if name == "text_mention":
            span["user"] = {"id": obj["user_id"]}
        if name == "custom_emoji":
            span["custom_emoji_id"] = str(obj["custom_emoji_id"])
        spans.append(span)
    return spans


def reactions(info):
    result = {}
    for item in ((info or {}).get("reactions") or {}).get("reactions", []):
        obj = item["type"]
        key = obj.get("emoji") or (
            "custom:" + str(obj["custom_emoji_id"]) if "custom_emoji_id" in obj else "⭐"
        )
        result[key] = item["total_count"]
    return result


def details(raw):
    content = raw["content"]
    fmt = content.get("text") or content.get("caption") or {}
    reply = raw.get("reply_to") or {}
    forward = (raw.get("forward_info") or {}).get("origin") or {}
    result = dict(
        entities=entities(fmt),
        sticker_emoji=(content.get("sticker") or {}).get("emoji"),
        reactions=reactions(raw.get("interaction_info")),
        reply=reply.get("message_id")
        if reply.get("chat_id", raw["chat_id"]) in (0, raw["chat_id"])
        else None,
        forward={
            "name": str(
                forward.get("sender_name")
                or forward.get("sender_user_id")
                or forward.get("chat_id")
                or "Скрытый отправитель"
            )
        }
        if forward
        else None,
    )
    return {k: v for k, v in result.items() if v}


def display(m):
    extra = m.details or {}
    return dict(
        html=_render_saved_text(m.text, json.dumps(extra.get("entities", []))),
        reactions=extra.get("reactions", {}),
        forward=extra.get("forward"),
        sender=m.sender,
        edited=m.edited,
        reply=extra.get("reply"),
        sticker_emoji=extra.get("sticker_emoji"),
    )


def comparison(raw, m):
    formatted = raw["content"].get("text") or raw["content"].get("caption") or {}
    # Никогда не сериализовать весь объект: он может содержать пути, remote.id, ключи или цитаты.
    return dict(
        source=dict(
            id=raw["id"],
            utc=raw["date"],
            type=raw["content"]["@type"],
            text=formatted.get("text", ""),
            entities=len(formatted.get("entities", [])),
        ),
        processed=dict(
            id=m.mid,
            utc=m.sent,
            type=m.kind,
            text=m.text,
            entities=len((m.details or {}).get("entities", [])),
        ),
        rendered=display(m)["html"],
    )
