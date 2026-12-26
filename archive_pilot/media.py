"""Разовые вложения. Никаких file_id Bot API или транскодирования."""

import asyncio
from pathlib import Path
from urllib.parse import urlsplit

from .history import normalize
from .td import TelegramError

FIELDS = {
    "messageVideo": ("video", "video", "mp4"),
    "messageVideoNote": ("video_note", "video", "mp4"),
    "messageVoiceNote": ("voice_note", "voice", "ogg"),
    "messageDocument": ("document", "document", "bin"),
    "messageAnimation": ("animation", "animation", "mp4"),
    "messageSticker": ("sticker", "sticker", "webp"),
    "messageAudio": ("audio", "audio", "bin"),
}
SAFE_SUFFIXES = set(
    "jpg jpeg png gif webp webm mp4 mov mkv ogg oga opus mp3 flac wav m4a aac pdf txt zip csv docx xlsx pptx tgs".split()
)


def attachment(content):
    typ = content["@type"]
    if typ == "messagePhoto":
        sizes = content["photo"]["sizes"]
        if not sizes:
            return None
        best = max(sizes, key=lambda x: x["width"] * x["height"])
        return best["photo"], "jpg"
    if typ not in FIELDS:
        return None
    field, sub, default = FIELDS[typ]
    item = content[field]
    ext = Path(item.get("file_name", "")).suffix[1:].lower()
    if typ == "messageSticker":
        ext = {
            "stickerFormatTgs": "tgs",
            "stickerFormatWebm": "webm",
            "stickerFormatWebp": "webp",
        }.get(item.get("format", {}).get("@type"), "bin")
        return item[sub], ext
    if not ext and item.get("mime_type") == "image/gif":
        ext = "gif"
    return item[sub], ext if ext in SAFE_SUFFIXES else default


async def resolve_link(client, cid, url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc.lower() != "t.me" or not parsed.path.strip("/"):
        raise ValueError("Нужна ссылка HTTPS на сообщение t.me")
    data = await client.call("getMessageLinkInfo", url=url)
    m = data.get("message")
    if not m or data.get("chat_id") != cid or m["chat_id"] != cid or not normalize(m, linked=True):
        raise PermissionError("Сообщение недоступно или относится к другому чату")
    return m["id"]


async def permitted(client, raw, *, linked=False):
    if not normalize(raw, linked=linked):
        return False
    props = await client.call("getMessageProperties", chat_id=raw["chat_id"], message_id=raw["id"])
    return (
        props.get("can_be_saved") is True
        and props.get("can_be_forwarded") is True
        and not props.get("has_protected_content_by_current_user")
        and not props.get("has_protected_content_by_other_user")
    )


def copy_original(source, target, size, store):
    if source.is_symlink() or not source.resolve().is_relative_to((store.root / "cache").resolve()):
        raise PermissionError("Файл вне локального кэша TDLib")
    if not source.is_file() or source.stat().st_size != size:
        raise ValueError("Размер вложения отличается от заявленного")
    remaining = size
    with source.open("rb") as inp, target.open("xb") as out:
        while remaining:
            block = inp.read(min(remaining, 256 * 1024))
            if not block:
                raise ValueError("Загрузка оборвалась")
            store.plan.space(target.parent, len(block))
            out.write(block)
            remaining -= len(block)
        if inp.read(1):
            raise ValueError("Вложение изменилось")


async def sticker_thumbnail(client, store, raw, folder):
    thumb = raw["content"].get("sticker", {}).get("thumbnail") or {}
    ext = {
        "thumbnailFormatJpeg": "jpg",
        "thumbnailFormatWebp": "webp",
        "thumbnailFormatPng": "png",
    }.get((thumb.get("format") or {}).get("@type"))
    file = thumb.get("file")
    if not ext or not file or not 0 < file.get("size", 0) <= 512000:
        return
    directory = folder / "thumbs"
    directory.mkdir(exist_ok=True)
    target, _ = await stage(client, store, raw, directory, override=(file, ext))
    return target


async def stage(client, store, raw, folder, *, live=False, override=None):
    content = raw["content"]
    info = override or (
        attachment({"@type": "messageVideo", "video": content["video"]})
        if live
        else attachment(content)
    )
    if not info:
        return None, "unavailable"
    file, ext = info
    local = file.get("local", {})
    size = file.get("size", 0)
    if size <= 0:
        return None, "size_unknown"
    fid = file["id"]
    suffix = "-live" if live else ""
    path = Path(folder) / f"{raw['id']}{suffix}.{ext}"
    owned = False
    try:
        if not local.get("is_downloading_completed"):
            if not local.get("can_be_downloaded") or local.get("is_downloading_active"):
                return None, "unavailable"
            store.plan.space(folder, 2 * size + 65536)
            owned = not local.get("downloaded_size")
            data = await client.call(
                "downloadFile", file_id=fid, priority=8, offset=0, limit=size, synchronous=True
            )
            local = data["local"]
            if data["id"] != fid or not local["is_downloading_completed"]:
                return None, "incomplete"
        store.plan.space(folder, size + 65536)
        copy = asyncio.create_task(
            asyncio.to_thread(copy_original, Path(local["path"]), path, size, store)
        )
        try:
            await asyncio.shield(copy)
        except asyncio.CancelledError:
            await copy
            raise
        return path, None
    except TelegramError as error:
        if error.code == 429 or error.delay:
            raise
        return None, "unavailable"
    except (FileNotFoundError, ValueError):
        return None, "incomplete"
    finally:
        if owned:
            if not local.get("is_downloading_completed"):
                await client.call("cancelDownloadFile", file_id=fid, only_if_pending=False)
            await client.call("deleteFile", file_id=fid)
