"""HTML исходного Business-бота, строки 449–487 и 1165–2125. Только локальный рендеринг."""

import base64
import html
import json
import os
from pathlib import Path

_WEB = Path(__file__).with_name("web")
_GLASS_CSS = (_WEB / "glass.css").read_text("utf8")
_ARCHIVE_CSS = (_WEB / "archive.css").read_text("utf8")
_GLASS_JS = (_WEB / "glass.js").read_text("utf8")
_ARCHIVE_JS = (_WEB / "archive.js").read_text("utf8")
_ASSETS = Path(__file__).with_name("assets")
_EXPORT_BG_LIGHT_B64 = base64.b64encode((_ASSETS / "light.jpg").read_bytes()).decode()
_EXPORT_BG_DARK_B64 = base64.b64encode((_ASSETS / "dark.jpg").read_bytes()).decode()


def _plain_from_saved_content(value):
    # Новый адаптер передаёт обычный текст без вставленных тегов Bot API.
    return value or ""


def _forward_block(m) -> str:
    raw = getattr(m, "forward_json", None)
    if not raw:
        return ""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, AttributeError):
        return ""
    if not isinstance(data, dict):
        return ""
    name = html.escape(str(data.get("name") or "неизвестно"))
    url = data.get("url") or ""
    if isinstance(url, str) and url.startswith("https://t.me/"):
        who = f'<a href="{html.escape(str(url), quote=True)}" target="_blank" rel="noopener">{name}</a>'
    else:
        who = f"<b>{name}</b>"
    sig = data.get("signature")
    extra = f' <span class="fwd-sig">{html.escape(str(sig))}</span>' if sig else ""
    return f'<div class="fwd"><span class="fwd-label">Переслано от</span> {who}{extra}</div>'


def _current_and_past_edits(m):
    history = []
    try:
        parsed = json.loads(getattr(m, "edit_history", None) or "[]")
        if isinstance(parsed, list):
            history = ["" if x is None else str(x) for x in parsed]
    except (TypeError, ValueError, AttributeError):
        history = []
    compact = []
    for item in history:
        if not compact or compact[-1] != item:
            compact.append(item)
    stored = m.content or ""
    if len(compact) >= 2:
        return compact[-1], compact[:-1]
    if compact:
        return compact[-1] or stored, []
    return stored, []


def _utf16_to_py_index(value: str, offset: int) -> int:
    units = 0
    for i, ch in enumerate(value):
        units += 2 if ord(ch) > 0xFFFF else 1
        if units >= offset:
            return i + (units == offset)
    return len(value)


def _render_saved_text(value: str, entities_json: str) -> str:
    """Safe Telegram formatting renderer for exported HTML."""
    plain = _plain_from_saved_content(value or "")
    if not plain:
        return ""
    try:
        entities = json.loads(entities_json or "[]")
    except (TypeError, ValueError, AttributeError):
        entities = []
    if not entities:
        return html.escape(plain).replace("\n", "<br>")
    spans = []
    for e in entities:
        try:
            st = _utf16_to_py_index(plain, int(e.get("offset", 0)))
            en = _utf16_to_py_index(plain, int(e.get("offset", 0)) + int(e.get("length", 0)))
            if en > st:
                spans.append((st, en, e))
        except (TypeError, ValueError, AttributeError):
            continue
    if not spans:
        return html.escape(plain).replace("\n", "<br>")
    # Render non-overlapping/nested spans recursively.
    spans.sort(key=lambda x: (x[0], -x[1]))
    roots = []
    stack = []
    for st, en, e in spans:
        node = [st, en, e, []]
        while stack and st >= stack[-1][1]:
            stack.pop()
        if stack and en <= stack[-1][1]:
            stack[-1][3].append(node)
        else:
            roots.append(node)
        stack.append(node)

    def esc(a, b):
        return html.escape(plain[a:b]).replace("\n", "<br>")

    def render(nodes, start, end):
        out = []
        cur = start
        for st, en, e, ch in sorted(nodes, key=lambda n: (n[0], -n[1])):
            if st < cur or en > end:
                continue
            if st > cur:
                out.append(esc(cur, st))
            inner = render(ch, st, en) if ch else esc(st, en)
            typ = e.get("type", "")
            if typ == "bold":
                inner = f"<strong>{inner}</strong>"
            elif typ == "italic":
                inner = f"<em>{inner}</em>"
            elif typ == "underline":
                inner = f"<u>{inner}</u>"
            elif typ == "strikethrough":
                inner = f"<s>{inner}</s>"
            elif typ == "spoiler":
                inner = f'<span class="spoiler">{inner}</span>'
            elif typ == "code":
                inner = f"<code>{inner}</code>"
            elif typ == "pre":
                inner = f"<pre>{inner}</pre>"
            elif typ in ("blockquote", "expandable_blockquote"):
                inner = f'<blockquote class="tg-quote">{inner}</blockquote>'
            elif typ == "text_link" and str(e.get("url", "")).startswith(("https://", "http://")):
                u = html.escape(str(e.get("url", "")), quote=True)
                inner = f'<a href="{u}" rel="noopener noreferrer">{inner}</a>'
            elif typ == "url" and plain[st:en].startswith(("https://", "http://")):
                u = html.escape(plain[st:en], quote=True)
                inner = f'<a href="{u}" rel="noopener noreferrer">{inner}</a>'
            elif typ == "mention":
                u = html.escape(plain[st:en].lstrip("@"), quote=True)
                inner = f'<a href="https://t.me/{u}" rel="noopener noreferrer">{inner}</a>'
            elif typ == "text_mention":
                user = e.get("user") or {}
                uid = user.get("id") if isinstance(user, dict) else None
                if uid:
                    inner = f'<a href="tg://user?id={int(uid)}">{inner}</a>'
            elif typ == "custom_emoji":
                cid = html.escape(str(e.get("custom_emoji_id", "")), quote=True)
                inner = f'<span class="custom-emoji" data-emoji-id="{cid}">{inner}</span>'
            if ch:
                # render() already includes children but must preserve text between them.
                pass
            out.append(inner)
            cur = en
        if cur < end:
            out.append(esc(cur, end))
        return "".join(out)

    return render(roots, 0, len(plain))


