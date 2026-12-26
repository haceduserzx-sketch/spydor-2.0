"""HTML исходного Business-бота, строки 449–487 и 1165–2125. Только локальный рендеринг."""
import base64
from datetime import datetime
import html
import json
import os
from pathlib import Path

_ASSETS = Path(__file__).with_name("assets")
_EXPORT_BG_LIGHT_B64 = base64.b64encode((_ASSETS / "light.jpg").read_bytes()).decode()
_EXPORT_BG_DARK_B64 = base64.b64encode((_ASSETS / "dark.jpg").read_bytes()).decode()


def _plain_from_saved_content(value):
    # Новый адаптер передаёт обычный текст без вставленных тегов Bot API.
    return value or ""


def _forward_block(m) -> str:
    raw = None  # Пилот не принимает внешние ссылки и пересылки
    if not raw:
        return ""
    try:
        data = json.loads(raw)
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    name = html.escape(str(data.get("name") or "неизвестно"))
    url = data.get("url") or ""
    if url:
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
    except Exception:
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
        entities = []  # Форматирование отключено до проверки URL
    except Exception:
        entities = []
    if not entities:
        return html.escape(plain).replace("\n", "<br>")
    spans=[]
    for e in entities:
        try:
            st=_utf16_to_py_index(plain,int(e.get("offset",0)))
            en=_utf16_to_py_index(plain,int(e.get("offset",0))+int(e.get("length",0)))
            if en>st: spans.append((st,en,e))
        except Exception:
            pass
    if not spans:
        return html.escape(plain).replace("\n","<br>")
    # Render non-overlapping/nested spans recursively.
    spans.sort(key=lambda x:(x[0],-x[1]))
    roots=[]; stack=[]
    for st,en,e in spans:
        node=[st,en,e,[]]
        while stack and st>=stack[-1][1]:
            stack.pop()
        if stack and en<=stack[-1][1]:
            stack[-1][3].append(node)
        else:
            roots.append(node)
        stack.append(node)
    def esc(a,b): return html.escape(plain[a:b]).replace("\n","<br>")
    def render(nodes, start, end):
        out=[]; cur=start
        for st,en,e,ch in sorted(nodes,key=lambda n:(n[0],-n[1])):
            if st<cur or en>end: continue
            if st>cur: out.append(esc(cur,st))
            inner=render(ch,st,en) if ch else esc(st,en)
            typ=e.get("type","")
            if typ=="bold": inner=f"<strong>{inner}</strong>"
            elif typ=="italic": inner=f"<em>{inner}</em>"
            elif typ=="underline": inner=f"<u>{inner}</u>"
            elif typ=="strikethrough": inner=f"<s>{inner}</s>"
            elif typ=="spoiler": inner=f'<span class="spoiler">{inner}</span>'
            elif typ=="code": inner=f"<code>{inner}</code>"
            elif typ=="pre": inner=f"<pre>{inner}</pre>"
            elif typ in ("blockquote","expandable_blockquote"): inner=f'<blockquote class="tg-quote">{inner}</blockquote>'
            elif typ=="text_link":
                u=html.escape(str(e.get("url","")),quote=True); inner=f'<a href="{u}" rel="noopener noreferrer">{inner}</a>'
            elif typ=="url":
                u=html.escape(plain[st:en],quote=True); inner=f'<a href="{u}" rel="noopener noreferrer">{inner}</a>'
            elif typ=="mention":
                u=html.escape(plain[st:en].lstrip("@"),quote=True); inner=f'<a href="https://t.me/{u}" rel="noopener noreferrer">{inner}</a>'
            elif typ=="text_mention":
                user=e.get("user") or {}; uid=user.get("id") if isinstance(user,dict) else None
                if uid: inner=f'<a href="tg://user?id={int(uid)}">{inner}</a>'
            elif typ=="custom_emoji":
                cid=html.escape(str(e.get("custom_emoji_id","")),quote=True)
                inner=f'<span class="custom-emoji" data-emoji-id="{cid}">{inner}</span>'
            if ch:
                # render() already includes children but must preserve text between them.
                pass
            out.append(inner); cur=en
        if cur<end: out.append(esc(cur,end))
        return "".join(out)
    return render(roots,0,len(plain))

def _slug_token(token: str) -> str:
    import re
    return re.sub(r"[^0-9A-Za-zА-Яа-яЁё_-]+", "_", token).strip("_")


