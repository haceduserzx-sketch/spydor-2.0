"""Задания выгрузки. В плане повтора нет текстов или ключей Telegram."""

import asyncio
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .accounts import integer
from .errors import ApiError
from .export import one_off
from .history import check_chat, normalize, pages
from .media import attachment, permitted, stage
from .td import TelegramError


async def avatar(client, store, sender, base):
    if sender <= 0:
        return
    try:
        user = await client.call("getUser", user_id=sender)
        photo = (user.get("profile_photo") or {}).get("small")
        if user["id"] != sender or not photo or not 0 < photo.get("size", 0) <= 512000:
            return
        folder = base / "avatars"
        folder.mkdir(exist_ok=True)
        path = folder / f"{sender}.jpg"
        if path.is_file():
            return path
        path, reason = await stage(
            client, store, dict(id=sender, content={}), folder, override=(photo, "jpg")
        )
        return path
    except TelegramError as err:
        if err.code not in (400, 404):
            raise


def day(value):
    return int(datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())


def part_range(text, total):
    if not isinstance(text, str) or len(text) > 80:
        raise ApiError("part_range", "Проверьте диапазон частей.")
    value = text.strip().lower().replace("–", "-").replace("—", "-").replace("..", "-")
    if value in ("все", "всё", "all", "*"):
        return 1, total
    value = re.sub(r"^(с|от|части?|№)\s*", "", value)
    value = re.sub(r"\s*(по|до)\s*", "-", value)
    if value.isdecimal():
        a = b = int(value)
    else:
        match = re.fullmatch(r"(\d*)\s*(?:-|\s+)\s*(\d*)", value)
        if not match or not any(match.groups()):
            raise ApiError("part_range", "Укажите часть или диапазон, например 2–5.")
        a, b = int(match[1] or 1), int(match[2] or total)
    if not 1 <= min(a, b) <= max(a, b) <= total:
        raise ApiError("part_range", f"Доступны части с 1 по {total}.")
    return min(a, b), max(a, b)


def boundaries(weights, limit, target=45_000_000):
    # Индексы начала частей, а не копии сообщений. Оригинал целиком входит в одну часть.
    starts = []
    weight = 0
    for i, size in enumerate(weights):
        if not starts or i - starts[-1] >= limit or weight + size > target:
            starts.append(i)
            weight = 0
        weight += size
    return starts