def build_html_export(
    chat_title: str,
    messages: list,
    owner_id: int,
    embed_map: dict | None = None,
    *,
    part: int | None = None,
    group: bool = False,
) -> str:
    """Самодостаточная разметка и стили. Медиа через data:URI или относительные пути из ZIP."""
    embed_map = embed_map or {}
    group = group or len({m.sender_id for m in messages if not getattr(m, "outgoing", False)}) > 1

    def clean_text(s: str) -> str:
        return _plain_from_saved_content(s or "").strip()

    avatar_colors = [
        "#e57373",
        "#f06292",
        "#ba68c8",
        "#9575cd",
        "#7986cb",
        "#64b5f6",
        "#4fc3f7",
        "#4dd0e1",
        "#4db6ac",
        "#81c784",
        "#ffb74d",
        "#ff8a65",
    ]

    def get_avatar_color(name: str) -> str:
        idx = sum(ord(c) for c in (name or "?")) % len(avatar_colors)
        return avatar_colors[idx]

    bg_light_uri = "data:image/jpeg;base64," + _EXPORT_BG_LIGHT_B64
    bg_dark_uri = "data:image/jpeg;base64," + _EXPORT_BG_DARK_B64

    months_ru = [
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    ]

    msg_html_items = []
    current_date_str = None
    counts = {"all": 0, "media": 0, "voice": 0, "deleted": 0}
    seen_avatar_cls = {}

    for idx, m in enumerate(messages):
        counts["all"] += 1
        if m.is_deleted:
            counts["deleted"] += 1

        msg_date = m.created_at.date()
        date_key = m.created_at.strftime("%Y-%m-%d")
        date_slug = date_key.replace("-", "_")
        date_formatted = f"{msg_date.day} {months_ru[msg_date.month - 1]} {msg_date.year}"
        if date_formatted != current_date_str:
            current_date_str = date_formatted
            msg_html_items.append(
                f'<div id="date_{date_slug}" class="date-sep"><span>{date_formatted}</span></div>'
            )

        is_owner = getattr(m, "outgoing", bool(m.sender_id and m.sender_id == owner_id))
        row_cls = "out" if is_owner else "in"
        row_date_cls = f"date-{date_slug}"
        deleted_cls = " deleted" if m.is_deleted else ""

        sender_raw = m.sender_info or ""
        clean_name = clean_text(sender_raw) or ("Вы" if is_owner else "Собеседник")
        display_name = "Вы" if is_owner else clean_name
        initial = clean_name[0].upper() if clean_name else "?"
        avatar_bg = get_avatar_color(clean_name)
        avatar_uri = None
        if not is_owner:
            avatar_uri = (
                embed_map.get(f"__avatar__{getattr(m, 'sender_id', 0)}")
                or embed_map.get("__peer_avatar__")
                or embed_map.get("__chat_avatar__")
            )

        reactions_html = ""
        try:
            reactions = json.loads(getattr(m, "reactions_json", "{}") or "{}")
            if isinstance(reactions, dict):
                badges = []
                for rk, rc in reactions.items():
                    if int(rc or 0) > 0:
                        label = (
                            "⭐"
                            if rk == "⭐"
                            else (
                                rk.replace("custom:", "✨") if str(rk).startswith("custom:") else rk
                            )
                        )
                        badges.append(
                            f'<span class="reaction-badge">{html.escape(str(label))} <b>{int(rc)}</b></span>'
                        )
                if badges:
                    reactions_html = '<div class="reactions">' + "".join(badges) + "</div>"
        except (TypeError, ValueError, AttributeError):
            reactions_html = ""

        mtype_category = "text"
        media_html = ""
        is_sticker_only = False
        is_round_only = False

        data_uri = embed_map.get(m.local_path) if m.local_path else None
        actual_ext = os.path.splitext(m.local_path or "")[1].lower()
        conv_path = embed_map.get(f"__converted__{m.local_path}", "") if m.local_path else ""
        conv_ext = os.path.splitext(conv_path or "")[1].lower()
        # после конвертации TGS→GIF смотрим на итоговый файл / MIME data-URI
        uri_head = (data_uri or "")[:48]
        is_gif_file = actual_ext == ".gif" or conv_ext == ".gif" or "image/gif" in uri_head
        is_video_file = (
            actual_ext in {".mp4", ".webm", ".m4v", ".mov"}
            or conv_ext in {".mp4", ".webm", ".m4v", ".mov"}
            or "video/" in uri_head
        )
        is_tgs_file = actual_ext == ".tgs" and not is_gif_file and not is_video_file

        if m.media_type and data_uri:
            mt = m.media_type
            if mt == "photo":
                mtype_category = "media"
                counts["media"] += 1
                media_html = (
                    f'<div class="media-wrap">'
                    f'<a class="photo-link" href="{data_uri}" target="_blank" rel="noopener">'
                    f'<img src="{data_uri}" alt="фото" loading="lazy" decoding="async">'
                    f"</a></div>"
                )
            elif mt == "sticker":
                mtype_category = "media"
                counts["media"] += 1
                is_sticker_only = not bool((m.content or "").strip())
                if is_video_file:
                    # WebM/MP4 стикер или TGS, сконвертированный в video
                    media_html = (
                        '<div class="sticker-wrap sticker-video-wrap">'
                        f'<video class="sticker-video" autoplay loop muted playsinline webkit-playsinline '
                        f'preload="metadata" src="{data_uri}"></video></div>'
                    )
                elif is_gif_file:
                    media_html = (
                        f'<div class="sticker-wrap">'
                        f'<img src="{data_uri}" alt="анимированный стикер" loading="lazy" decoding="async">'
                        f"</div>"
                    )
                elif is_tgs_file:
                    # Не удалось сконвертировать TGS — показываем превью Telegram
                    thumb_uri = embed_map.get(f"__sticker_thumb__{getattr(m, 'id', m.msg_id)}")
                    if thumb_uri:
                        media_html = (
                            f'<div class="sticker-wrap">'
                            f'<img src="{thumb_uri}" alt="стикер" loading="lazy" decoding="async">'
                            f"</div>"
                        )
                    else:
                        # .TGS нельзя показывать через <img>: это gzip+Lottie, браузер не умеет его рисовать.
                        # Если Telegram не дал thumbnail и сервер не смог конвертировать TGS — не показываем битую картинку.
                        media_html = (
                            '<div class="sticker-wrap tgs-fallback">'
                            '<div class="tgs-fallback-icon">✦</div>'
                            '<div class="tgs-fallback-text">Анимированный стикер</div>'
                            '<div class="tgs-fallback-sub">Превью недоступно для этого стикера</div>'
                            "</div>"
                        )
                else:
                    media_html = (
                        f'<div class="sticker-wrap">'
                        f'<img src="{data_uri}" alt="стикер" loading="lazy" decoding="async">'
                        f"</div>"
                    )
            elif mt in ("video", "animation"):
                mtype_category = "media"
                counts["media"] += 1
                if is_gif_file:
                    media_html = (
                        f'<div class="media-wrap gif-wrap">'
                        f'<img src="{data_uri}" alt="GIF" loading="lazy" decoding="async">'
                        f"</div>"
                    )
                elif is_video_file:
                    media_html = (
                        f'<div class="media-wrap">'
                        f'<video class="media-video" controls playsinline '
                        f'webkit-playsinline preload="metadata" src="{data_uri}"></video>'
                        f"</div>"
                    )
                else:
                    media_html = (
                        f'<a class="file-row" href="{data_uri}" download="animation">'
                        '<div class="file-icon">GIF</div><div class="file-meta">'
                        '<div class="file-name">Анимация</div><div class="file-size">скачать исходник</div>'
                        "</div></a>"
                    )
            elif mt == "video_note":
                mtype_category = "media"
                counts["media"] += 1
                is_round_only = not bool((m.content or "").strip())
                # controls + playsinline — iPhone играет без кастомного JS
                media_html = (
                    f'<div class="round-wrap">'
                    f'<video src="{data_uri}" controls playsinline webkit-playsinline '
                    f'preload="metadata" loop></video>'
                    f"</div>"
                )
            elif mt in ("voice", "audio"):
                mtype_category = "voice"
                counts["voice"] += 1
                # Нативный controls — работает на iPhone даже без JS
                media_html = (
                    f'<div class="voice-native">'
                    f'<audio controls playsinline preload="metadata" src="{data_uri}">'
                    f"</audio></div>"
                )
            else:
                mtype_category = "file"
                fname = html.escape(os.path.basename(m.local_path or "file"))
                ext = (fname.split(".")[-1] if "." in fname else "FILE").upper()[:4]
                media_html = (
                    f'<a class="file-row" href="{data_uri}" download="{fname}">'
                    f'<div class="file-icon">{html.escape(ext)}</div>'
                    f'<div class="file-meta">'
                    f'<div class="file-name">{fname}</div>'
                    f'<div class="file-size">встроенный файл</div>'
                    f"</div></a>"
                )
        elif m.media_type and m.media_type != "text":
            mtype_category = "file"
            media_html = (
                f'<div class="media-badge">📎 {html.escape(str(m.media_type).upper())}'
                f" — {html.escape(getattr(m, 'attachment_status', 'вложение не включено'))}</div>"
            )

        live_uri = embed_map.get(getattr(m, "live_path", None))
        if live_uri:
            media_html += f'<div class="media-wrap"><video controls playsinline preload="metadata" src="{live_uri}"></video></div>'
        elif getattr(m, "live_failure", None):
            media_html += '<div class="media-badge">Live Photo · видео недоступно</div>'

        current_text, past_edits = _current_and_past_edits(m)
        raw_text = _plain_from_saved_content(current_text)
        text_html = ""
        if raw_text:
            rendered = _render_saved_text(raw_text, getattr(m, "entities_json", "[]"))
            text_html = f'<div class="text">{rendered}</div>'

        reply_html = ""
        reply_id = getattr(m, "reply_to_msg_id", None)
        if reply_id:
            target = next((x for x in messages if getattr(x, "msg_id", None) == reply_id), None)
            reply_sender = getattr(m, "reply_to_sender", None) or (
                clean_text(target.sender_info) if target else "Сообщение"
            )
            if target and getattr(target, "outgoing", False):
                reply_sender = "Вы"
            elif target and not group and reply_sender.lstrip("-").isdecimal():
                reply_sender = chat_title or "Собеседник"
            emoji = getattr(target, "sticker_emoji", None)
            labels = {
                "photo": "Фото",
                "sticker": f"Стикер {emoji}" if emoji else "Стикер",
                "video_note": "Кружок",
                "voice": "Голосовое сообщение",
                "animation": "GIF",
                "audio": "Аудио",
                "video": "Видео",
                "document": "Документ",
            }
            reply_text = getattr(m, "reply_to_text", None) or (
                _plain_from_saved_content(target.content) or labels.get(target.media_type, "Медиа")
                if target
                else "Вне этой части"
            )
            reply_text = reply_text[:117] + "…" if len(reply_text) > 120 else reply_text
            reply_html = (
                f'<a class="reply-preview" href="#msg-{reply_id}"><span class="reply-bar"></span>'
                f'<span class="reply-main"><b>{html.escape(reply_sender)}</b><span>{html.escape(reply_text or "Медиа")}</span></span></a>'
            )

            if target is None:
                reply_html = reply_html.replace(
                    f'<a class="reply-preview" href="#msg-{reply_id}">',
                    '<div class="reply-preview">',
                ).replace("</a>", "</div>")
        edit_html = ""
        if past_edits:
            items = []
            for i, old in enumerate(past_edits, 1):
                shown = html.escape(_plain_from_saved_content(str(old))).strip() or "пусто"
                items.append(f"<li><b>правка {i}</b> {shown}</li>")
            edit_html = (
                f'<details class="edits"><summary>смотреть правки ({len(past_edits)})</summary>'
                f"<ul>{''.join(items)}</ul></details>"
            )
        forward_html = _forward_block(m)

        time_str = m.created_at.strftime("%H:%M")
        del_icon = '<span class="del-mark" title="Удалено">🗑</span>' if m.is_deleted else ""
        ticks = ""
        if is_owner:
            # One check = sent. Two checks only when a trustworthy read_state is stored.
            if getattr(m, "read_state", "sent") == "read":
                ticks = (
                    '<svg class="ticks" width="17" height="12" viewBox="0 0 17 12" aria-label="прочитано" fill="none">'
                    '<path d="M1 6 4.4 9.4 10 3.2" stroke="currentColor" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/>'
                    '<path d="M6.3 6 9.7 9.4 16 2.5" stroke="currentColor" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/>'
                    "</svg>"
                )
            else:
                ticks = (
                    '<svg class="ticks" width="11" height="10" viewBox="0 0 11 10" aria-label="отправлено" fill="none">'
                    '<path d="M1 5 4.2 8.2 10 1.8" stroke="currentColor" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/>'
                    "</svg>"
                )
        meta = f'<span class="meta">{del_icon}<span class="time">{time_str}</span>{ticks}</span>'

        avatar_html = ""
        if not is_owner:
            if avatar_uri:
                sid = int(getattr(m, "sender_id", 0) or 0)
                cls = f"av{sid}"
                seen_avatar_cls.setdefault(cls, avatar_uri)
                avatar_html = f'<div class="avatar {cls}"></div>'
            else:
                avatar_html = (
                    f'<div class="avatar" style="background:{avatar_bg}">'
                    f"{html.escape(initial)}</div>"
                )

        if (is_sticker_only or is_round_only) and not reply_id:
            item = (
                f'<div id="msg-{m.msg_id}" class="msg-row {row_cls}{deleted_cls} {row_date_cls}" '
                f'data-cat="{mtype_category}" data-del="{1 if m.is_deleted else 0}" '
                f'data-search="{html.escape(_plain_from_saved_content(m.content or ""), quote=True)}">'
                f"{avatar_html}"
                f'<div class="naked">{forward_html}{media_html}'
                f'{reactions_html}<div class="naked-meta">{meta}</div></div></div>'
            )
        else:
            name_html = (
                f'<div class="sender">{html.escape(display_name)}</div>'
                if group and not is_owner
                else ""
            )
            item = (
                f'<div id="msg-{m.msg_id}" class="msg-row {row_cls}{deleted_cls} {row_date_cls}" '
                f'data-cat="{mtype_category}" data-del="{1 if m.is_deleted else 0}" '
                f'data-search="{html.escape(_plain_from_saved_content(m.content or ""), quote=True)}">'
                f"{avatar_html}"
                f'<div class="bubble">'
                f"{forward_html}{name_html}{reply_html}{media_html}{text_html}{edit_html}{reactions_html}{meta}"
                f"</div></div>"
            )
        msg_html_items.append(item)

    avatar_css = "\n".join(
        f'.{cls}{{background-image:url("{uri}");background-size:cover;background-position:center;}}'
        for cls, uri in seen_avatar_cls.items()
    )
    body = "\n".join(msg_html_items)
    title_esc = html.escape(chat_title or "Чат")
    initial_h = html.escape((chat_title or "Ч")[0].upper())
    header_avatar_uri = embed_map.get("__peer_avatar__") or embed_map.get("__chat_avatar__")
    if not header_avatar_uri and not group:
        for _m in messages:
            sid = getattr(_m, "sender_id", None)
            if sid and sid != owner_id:
                header_avatar_uri = embed_map.get(f"__avatar__{sid}")
                if header_avatar_uri:
                    break

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>{title_esc}</title>
<style>
:root {{ --day-wall:url("{bg_light_uri}"); --night:url("{bg_dark_uri}"); }}
{_GLASS_CSS}
{_ARCHIVE_CSS}
{avatar_css}
</style>
</head>
<body id="chat-start">
<div class="wallpaper"></div>
<input type="checkbox" id="themeToggle" class="ctrl-input" aria-label="Тёмная тема" checked>
<input type="checkbox" id="searchToggle" class="ctrl-input" aria-label="Поиск по архиву">
<input type="checkbox" id="filterToggle" class="ctrl-input" aria-label="Фильтры">
<input type="radio" name="tab" id="tab-all" class="ctrl-input" checked>
<input type="radio" name="tab" id="tab-media" class="ctrl-input">
<input type="radio" name="tab" id="tab-voice" class="ctrl-input">
<input type="radio" name="tab" id="tab-deleted" class="ctrl-input">
<header class="top-chrome" id="topChrome">
  <div class="chat-bar">
    <a class="return glass" href="{"index.html" if part else "#chat-start"}" aria-label="{"К содержанию" if part else "В начало"}" title="Сообщений в части">
      <svg aria-hidden="true" viewBox="0 0 24 24" width="23" height="23" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M14.75 4 7 12l7.75 8"/></svg><span class="counter">{counts["all"]}</span>
    </a>
    <div class="identity glass"><strong><span>{title_esc}</span></strong>
      <small>Архив · UTC{f" · часть {part}" if part else ""}</small>
    </div>
    <div class="header-avatar glass-icon glass">{('<img src="%s" alt="" decoding="async">' % header_avatar_uri) if header_avatar_uri else f'<span class="initials">{initial_h}</span>'}</div>
  </div>