def build_html_export(
    chat_title: str,
    messages: list,
    owner_id: int,
    embed_map: dict | None = None,
) -> str:
    """
    Один самодостаточный HTML: все медиа внутри как data:URI.
    На iPhone достаточно открыть один файл — без папки media/.
    embed_map: {local_path: data_uri} — подготовить через _prepare_embed_map.
    """
    import re
    from collections import Counter

    embed_map = embed_map or {}

    # Индекс для просмотра/поиска без JavaScript. В Telegram Files это особенно важно:
    # ссылки-якоря и CSS :target/:has продолжают работать даже в урезанном viewer.
    stopwords = {
        "это", "как", "так", "вот", "для", "что", "когда", "где", "кто", "она", "они",
        "его", "ее", "ему", "им", "мы", "вы", "меня", "тебя", "тут", "там", "уже", "ещё",
        "еще", "или", "если", "из", "на", "по", "за", "от", "до", "не", "ни", "да", "нет",
        "но", "а", "и", "в", "во", "с", "со", "о", "об", "у", "к", "ко", "же", "бы",
        "то", "ли", "ну", "я", "ты", "он", "the", "and", "for", "with", "that", "this",
        "you", "are", "not", "was", "but", "from", "have", "has"
    }
    token_re = re.compile(r"[0-9A-Za-zА-Яа-яЁё_]{3,}")
    token_counter = Counter()
    message_tokens = {}
    for i, m in enumerate(messages):
        source = re.sub(r"<[^>]+>", " ", m.content or "").lower()
        toks = {t for t in token_re.findall(source) if t not in stopwords and not t.isdigit()}
        message_tokens[i] = toks
        token_counter.update(toks)
    indexed_tokens = []  # не создаём сотни CSS-фильтров: это заметно ускоряет большие экспорты
    indexed_set = set(indexed_tokens)
    word_index = []
    date_counter = Counter(m.created_at.strftime("%Y-%m-%d") for m in messages)
    date_index = []
    for d in sorted(date_counter, reverse=True):
        dt = datetime.strptime(d, "%Y-%m-%d")
        slug = d.replace("-", "_")
        date_index.append(f'<a class="word-chip" href="#date_{slug}">{dt.strftime("%d.%m.%Y")} <span>{date_counter[d]}</span></a>')
    date_index_html = "".join(date_index)
    for tok in indexed_tokens:
        slug = _slug_token(tok)
        if not slug:
            continue
        word_index.append(
            f'<label class="word-chip" for="wf_{slug}">'
            f'<input type="checkbox" class="wf" id="wf_{slug}">'
            f'{html.escape(tok)} <span>{token_counter[tok]}</span></label>'
        )
    word_index_html = '<span class="word-hint">Поиск доступен через 🔎</span>'

    def clean_text(s: str) -> str:
        return _plain_from_saved_content(s or "").strip()

    avatar_colors = [
        "#e57373", "#f06292", "#ba68c8", "#9575cd", "#7986cb",
        "#64b5f6", "#4fc3f7", "#4dd0e1", "#4db6ac", "#81c784",
        "#ffb74d", "#ff8a65",
    ]

    def get_avatar_color(name: str) -> str:
        idx = sum(ord(c) for c in (name or "?")) % len(avatar_colors)
        return avatar_colors[idx]

    from urllib.parse import quote
    bg_light_uri = "data:image/jpeg;base64," + _EXPORT_BG_LIGHT_B64
    bg_dark_uri = "data:image/jpeg;base64," + _EXPORT_BG_DARK_B64

    months_ru = [
        "января", "февраля", "марта", "апреля", "мая", "июня",
        "июля", "августа", "сентября", "октября", "ноября", "декабря",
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

        is_owner = (m.sender_id == owner_id) if m.sender_id else False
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
                        label = "⭐" if rk == "⭐" else (rk.replace("custom:", "✨") if str(rk).startswith("custom:") else rk)
                        badges.append(f'<span class="reaction-badge">{html.escape(str(label))} <b>{int(rc)}</b></span>')
                if badges:
                    reactions_html = '<div class="reactions">' + "".join(badges) + '</div>'
        except Exception:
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
                            '</div>'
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
                        f'</div>'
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
                        '</div></a>'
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
                    f'</audio></div>'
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
                f' — файл не удалось встроить</div>'
            )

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
            reply_sender = getattr(m, "reply_to_sender", None) or (clean_text(target.sender_info) if target else "Сообщение")
            reply_text = getattr(m, "reply_to_text", None) or (_plain_from_saved_content(target.content) if target else "Медиа")
            reply_text = reply_text[:117] + "…" if len(reply_text) > 120 else reply_text
            reply_html = (f'<a class="reply-preview" href="#msg-{reply_id}"><span class="reply-bar"></span>'
                          f'<span class="reply-main"><b>{html.escape(reply_sender)}</b><span>{html.escape(reply_text or "Медиа")}</span></span></a>')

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
        del_icon = (
            '<span class="del-mark" title="Удалено">🗑</span>' if m.is_deleted else ""
        )
        ticks = ""
        if is_owner:
            # One check = sent. Two checks only when a trustworthy read_state is stored.
            if getattr(m, "read_state", "sent") == "read":
                ticks = (
                    '<svg class="ticks" width="17" height="12" viewBox="0 0 17 12" aria-label="прочитано" fill="none">'
                    '<path d="M1 6 4.4 9.4 10 3.2" stroke="currentColor" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/>'
                    '<path d="M6.3 6 9.7 9.4 16 2.5" stroke="currentColor" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/>'
                    '</svg>'
                )
            else:
                ticks = (
                    '<svg class="ticks" width="11" height="10" viewBox="0 0 11 10" aria-label="отправлено" fill="none">'
                    '<path d="M1 5 4.2 8.2 10 1.8" stroke="currentColor" stroke-width="1.45" stroke-linecap="round" stroke-linejoin="round"/>'
                    '</svg>'
                )
        meta = (
            f'<span class="meta">{del_icon}'
            f'<span class="time">{time_str}</span>{ticks}</span>'
        )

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

        word_classes = " ".join(
            f"has-word-{_slug_token(t)}" for t in sorted(message_tokens.get(idx, set()) & indexed_set)
            if _slug_token(t)
        )
        row_word_class = f" {word_classes}" if word_classes else ""

        if is_sticker_only or is_round_only:
            item = (
                f'<div id="msg-{m.msg_id}" class="msg-row {row_cls}{deleted_cls} {row_date_cls}{row_word_class}" '
                f'data-cat="{mtype_category}" data-del="{1 if m.is_deleted else 0}" '
                f'data-search="{html.escape(_plain_from_saved_content(m.content or ""), quote=True)}">'
                f"{avatar_html}"
                f'<div class="naked">{forward_html}{media_html}'
                f'{reactions_html}<div class="naked-meta">{meta}</div></div></div>'
            )
        else:
            name_html = (
                f'<div class="sender">{html.escape(display_name)}</div>'
                if not is_owner
                else ""
            )
            item = (
                f'<div id="msg-{m.msg_id}" class="msg-row {row_cls}{deleted_cls} {row_date_cls}{row_word_class}" '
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
    nojs_rules = [
        'body:has(.wf:checked) .msg-row { display: none !important; }',
    ]
    for tok in indexed_tokens:
        slug = _slug_token(tok)
        if slug:
            nojs_rules.append(
                f'body:has(#wf_{slug}:checked) .msg-row.has-word-{slug} {{ display: flex !important; }}'
            )
    date_rules = []
    for d in date_counter:
        slug = d.replace("-", "_")
        date_rules.append(f'body:has(#date_{slug}:target) .msg-row:not(.date-{slug}) {{ display:none !important; }}')
        date_rules.append(f'body:has(#date_{slug}:target) .date-sep:not(#date_{slug}) {{ display:none !important; }}')
    nojs_css = "\n".join(date_rules)
    title_esc = html.escape(chat_title or "Чат")
    initial_h = html.escape((chat_title or "Ч")[0].upper())
    header_avatar_uri = embed_map.get("__peer_avatar__") or embed_map.get("__chat_avatar__")
    if not header_avatar_uri:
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
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>{title_esc}</title>
<style>
:root {{
  --tg-blue: #3390ec;
  --page-bg: #c8d4c0;
  --header-bg: rgba(255,255,255,.94);
  --border: rgba(0,0,0,.08);
  --muted: #6d7883;
  --out-bg: #e7ffdb;
  --out-text: #000;
  --in-bg: #ffffff;
  --in-text: #111;
  --bubble-shadow: 0 1px 2px rgba(0,0,0,.12);
  --date-bg: rgba(0,0,0,.2);
  --date-fg: #fff;
  --voice-bar: #3390ec;
  --file-icon-bg: rgba(51,144,236,.12);
  --chrome-h: 52px;
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html {{ background: var(--page-bg); }}
body {{
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  background: transparent;
  color: var(--in-text);
  min-height: 100%;
  overflow-x: hidden;
  -webkit-tap-highlight-color: transparent;
  touch-action: pan-y;
}}
.wallpaper {{
  position: fixed; inset: 0; z-index: 0; pointer-events: none;
  background-color: var(--page-bg);
  background-image: url("{bg_light_uri}");
  background-repeat: repeat; background-position: center top; background-size: 750px auto;
}}
body:has(#themeToggle:checked) .wallpaper {{ background-image: url("{bg_dark_uri}"); }}
.top-chrome {{
  position: fixed; top: 0; left: 0; right: 0; z-index: 200;
  background: var(--header-bg);
  backdrop-filter: blur(18px);
  -webkit-backdrop-filter: blur(18px);
  border-bottom: 1px solid var(--border);
  transform: translateY(0);
  transition: transform .22s cubic-bezier(.22,1,.36,1);
  will-change: transform;
}}
.top-chrome.is-hidden {{ transform: translateY(-110%); pointer-events: none; }}
.bar, .search-bar {{
  display: flex; align-items: center; gap: 8px;
  max-width: 720px; margin: 0 auto;
  min-height: 52px;
  padding: 4px 8px 4px 10px;
  padding-top: max(4px, env(safe-area-inset-top));
}}
.search-bar {{ display: none; }}
body:has(#searchToggle:checked) .search-bar {{ display: flex; }}
body:has(#searchToggle:checked) .bar {{ display: none; }}
body:has(#searchToggle:checked) .filter-pop {{ display: none !important; }}
.header-avatar {{
  width: 36px; height: 36px; border-radius: 50%; overflow: hidden;
  background: linear-gradient(135deg, #8e54e9, #4776e6);
  color: #fff; font-weight: 600; font-size: 15px;
  display: flex; align-items: center; justify-content: center; flex-shrink: 0;
}}
.header-avatar img {{ width:100%; height:100%; object-fit:cover; display:block; }}
.header-info {{ flex: 1; min-width: 0; }}
.header-name {{
  font-weight: 600; font-size: 16px; line-height: 1.2;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}}
.header-status {{ font-size: 12px; color: var(--muted); line-height: 1.2; margin-top: 1px; }}
.header-actions {{ display: flex; gap: 0; flex-shrink: 0; }}
.icon-btn {{
  width: 40px; height: 40px;
  display: inline-flex; align-items: center; justify-content: center;
  background: transparent; border: none; color: var(--tg-blue);
  border-radius: 50%; cursor: pointer; padding: 0;
  touch-action: manipulation; -webkit-user-select: none; user-select: none;
  position: relative;
}}
body:has(#searchToggle:checked) .icon-search,
body:has(#filterToggle:checked) .icon-filter,
.icon-btn:hover {{ background: rgba(51,144,236,.12); }}
.search {{
  flex: 1; min-width: 0; padding: 8px 12px; border: none; border-radius: 18px;
  background: rgba(128,128,128,.12); color: inherit; font-size: 16px; outline: none;
  -webkit-appearance: none; appearance: none; min-height: 36px;
}}
.search-count {{ flex-shrink: 0; font-size: 12px; font-weight: 600; color: var(--muted); min-width: 1.5em; text-align: center; }}
.filter-pop {{
  display: none; position: absolute; top: calc(100% + 6px); left: 50%;
  transform: translateX(-50%); width: min(calc(100% - 16px), 720px);
  gap: 6px; padding: 8px;
  background: var(--header-bg); border: 1px solid var(--border); border-radius: 16px;
  box-shadow: 0 10px 28px rgba(0,0,0,.16);
}}
body:has(#filterToggle:checked):not(:has(#searchToggle:checked)) .filter-pop {{ display: flex; }}
.chip {{
  flex: 1; border: none; border-radius: 12px; padding: 8px 6px; font-size: 13px;
  cursor: pointer; background: rgba(128,128,128,.12); color: var(--muted);
  line-height: 1.2; min-height: 36px;
  touch-action: manipulation;
}}
.chip.active,
body:has(#tab-all:checked) .chip-all,
body:has(#tab-media:checked) .chip-media,
body:has(#tab-voice:checked) .chip-voice,
body:has(#tab-deleted:checked) .chip-deleted {{
  background: var(--tg-blue); color: #fff; font-weight: 600;
}}
.ctrl-input {{ position: absolute; opacity: 0; pointer-events: none; width: 0; height: 0; }}
label.chip, label.icon-btn {{ display: inline-flex; align-items: center; justify-content: center; cursor: pointer; }}
body:has(#tab-media:checked) .msg-row:not([data-cat="media"]) {{ display: none !important; }}
body:has(#tab-voice:checked) .msg-row:not([data-cat="voice"]) {{ display: none !important; }}
body:has(#tab-deleted:checked) .msg-row:not([data-del="1"]) {{ display: none !important; }}
.msg-row[data-hide-search="1"] {{ display: none !important; }}
body:has(#themeToggle:checked) {{
  --page-bg: #0b1218;
  --header-bg: rgba(23,33,43,.96);
  --border: rgba(255,255,255,.06);
  --muted: #7f91a4;
  --out-bg: #9349f4;
  --out-text: #fff;
  --in-bg: #182533;
  --in-text: #f5f5f5;
  --bubble-shadow: 0 1px 3px rgba(0,0,0,.35);
  --date-bg: rgba(16,23,29,.7);
  --date-fg: #fff;
  --voice-bar: #6ab3f3;
  --file-icon-bg: rgba(106,179,243,.15);
  color: #f5f5f5;
}}
html:has(#themeToggle:checked) {{ background: #0b1218; }}
.icon-sun {{ display: none; }}
body:has(#themeToggle:checked) .icon-moon {{ display: none; }}
body:has(#themeToggle:checked) .icon-sun {{ display: block; }}
.chat-body {{
  position: relative; z-index: 1;
  max-width: 720px; margin: 0 auto;
  padding: 10px 8px 48px;
  padding-top: calc(var(--chrome-h) + env(safe-area-inset-top, 0px) + 8px);
  display: flex; flex-direction: column; gap: 2px;
  background: transparent; width: 100%;
  overflow-x: hidden; box-sizing: border-box;
}}
.date-sep {{
  align-self: center; margin: 12px 0 8px;
  background: var(--date-bg); color: var(--date-fg);
  font-size: 12.5px; font-weight: 600; padding: 5px 13px; border-radius: 12px;
  backdrop-filter: blur(4px);
  pointer-events: none; z-index: 1;
  scroll-margin-top: 64px;
}}
.msg-row {{
  scroll-margin-top: 64px;
  display: flex; align-items: flex-end; gap: 6px;
  margin: 1px 6px; max-width: 100%; box-sizing: border-box;
}}
.msg-row.out {{ justify-content: flex-end; }}
.msg-row.in {{ justify-content: flex-start; }}
.msg-row.deleted {{ opacity: .78; }}
.msg-row.deleted .bubble {{ outline: 1px dashed rgba(255,82,82,.55); }}
.avatar {{
  width: 32px; height: 32px; border-radius: 50%;
  color: #fff; font-size: 13px; font-weight: 600;
  display: flex; align-items: center; justify-content: center; overflow:hidden;
  flex-shrink: 0; margin-bottom: 2px;
}}
.avatar img {{ width:100%; height:100%; object-fit:cover; display:block; }}
.msg-row.out .avatar {{ display: none; }}
.bubble {{
  max-width: min(78%, 420px);
  padding: 6px 10px 4px;
  border-radius: 16px;
  font-size: 15px; line-height: 1.38;
  box-shadow: var(--bubble-shadow);
  word-wrap: break-word; overflow-wrap: anywhere;
  white-space: pre-wrap;
  position: relative;
  box-sizing: border-box;
}}
.msg-row.out .bubble {{
  background: var(--out-bg); color: var(--out-text);
  border-bottom-right-radius: 5px;
}}
.msg-row.in .bubble {{
  background: var(--in-bg); color: var(--in-text);
  border-bottom-left-radius: 5px;
}}
.sender {{ font-size: 13px; font-weight: 600; color: var(--tg-blue); margin-bottom: 2px; }}
.fwd {{ font-size: 13px; line-height: 1.3; margin: 0 0 4px; }}
.fwd-label {{ color: var(--muted); font-weight: 500; margin-right: 4px; }}
.fwd a, .fwd b {{ color: var(--tg-blue); font-weight: 600; text-decoration: none; }}
.fwd-sig {{ color: var(--muted); font-weight: 400; }}
.edits summary {{ cursor: pointer; }}
.edits li {{ margin: 3px 0; font-size: 13px; white-space: pre-wrap; }}
.edits li b {{ color: var(--tg-blue); font-weight: 600; margin-right: 4px; }}
.text {{ margin: 2px 0; }}
.meta {{
  float: right; margin: 2px 0 -2px 8px;
  font-size: 11.5px; color: var(--muted);
  display: inline-flex; align-items: center; gap: 3px;
  white-space: nowrap;
}}
.msg-row.out .meta {{ color: rgba(0,0,0,.45); }}
body:has(#themeToggle:checked) .msg-row.out .meta {{ color: rgba(255,255,255,.82); }}
body:has(#themeToggle:checked) .msg-row.out .bubble {{ color:#fff; }}
.ticks {{ display:inline-block; vertical-align:-2px; opacity:.9; flex:none; overflow:visible; }}
.msg-row:target .bubble, .msg-row:target .naked {{ outline:2px solid rgba(51,144,236,.72); outline-offset:2px; }}
.del-mark {{ font-size: 11px; }}
.media-wrap {{
  margin: 4px 0 2px; border-radius: 10px; overflow: hidden;
  background: rgba(0,0,0,.06); min-height: 40px; max-width: 100%;
}}
.media-wrap img {{
  display: block; width: 100%; max-width: 100%; max-height: 360px;
  height: auto; object-fit: contain; cursor: pointer; border-radius: 10px;
}}
.media-video {{
  display: block; width: 100%; max-width: 100%; max-height: 360px;
  background: #000; border-radius: 10px;
}}
.sticker-wrap {{ max-width: 100%; overflow: hidden; }}
.sticker-wrap img, .sticker-video {{
  width: 140px; height: 140px; max-width: min(140px, 40vw);
  object-fit: contain; display: block;
}}
.sticker-video {{ border-radius: 12px; background: transparent; }}
.naked {{ position: relative; max-width: 78%; overflow: hidden; }}
.tgs-wrap {{ display:flex; flex-direction:column; align-items:flex-start; gap:8px; }}
.tgs-thumb {{ width:150px; height:150px; object-fit:contain; display:block; border-radius:12px; background:transparent; }}
.tgs-thumb-empty {{ display:grid; place-items:center; font-size:54px; color:var(--tg-blue); background:rgba(128,128,128,.08); }}
.tgs-card {{ display:flex; align-items:center; gap:10px; max-width:100%; padding:9px 10px; border-radius:12px; background:rgba(128,128,128,.10); }}
.tgs-text {{ display:flex; flex-direction:column; min-width:0; gap:2px; }}
.tgs-text b {{ font-size:13px; }}
.tgs-text span {{ font-size:11px; color:var(--muted); }}
.tgs-download {{ flex:none; display:inline-flex; align-items:center; justify-content:center; min-height:34px; padding:0 11px; border-radius:10px; background:var(--tg-blue); color:#fff; text-decoration:none; font-size:13px; font-weight:600; }}
.naked-meta {{
  position: absolute; right: 6px; bottom: 6px;
  background: rgba(0,0,0,.4); color: #fff;
  font-size: 11px; padding: 2px 6px; border-radius: 9px;
  display: inline-flex; align-items: center; gap: 3px;
  pointer-events: none;
}}
.naked-meta .meta {{ float: none; margin: 0; color: #fff; }}
.round-wrap {{
  position: relative; width: 200px; height: 200px;
  border-radius: 50%; overflow: hidden; cursor: pointer;
  box-shadow: 0 1px 4px rgba(0,0,0,.25); background: #111;
  -webkit-touch-callout: none; user-select: none;
  touch-action: manipulation;
}}
.round-wrap video {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
.voice-native {{ display:flex; align-items:center; min-width: 200px; max-width: 280px; padding: 2px 0; }}
.voice-native audio {{ width: 220px; height: 36px; }}
.file-row {{
  display: flex; align-items: center; gap: 10px;
  min-width: 180px; max-width: 280px; text-decoration: none;
  color: inherit; padding: 4px 2px;
  touch-action: manipulation;
}}
.file-icon {{
  width: 42px; height: 42px; border-radius: 10px;
  background: var(--file-icon-bg); color: var(--tg-blue);
  font-size: 11px; font-weight: 700;
  display: flex; align-items: center; justify-content: center; flex-shrink: 0;
}}
.file-name {{
  font-size: 14.5px; font-weight: 500;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 180px;
}}
.file-size {{ font-size: 12.5px; color: var(--muted); }}
.media-badge {{ font-size: 13px; color: var(--muted); padding: 4px 0; }}
.edits {{
  margin-top: 4px; font-size: 11px; color: var(--muted);
  background: rgba(0,0,0,.06); padding: 4px 8px; border-radius: 6px;
}}
body:has(#themeToggle:checked) .edits {{ background: rgba(255,255,255,.06); }}
.edits ul {{ margin: 4px 0 0 14px; }}
.lightbox {{
  display: none; position: fixed; inset: 0; z-index: 500;
  background: rgba(0,0,0,.92);
  align-items: center; justify-content: center; padding: 16px;
}}
.lightbox.open {{ display: flex; }}
.lightbox img, .lightbox video {{ max-width: 100%; max-height: 100%; border-radius: 6px; }}
.lightbox-close {{
  position: absolute; top: 14px; right: 14px;
  width: 40px; height: 40px; border-radius: 50%;
  background: rgba(255,255,255,.15); color: #fff;
  display: flex; align-items: center; justify-content: center;
  font-size: 22px; cursor: pointer; border: none;
  touch-action: manipulation;
}}
.reactions {{ display:flex; flex-wrap:wrap; gap:4px; clear:both; margin-top:5px; }}
.reaction-badge {{ display:inline-flex; align-items:center; gap:3px; padding:2px 7px; border-radius:10px; background:rgba(51,144,236,.12); color:var(--in-text); font-size:11px; line-height:1.2; border:1px solid rgba(51,144,236,.12); }}
.reaction-badge b {{ font-weight:600; color:var(--muted); }}
.tgs-fallback {{ width:150px; min-height:150px; border-radius:14px; background:rgba(128,128,128,.10); display:flex; flex-direction:column; align-items:center; justify-content:center; text-align:center; padding:14px; }}
.tgs-fallback-icon {{ font-size:42px; line-height:1; color:var(--tg-blue); }}
.tgs-fallback-text {{ margin-top:8px; font-size:13px; font-weight:600; }}
.tgs-fallback-sub {{ margin-top:3px; font-size:11px; color:var(--muted); }}
.reply-preview {{ display:flex; gap:8px; margin:2px 0 6px; padding:4px 7px; text-decoration:none; color:inherit; max-width:100%; border-radius:7px; background:rgba(128,128,128,.10); }}
.reply-bar {{ width:3px; border-radius:3px; background:var(--tg-blue); flex:none; }}
.reply-main {{ display:flex; flex-direction:column; min-width:0; line-height:1.15; }}
.reply-main b {{ color:var(--tg-blue); font-size:12px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.reply-main span {{ font-size:12px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; opacity:.82; }}
.jump-controls {{ position:fixed; right:max(12px,env(safe-area-inset-right)); bottom:max(14px,env(safe-area-inset-bottom)); z-index:400; display:flex; flex-direction:column; gap:8px; }}
.jump-controls a {{ width:42px; height:42px; border-radius:50%; display:grid; place-items:center; text-decoration:none; background:var(--header-bg); color:var(--tg-blue); box-shadow:0 2px 8px rgba(0,0,0,.18); backdrop-filter:blur(10px); font-size:16px; }}
.footer-hint {{
  position: relative; z-index: 1;
  text-align: center; padding: 8px 16px 28px; font-size: 12px; color: var(--muted);
}}
@media (max-width: 480px) {{
  .bubble {{ max-width: 85%; font-size: 15.5px; }}
  .round-wrap {{ width: 170px; height: 170px; }}
  .header-avatar {{ width: 34px; height: 34px; font-size: 14px; }}
  .media-wrap img, .media-video {{ max-height: 320px; }}
  .sticker-wrap img, .sticker-video {{ width: 128px; height: 128px; max-width: 38vw; }}
}}
@media (prefers-reduced-motion: reduce) {{
  .top-chrome {{ transition: none; }}
}}
{avatar_css}
</style>
</head>
<body id="chat-start">
<div class="wallpaper"></div>
<input type="checkbox" id="themeToggle" class="ctrl-input">
<input type="checkbox" id="searchToggle" class="ctrl-input">
<input type="checkbox" id="filterToggle" class="ctrl-input">
<input type="radio" name="tab" id="tab-all" class="ctrl-input" checked>
<input type="radio" name="tab" id="tab-media" class="ctrl-input">
<input type="radio" name="tab" id="tab-voice" class="ctrl-input">
<input type="radio" name="tab" id="tab-deleted" class="ctrl-input">

<header class="top-chrome" id="topChrome">
  <div class="bar">
    <div class="header-avatar">{('<img src="%s" alt="" loading="lazy" decoding="async">' % header_avatar_uri) if header_avatar_uri else initial_h}</div>
    <div class="header-info">
      <div class="header-name">{title_esc}</div>
      <div class="header-status">{counts["all"]} сообщ.</div>
    </div>
    <div class="header-actions">
      <label for="filterToggle" class="icon-btn icon-filter" title="Фильтр" aria-label="Фильтр">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M7 12h10M10 18h4"/></svg>
      </label>
      <label for="searchToggle" class="icon-btn icon-search" title="Поиск" aria-label="Поиск">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.2-3.2"/></svg>
      </label>
      <label for="themeToggle" class="icon-btn" title="Тема" aria-label="Тема">
        <svg class="icon-moon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M21 14.5A8.5 8.5 0 1 1 9.5 3 7 7 0 0 0 21 14.5z"/></svg>
        <svg class="icon-sun" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
      </label>
    </div>
  </div>
  <div class="search-bar">
    <label for="searchToggle" class="icon-btn" title="Назад" aria-label="Назад">
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M15 18l-6-6 6-6"/></svg>
    </label>
    <input type="text" class="search" id="search" placeholder="Поиск" enterkeyhint="search" autocomplete="off">
    <span class="search-count" id="searchCount"></span>
  </div>
  <div class="filter-pop" id="filterPop">
    <label for="tab-all" class="chip chip-all">Все</label>
    <label for="tab-media" class="chip chip-media">Медиа</label>
    <label for="tab-voice" class="chip chip-voice">Голос</label>
    <label for="tab-deleted" class="chip chip-deleted">Удалённые</label>
  </div>
</header>

<main class="chat-body" id="chatBody">
{body}
    <div id="chat-end"></div>
</main>
<p class="footer-hint">Офлайн-архив · вложения в пилоте не скачиваются</p>
<nav class="jump-controls" aria-label="Навигация"><a href="#chat-start" title="В начало">↑</a><a href="#chat-end" title="В конец">↓</a></nav>

<div class="lightbox" id="lightbox">
  <button type="button" class="lightbox-close" id="lbClose">×</button>
  <img id="lb-img" src="" alt="" style="display:none">
  <video id="lb-vid" controls playsinline webkit-playsinline src="" style="display:none"></video>
</div>

<script>
(function () {{
  var chrome = document.getElementById('topChrome');
  var lastY = window.scrollY || 0;
  var ticking = false;
  function onScroll() {{
    var y = window.scrollY || document.documentElement.scrollTop || 0;
    if (!chrome) return;
    if (y < 24) chrome.classList.remove('is-hidden');
    else if (y > lastY + 8) {{
      chrome.classList.add('is-hidden');
      var ft = document.getElementById('filterToggle');
      if (ft) ft.checked = false;
    }} else if (y < lastY - 8) chrome.classList.remove('is-hidden');
    lastY = y;
    ticking = false;
  }}
  function onScrollRAF() {{
    if (!ticking) {{ ticking = true; requestAnimationFrame(onScroll); }}
  }}
  window.addEventListener('scroll', onScrollRAF, {{ passive: true }});
  document.addEventListener('scroll', onScrollRAF, {{ passive: true, capture: true }});

  function applySearch() {{
    var input = document.getElementById('search');
    var q = ((input && input.value) || '').toLocaleLowerCase().trim();
    var rows = document.querySelectorAll('.msg-row');
    var n = 0;
    for (var i = 0; i < rows.length; i++) {{
      var r = rows[i];
      var text = (r.getAttribute('data-search') || r.textContent || '').toLocaleLowerCase();
      if (q && text.indexOf(q) < 0) r.setAttribute('data-hide-search', '1');
      else {{ r.removeAttribute('data-hide-search'); n++; }}
    }}
    var cnt = document.getElementById('searchCount');
    if (cnt) cnt.textContent = q ? String(n) : '';
  }}
  function clearSearch() {{
    var input = document.getElementById('search');
    if (input) input.value = '';
    var rows = document.querySelectorAll('.msg-row');
    for (var i = 0; i < rows.length; i++) rows[i].removeAttribute('data-hide-search');
    var cnt = document.getElementById('searchCount');
    if (cnt) cnt.textContent = '';
  }}
  var input = document.getElementById('search');
  if (input) {{
    input.addEventListener('input', applySearch);
    input.addEventListener('keydown', function (e) {{ if (e.key === 'Enter') applySearch(); }});
  }}
  var st = document.getElementById('searchToggle');
  if (st) st.addEventListener('change', function () {{
    if (!st.checked) clearSearch();
    else if (input) setTimeout(function () {{ input.focus(); }}, 40);
  }});
  document.querySelectorAll('.filter-pop .chip').forEach(function (el) {{
    el.addEventListener('click', function () {{
      var ft = document.getElementById('filterToggle');
      if (ft) ft.checked = false;
    }});
  }});

  var lb = document.getElementById('lightbox');
  var lbImg = document.getElementById('lb-img');
  var lbVid = document.getElementById('lb-vid');
  var lbClose = document.getElementById('lbClose');
  function openLb(src, isVid) {{
    if (!lb) return;
    if (isVid) {{
      if (lbImg) lbImg.style.display = 'none';
      if (lbVid) {{ lbVid.style.display = 'block'; lbVid.src = src; }}
    }} else {{
      if (lbVid) {{ lbVid.pause(); lbVid.removeAttribute('src'); lbVid.style.display = 'none'; }}
      if (lbImg) {{ lbImg.style.display = 'block'; lbImg.src = src; }}
    }}
    lb.classList.add('open');
  }}
  function closeLb() {{
    if (!lb) return;
    lb.classList.remove('open');
    if (lbVid) {{ lbVid.pause(); lbVid.removeAttribute('src'); }}
  }}
  document.querySelectorAll('.photo-link').forEach(function (a) {{
    a.addEventListener('click', function (e) {{
      e.preventDefault();
      var img = a.querySelector('img');
      if (img) openLb(img.getAttribute('src'), false);
    }});
  }});
  if (lbClose) lbClose.addEventListener('click', closeLb);
  if (lb) lb.addEventListener('click', function (e) {{ if (e.target === lb) closeLb(); }});
  document.addEventListener('keydown', function (e) {{ if (e.key === 'Escape') closeLb(); }});
}})();
</script>
</body>
</html>"""