async def make_plan(app, cid, p):
    await check_chat(app.api, cid)
    limit = integer(p["page"], 1, 150)
    mode = p["format"]
    if mode not in ("both", "media", "txt", "html"):
        raise ValueError
    chosen = {}
    boundary = False
    filter_type = p.get("filter", "all")
    if filter_type not in (
        "all",
        "text",
        "photo",
        "video",
        "audio",
        "file",
        "sticker",
        "animation",
    ):
        raise ValueError

    async def add(raw):
        if raw["chat_id"] != cid:
            raise PermissionError
        m = normalize(raw)
        if not m or not await permitted(app.api, raw):
            return
        category = {
            "messageText": "text",
            "messagePhoto": "photo",
            "messageVideo": "video",
            "messageVideoNote": "video",
            "messageAudio": "audio",
            "messageVoiceNote": "audio",
            "messageDocument": "file",
            "messageSticker": "sticker",
            "messageAnimation": "animation",
        }[m.kind]
        if filter_type not in ("all", category) or (mode == "media" and category == "text"):
            return
        details = attachment(raw["content"]) if mode in ("media", "both") else None
        size = details[0].get("size", 0) if details else 0
        if details and m.kind == "messagePhoto" and raw["content"].get("video"):
            size += raw["content"]["video"]["video"].get("size", 0)
        chosen[m.mid] = size + len(m.text.encode()) + 1024
        if len(chosen) > 5000:
            raise ValueError("Сузьте интервал до 5000 сообщений")

    if p.get("start") or p.get("end"):
        start, end = day(p["start"]), day(p["end"]) + 86400
        if start >= end:
            raise ValueError
        async for group, note in pages(app.api, cid, start, end, app.store.plan.max_pages):
            if note == "boundary":
                boundary = True
            for raw in group:
                await add(raw)
    else:
        ids = p["ids"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 100:
            raise ValueError
        for mid in ids:
            if type(mid) is not int or mid not in app.visible:
                raise PermissionError
            item = await app.api.call("getMessage", chat_id=cid, message_id=mid)
            if item["id"] != mid:
                raise PermissionError
            await add(item)
    if not chosen:
        raise ValueError("Нет доступных сообщений")
    ids = sorted(chosen)
    target = 45_000_000
    starts = boundaries([chosen[mid] for mid in ids], limit, target)
    parts = len(starts)
    estimate = sum(chosen.values()) + (1_500_000 * parts if mode in ("both", "html") else 0)
    return dict(
        chat=cid,
        ids=ids,
        parts=parts,
        starts=starts,
        oversized=sum(weight > target for weight in chosen.values()),
        estimate=estimate,
        boundary=boundary,
        page=limit,
        format=mode,
        convert=p.get("convert") is True,
        created=int(time.time()),
    )


class Jobs:
    def __init__(self, heavy):
        self.heavy = heavy
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="spydor-zip")
        self.current = {}
        self.lock = threading.Lock()

    @staticmethod
    def path(app):
        return app.store.root / "beta-retry.json"

    def load(self, app):
        path = self.path(app)
        if path.is_file():
            plan = json.loads(path.read_bytes())
            if plan["created"] + 86400 <= time.time():
                path.unlink(missing_ok=True)
            elif plan["owner"] == app.store.owner and plan["chat"] in app.dialogs:
                return plan

    def status(self, app):
        state = self.current.get(app)
        if state:
            return {k: v for k, v in state.items() if k != "stop"}
        plan = self.load(app)
        return (
            {"phase": "Прервано", "retry": True, "total": len(plan["ids"])}
            if plan
            else {"phase": "Нет задания"}
        )

    def start(self, app, plan, guard, auth):
        with self.lock:
            if any(s.get("running") for s in self.current.values()):
                raise ValueError("Уже идёт выгрузка")
            app.store.plan.space(app.store.root, 150000)
            path = self.path(app)
            temp = path.with_suffix(".pending")
            with temp.open("w", encoding="utf8") as out:
                json.dump(dict(plan, owner=app.store.owner), out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp, path)
            status = dict(
                running=True,
                total=len(plan["ids"]),
                done=0,
                phase="Подготовка",
                stop=threading.Event(),
            )
            self.current[app] = status
            self.pool.submit(self.work, app, plan, guard, auth, status)
        return self.status(app)

    def work(self, app, plan, guard, auth, status):
        def progress(done, phase):
            if status["stop"].is_set():
                raise InterruptedError
            auth()
            status.update(done=done, phase=phase)

        class Options:
            page_size = plan["page"]
            page_starts = plan.get("page_starts", [])
            convert = plan["convert"]
            boundary = plan.get("boundary", False)

        options = Options()
        options.avatar = avatar
        options.progress = progress
        try:
            with guard, self.heavy:
                auth()
                result = asyncio.run(
                    one_off(
                        app.api,
                        app.store,
                        app.vault,
                        plan["chat"],
                        ids=plan["ids"],
                        mode=plan["format"],
                        retryable=False,
                        options=options,
                    )
                )
                auth()
                target = app.vault.path(result["name"])
                if status["stop"].is_set():
                    raise InterruptedError
                file = app.delivery.issue(app.store.owner, target)
                app.trusted_download[file["url"].removeprefix(app.delivery.origin)] = plan["chat"]
                self.path(app).unlink(missing_ok=True)
                status.update(
                    phase="Готово",
                    file=file,
                    missing=len(result["missing"]),
                    skipped=result["skipped"],
                )
        except Exception as error:
            status.update(
                phase="Прервано"
                if isinstance(error, InterruptedError)
                else "Ошибка · " + type(error).__name__,
                retry=True,
            )
        finally:
            status["running"] = False

    def close(self):
        for item in self.current.values():
            item["stop"].set()
        self.pool.shutdown(wait=True)
