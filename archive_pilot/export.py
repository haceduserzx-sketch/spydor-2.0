"""Порционная запись с проверкой каждого файла и повторной сверкой перед очисткой."""

import asyncio
import json
import sqlite3
import time
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from .history import check_chat, disappearing, normalize, pages
from .legacy_html import build_html_export
from .local import scratch
from .media import permitted, stage, sticker_thumbnail
from .storage import Destination, Vault, fingerprint
from .store import encode


def event_line(row):
    item = dict(row)
    if item["body"]:
        item["body"] = json.loads(item["body"])
    return encode(item) + b"\n"


def timeline(db):
    return db.execute("SELECT * FROM events ORDER BY seq")


def view(row):
    m = json.loads(row[0])
    extra = m.get("details") or {}
    return SimpleNamespace(
        msg_id=m["mid"],
        sender_id=m["sender"],
        sender_info=str(m["sender"]),
        content=m["text"],
        entities_json=json.dumps(extra.get("entities", [])),
        edit_history=json.dumps(m.get("versions", [])),
        reactions_json=json.dumps(extra.get("reactions", {})),
        reply_to_msg_id=extra.get("reply"),
        sticker_emoji=extra.get("sticker_emoji"),
        forward_json=json.dumps(extra.get("forward")) if extra.get("forward") else None,
        created_at=datetime.fromtimestamp(m["sent"], timezone.utc),
        outgoing=m["outgoing"],
        local_path=m.get("asset"),
        preview=m.get("preview"),
        thumb=m.get("thumb"),
        avatar=m.get("avatar"),
        live_path=m.get("live_asset"),
        live_failure=m.get("live_failure"),
        attachment_status="файл недоступен" if m.get("failure") else "вложение не выбрано",
        media_type="text"
        if m["kind"] == "messageText"
        else {"messageVoiceNote": "voice", "messageVideoNote": "video_note"}.get(
            m["kind"], m["kind"].removeprefix("message").lower()
        ),
        is_deleted=m.get("retained", False),
    )