</header>
<main class="chat-body{" group" if group else ""}" id="chatBody">
{body}
<div id="emptySearch" hidden>Ничего не найдено</div>
<div id="chat-end"></div>
<p class="footer-hint">Spydor · Офлайн-архив</p>
</main>
<nav class="tools glass" aria-label="Просмотр архива">
  <a href="#chat-start" aria-label="В начало" class="icon-btn" style="color:inherit;transform:rotate(180deg)"><svg aria-hidden="true" viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="m4 8 8 8 8-8"/></svg></a>
  <label for="searchToggle" class="icon-btn icon-search" title="Поиск" aria-label="Поиск"><svg aria-hidden="true" viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.5 20.5 16 16M17.5 10.25a7.25 7.25 0 1 1-14.5 0 7.25 7.25 0 0 1 14.5 0Z"/></svg></label>
  <label for="filterToggle" class="icon-btn icon-filter" title="Фильтр" aria-label="Фильтр">
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M3 6h18M7 12h10M10 18h4"/></svg>
  </label>
  <label for="themeToggle" class="icon-btn" title="Тема" aria-label="Тема">
    <svg class="icon-sun" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M21 14.5A8.5 8.5 0 1 1 9.5 3 7 7 0 0 0 21 14.5z"/></svg>
    <svg class="icon-moon" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="4.5"/><path d="M12 1v2M12 21v2M1 12h2M21 12h2M4 4l1.5 1.5M18.5 18.5 20 20M4 20l1.5-1.5M18.5 5.5 20 4"/></svg>
  </label>