def pack(
    destination: Destination, store, rows, meta, estimate, events=None, staged=None, originals=None
):
    name = meta["type"] + "-" + uuid4().hex + ".zip"
    files = {}
    total = 0
    links = []
    mode = meta.get("format", "html")
    with destination.writing(name, estimate) as stream:
        with ZipFile(stream, "w", compression=ZIP_DEFLATED, compresslevel=2) as archive:

            def put(path, data):
                archive.writestr(path, data)
                files[path] = sha256(data).hexdigest()

            if events is not None:
                digest = sha256()
                count = 0
                with archive.open("events.jsonl", "w", force_zip64=True) as out:
                    for event in events:
                        line = event_line(event)
                        out.write(line)
                        digest.update(line)
                        count += 1
                meta["events"] = count
                files["events.jsonl"] = digest.hexdigest()
            batch = []
            current = None

            def flush():
                if not batch:
                    return
                path = f"part-{len(links) + 1:05d}.html"
                title = f"Чат {current} · UTC · часть {len(links) + 1}"
                if mode == "txt":
                    path = path.replace(".html", ".txt")
                    text = "".join(
                        f"[{m.created_at:%Y-%m-%d %H:%M:%S} UTC] {m.sender_info} "
                        f"<{m.media_type}> {m.content}\n"
                        for m in batch
                    )
                    put(path, text.encode())
                else:
                    embed = {p: p for m in batch for p in (m.local_path, m.live_path) if p}
                    for m in batch:
                        if m.preview:
                            embed[m.local_path] = m.preview
                            embed["__converted__" + m.local_path] = m.preview
                        if m.avatar:
                            embed["__avatar__" + str(m.sender_id)] = m.avatar
                        if m.thumb:
                            embed["__sticker_thumb__" + str(m.msg_id)] = m.thumb
                    name = meta.get("chat_title") or f"Чат {current}"
                    html = build_html_export(
                        name,
                        batch,
                        store.owner,
                        embed_map=embed,
                        part=len(links) + 1,
                        group=current < 0,
                    )
                    put(path, html.encode())
                links.append(
                    f'<li><a href="{path}">{escape(title)} <span>{len(batch)}</span></a></li>'
                )
                batch.clear()

            starts = iter(meta.get("page_starts", []))
            next_part = next(starts, None)
            for body, chat in rows:
                entry = view((body,))
                boundary = next_part is not None and entry.msg_id >= next_part
                while next_part is not None and entry.msg_id >= next_part:
                    next_part = next(starts, None)
                if (
                    boundary
                    or current != chat
                    or len(batch) >= meta.get("page_size", store.plan.part)
                ):
                    flush()
                current = chat
                for asset in (
                    entry.local_path,
                    entry.live_path,
                    entry.preview,
                    entry.avatar,
                    entry.thumb,
                ):
                    if not asset or asset in files:
                        continue
                    source = (
                        store.asset_path(asset.removeprefix("media/"))
                        if events is not None
                        else staged / asset
                    )
                    digest = sha256()
                    info = ZipInfo(asset)
                    info.compress_type = ZIP_STORED
                    with source.open("rb") as inp, archive.open(info, "w", force_zip64=True) as out:
                        while block := inp.read(256 * 1024):
                            digest.update(block)
                            out.write(block)
                    files[asset] = digest.hexdigest()
                if mode != "media":
                    batch.append(entry)
                total += 1
            flush()
            if originals and any(files.get(k) != v for k, v in originals.items()):
                raise ValueError("Повреждено сохранённое вложение")
            put(
                "index.html",
                (
                    '<!doctype html><html lang="ru"><meta charset="utf-8"><title>Архив · Spydor</title>'
                    '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
                    "<style>html{color-scheme:dark;background:#060608;color:white;font:16px/1.45 -apple-system,Arial,sans-serif}"
                    "body{margin:0 auto;max-width:680px;padding:max(32px,env(safe-area-inset-top)) 18px;background:radial-gradient(ellipse at 40% 0%,#8d47e738,transparent 70%)}"
                    "h1{font-size:30px;letter-spacing:-.7px}b,span{color:#aab9ff}p{color:#b0adbc}ol{list-style:none;padding:0}"
                    "a{color:inherit;text-decoration:none;background:#ffffff0d;display:flex;justify-content:space-between;align-items:center;gap:12px;padding:14px 18px;border:1px solid #fff1;margin:7px 0;border-radius:20px}"
                    "a:hover{background:#ffffff18}</style><b>Spydor · Офлайн-архив</b>"
                    f"<h1>Сообщения · {total}</h1><p>Вложения находятся в папке media, если они были выбраны и доступны. "
                    f"Недоступных файлов — {len(meta.get('missing', {}))}.</p><ol>"
                    + "".join(links)
                    + "</ol></html>"
                ).encode(),
            )
            meta.update(owner=store.owner, messages=total, files=files)
            put_manifest = encode(meta)
            archive.writestr("manifest.json", put_manifest)
        stream.flush()
        expected = fingerprint(stream)
    verify(destination, name, expected, meta)
    return name, expected


def verify(destination, name, expected, meta=None, db=None):
    with destination.reading(name) as stream:
        if fingerprint(stream) != expected:
            raise ValueError("Копия повреждена или заменена")
        with ZipFile(stream) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            if meta is not None and meta != manifest:
                raise ValueError("Изменён манифест")
            files = manifest["files"]
            if sorted(archive.namelist()) != sorted([*files, "manifest.json"]):
                raise ValueError("Состав ZIP отличается от плана")
            for path, digest in files.items():
                with archive.open(path) as part:
                    if fingerprint(part)[0] != digest:
                        raise ValueError("Не совпала контрольная сумма части")
            if db is not None:
                if manifest["type"] != "snapshot":
                    raise ValueError("Разовый экспорт не подтверждает очистку")
                for name_, size, digest in db.execute("SELECT name,size,digest FROM assets"):
                    member = "media/" + name_
                    if files.get(member) != digest or archive.getinfo(member).file_size != size:
                        raise ValueError("Вложение отсутствует или повреждено")
                with archive.open("events.jsonl") as part:
                    for row in timeline(db):
                        if part.readline() != event_line(row):
                            raise ValueError("Состав архива изменился")
                    if part.read(1):
                        raise ValueError("Лишние строки в выгрузке")
            return manifest


def snapshot_rows(db):
    rows = db.execute("""SELECT e.body,h.chat,h.mid,h.status FROM heads h JOIN events e ON h.seq=e.seq
            WHERE h.status IN ('visible','retained') ORDER BY h.chat,h.mid""")
    for body, chat, mid, status in rows:
        versions = [
            json.loads(r[0])["text"]
            for r in db.execute(
                """SELECT body FROM events WHERE chat=? AND mid=? AND body IS NOT NULL
               ORDER BY seq DESC LIMIT 16""",
                (chat, mid),
            )
        ]
        data = json.loads(body)
        data["retained"] = status == "retained"
        if len(set(versions)) > 1:
            data["versions"] = versions[::-1]
        for key, name in db.execute(
            "SELECT part,name FROM assets WHERE chat=? AND mid=?", (chat, mid)
        ):
            data[key] = "media/" + name
        if data["kind"] != "messageText" and "asset" not in data:
            data["failure"] = "unavailable"
        yield encode(data), chat


def snapshot(store, destination, automatic=False):
    with store.tx() as db:
        q = store.quota(db)
        n = db.execute("SELECT count(*) FROM events").fetchone()[0]
        if not n:
            raise ValueError("Нет записей для выгрузки")
        meta = dict(type="snapshot", generation=q["generation"], automatic=automatic)
        rows = snapshot_rows(db)
        expected = {"media/" + r[0]: r[1] for r in db.execute("SELECT name,digest FROM assets")}
        meta["missing"] = {
            f"{cid}/{mid}": "pending"
            for cid, mid in db.execute("SELECT chat,mid FROM pending_media")
        }
        estimate = (
            q["message_bytes"] * 5 + q["media_bytes"] + (n // store.plan.part + 6) * 1_500_000
        )
        name, (digest, size) = pack(
            destination, store, rows, meta, estimate, timeline(db), originals=expected
        )
        if meta["events"] != n:
            raise ValueError("Число записей не совпало")
        db.execute(
            "INSERT INTO receipts VALUES(?,?,?,?,?)",
            (name, q["generation"], digest, size, int(automatic)),
        )
        if isinstance(destination, Vault):
            scope = [r[0] for r in db.execute("SELECT DISTINCT chat FROM heads")]
            destination.register(db, name, digest, size, scope)
        if automatic:
            db.execute("INSERT OR IGNORE INTO alert_cycle VALUES(1)")
        return name


def check_snapshot(store, destination, name, *, confirm=None):
    with store.tx() as db:
        receipt = db.execute("SELECT * FROM receipts WHERE name=?", (name,)).fetchone()
        if not receipt:
            raise ValueError("Нет квитанции этого владельца")
        q = store.quota(db)
        if receipt["generation"] != q["generation"]:
            raise ValueError("Архив изменился. Нужна свежая копия")
        manifest = verify(destination, name, (receipt["digest"], receipt["size"]), db=db)
        if manifest["owner"] != store.owner or manifest["generation"] != q["generation"]:
            raise PermissionError("Неверный владелец или поколение")
        if confirm is not None:
            if confirm != receipt["digest"]:
                raise ValueError("Подтвердите точный SHA-256 выбранной копии")
            if isinstance(destination, Vault):
                destination.confirm(db, name, confirm)
            before = store.disk()
            store.plan.space(store.root, before["db_bytes"] + 65536)
            db.execute(
                """INSERT INTO issued(name,chat,day,amount)
                SELECT ?,h.chat,CAST(json_extract(CAST(e.body AS TEXT),'$.sent') AS INTEGER)/86400,count(*)
                FROM heads h JOIN events e ON e.seq=h.seq
                WHERE h.status IN ('visible','retained') GROUP BY h.chat,3""",
                (name,),
            )
            db.execute("""INSERT INTO exported_through SELECT chat,max(mid) FROM heads
                WHERE status IN ('visible','retained') GROUP BY chat
                ON CONFLICT(chat) DO UPDATE SET mid=max(mid,excluded.mid)""")
            db.execute("DELETE FROM heads")
            db.execute("DELETE FROM events")
            db.execute("DELETE FROM alert_cycle")
            db.execute("UPDATE profile SET generation=generation+1, used=0, blocked=0, warned=0")
        result = {
            "sha256": receipt["digest"],
            "events": manifest["events"],
            "messages": manifest["messages"],
            "missing": len(manifest.get("missing", {})),
            "cleaned": confirm is not None,
        }
    if confirm is not None:
        try:
            store.compact()
        except (OSError, sqlite3.Error) as exc:
            result["compaction_error"] = str(exc)
        after = store.disk()
        result.update(
            before=before,
            after=after,
            db_reclaimed=before["db_bytes"] - after["db_bytes"],
            media_reclaimed=before["media_bytes"] - after["media_bytes"],
            free_delta=after["free_bytes"] - before["free_bytes"],
        )
        result["space_released"] = (
            result["db_reclaimed"] + result["media_reclaimed"] > 0 and result["free_delta"] > 0
        )
    return result


async def one_off(
    client,
    store,
    destination,
    cid,
    start=0,
    end=None,
    *,
    ids=None,
    mode="html",
    linked=False,
    retryable=True,
    options=None,
):
    if mode not in ("html", "media", "both", "txt"):
        raise ValueError("Выберите html, media, both или txt")
    if ids is not None:
        if (
            not ids
            or len(ids) > (5000 if options else 100)
            or any(type(x) is not int or not 0 < x < 2**53 for x in ids)
        ):
            raise ValueError("Выберите от 1 до 100 ID сообщений")
        ids = sorted(set(ids))
    if linked and (not ids or len(ids) != 1):
        raise ValueError("Ссылка разрешает одно сообщение")
    previous = client.handler

    async def guard(update):
        if previous:
            await previous(update)
        if update.get("chat_id") != cid:
            return
        kind = update["@type"]
        if (
            (kind == "updateChatHasProtectedContent" and update["has_protected_content"])
            or (kind == "updateChatMessageAutoDeleteTime" and update["message_auto_delete_time"])
            or (kind == "updateDeleteMessages" and not update["from_cache"])
            or kind == "updateMessageEphemeralContent"
            or (kind == "updateMessageContent" and disappearing({"content": update["new_content"]}))
        ):
            raise PermissionError("Условия выдачи изменились. Повторите выгрузку")

    client.handler = guard
    try:
        return await _stage_history(
            client, store, destination, cid, start, end, ids, mode, linked, retryable, options
        )
    finally:
        client.handler = previous


async def selected(client, store, cid, start, end, ids):
    if ids is None:
        async for part in pages(client, cid, start, end, store.plan.max_pages):
            yield part
    else:
        for mid in ids:
            raw = await client.call("getMessage", chat_id=cid, message_id=mid)
            if raw["id"] != mid or raw["chat_id"] != cid:
                raise PermissionError("Получено другое сообщение")
            if start <= raw["date"] < end:
                yield [raw], "page"


async def _stage_history(
    client, store, destination, cid, start, end, ids, mode, linked, retryable, options
):
    created = int(time.time())
    if end is None:
        end = created + 1
    await check_chat(client, cid, linked=linked)
    if retryable:
        await asyncio.to_thread(
            store.history_job,
            dict(
                chat=cid,
                start=start,
                upper=end,
                state="pending",
                created=created,
                ids=ids,
                mode=mode,
                linked=linked,
            ),
        )
    store.plan.space(store.root, 131072)
    with scratch(store.root, "stage") as tmp:
        from pathlib import Path

        base = Path(tmp)
        folder = base / "media"
        folder.mkdir()
        missing = {}
        avatars = {}
        media_size = 0
        db = sqlite3.connect(tmp + "/staging.sqlite", check_same_thread=False)
        try:
            db.execute("CREATE TABLE rows(mid INTEGER PRIMARY KEY,body BLOB)")
            skipped = size = count = 0
            boundary = False
            async for pack_rows, note in selected(client, store, cid, start, end, ids):
                boundary |= note == "boundary"
                items = []
                for raw in pack_rows:
                    if options:
                        options.progress(count + skipped, "Проверка и получение файлов")
                    message = normalize(raw, linked=linked)
                    if not message or not await permitted(client, raw, linked=linked):
                        skipped += 1
                        continue
                    data = asdict(message)
                    if options and mode in ("html", "both") and message.sender > 0:
                        if message.sender not in avatars:
                            avatar = await options.avatar(client, store, message.sender, base)
                            if avatar:
                                media_size += avatar.stat().st_size
                            avatars[message.sender] = (
                                avatar.relative_to(base).as_posix() if avatar else None
                            )
                        data["avatar"] = avatars[message.sender]
                    if mode in ("both", "media") and message.kind != "messageText":
                        file, failure = await stage(client, store, raw, folder)
                        if file:
                            if not await permitted(client, raw, linked=linked):
                                raise PermissionError("Доступ к вложению отозван")
                            media_size += file.stat().st_size
                            data["asset"] = "media/" + file.name
                            if (
                                options
                                and options.convert
                                and mode == "both"
                                and message.kind in ("messageSticker", "messageVoiceNote")
                            ):
                                from .convert import convert

                                preview = await asyncio.to_thread(convert, file, store.plan)
                                if preview != file:
                                    data["preview"] = "media/" + preview.name
                                    media_size += preview.stat().st_size
                            if (
                                mode == "both"
                                and file.suffix == ".tgs"
                                and message.kind == "messageSticker"
                                and not data.get("preview")
                            ):
                                thumb = await sticker_thumbnail(client, store, raw, base)
                                if thumb:
                                    data["thumb"] = thumb.relative_to(base).as_posix()
                                    media_size += thumb.stat().st_size
                        else:
                            missing[str(message.mid)] = failure
                            data["failure"] = failure
                        if message.kind == "messagePhoto" and raw["content"].get("video"):
                            if not await permitted(client, raw, linked=linked):
                                raise PermissionError("Доступ к Live Photo отозван")
                            video, failure = await stage(client, store, raw, folder, live=True)
                            if not await permitted(client, raw, linked=linked):
                                raise PermissionError("Доступ к Live Photo отозван")
                            if video:
                                data["live_asset"] = "media/" + video.name
                                media_size += video.stat().st_size
                            else:
                                missing[f"{message.mid}-live"] = failure
                                data["live_failure"] = failure
                    body = encode(data)
                    size += len(body)
                    count += 1
                    items.append((message.mid, body))
                store.plan.space(store.root, size + 65536)
                await asyncio.to_thread(db.executemany, "INSERT INTO rows VALUES(?,?)", items)
            chat_info = await check_chat(client, cid, linked=linked)
            if ids and not count:
                raise PermissionError("Нет доступных сообщений из выбранных")
            if isinstance(destination, Vault) and mode == "media" and not media_size:
                raise ValueError("Нет доступных файлов")
            meta = dict(
                type="history",
                chat=cid,
                chat_title=chat_info.get("title", ""),
                start=start,
                end=end,
                skipped=skipped,
                format=mode,
                missing=missing,
                unconfirmed_boundary=boundary,
            )

            def render():
                if options:
                    meta["unconfirmed_boundary"] = options.boundary
                    meta["page_size"] = options.page_size
                    meta["page_starts"] = getattr(options, "page_starts", [])
                    options.progress(count + skipped, "Упаковка и проверка SHA-256")
                rows = db.execute("SELECT body,? FROM rows ORDER BY mid", (cid,))
                estimate = (
                    size * 4
                    + (
                        max(
                            count // meta.get("page_size", store.plan.part),
                            len(meta.get("page_starts", [])),
                        )
                        + 1
                    )
                    * 1_500_000
                )
                name, (digest, length) = pack(
                    destination, store, rows, meta, estimate + media_size, staged=base
                )
                if isinstance(destination, Vault):
                    with store.tx() as ledger:
                        destination.register(ledger, name, digest, length, [cid])
                return name

            worker = asyncio.create_task(asyncio.to_thread(render))
            try:
                name = await asyncio.shield(worker)
            except asyncio.CancelledError:
                # Дождаться освобождения staging.sqlite перед закрытием и очисткой.
                await worker
                raise
            if retryable:
                await asyncio.to_thread(store.history_job, False)
            return {
                "name": name,
                "count": count,
                "skipped": skipped,
                "boundary": boundary,
                "missing": missing,
                "media_bytes": media_size,
            }
        finally:
            db.close()