</nav>
<div class="search-bar glass">
  <label for="searchToggle" class="icon-btn" title="Назад" aria-label="Закрыть поиск"><svg aria-hidden="true" viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14.75 4 7 12l7.75 8"/></svg></label>
  <input type="search" class="search" id="search" placeholder="Поиск" aria-label="Поиск" enterkeyhint="search" autocomplete="off">
  <span class="search-count" id="searchCount"></span>
</div>
<div class="filter-pop glass" id="filterPop">
  <label for="tab-all" class="chip chip-all">Все</label>
  <label for="tab-media" class="chip chip-media">Медиа</label>
  <label for="tab-voice" class="chip chip-voice">Голос</label>
  <label for="tab-deleted" class="chip chip-deleted">Удалённые</label>
</div>
<a class="jump-end glass glass-icon" href="#chat-end" aria-label="В конец"><svg aria-hidden="true" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m4 8 8 8 8-8"/></svg></a>
<div class="lightbox" id="lightbox" role="dialog" aria-label="Просмотр фотографии">
  <button type="button" class="lightbox-close glass glass-icon" id="lbClose" aria-label="Закрыть">×</button>
  <img id="lb-img" alt="Фото">
</div>
<script>
{_GLASS_JS}
{_ARCHIVE_JS}
</script>
</body>
</html>"""
