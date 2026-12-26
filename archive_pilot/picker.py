"""Однопользовательская выдача. Клиент браузера не задаёт владельца, чат или путь."""

import asyncio
from contextlib import contextmanager
from pathlib import Path
from zipfile import ZipFile

from .download import Delivery, serve
from .export import one_off
from .issued import reissue
from .local import scratch
from .storage import Directory


def original(path, plan):
    """Извлечь единственный оригинал потоком в закрытый каталог выдачи."""
    with ZipFile(path) as archive:
        names = [n for n in archive.namelist() if n.startswith("media/")]
        if len(names) > 1:
            return path
        if len(names) != 1:
            raise ValueError("Вложение недоступно")
        info = archive.getinfo(names[0])
        target = path.with_name("original-" + path.stem + Path(info.filename).suffix)
        plan.space(path.parent, info.file_size + 65536)
        try:
            with archive.open(info) as inp, target.open("xb") as out:
                while block := inp.read(256 * 1024):
                    plan.space(path.parent, len(block))
                    out.write(block)
        except BaseException:
            if target != path:
                target.unlink(missing_ok=True)
            raise
    path.unlink()
    return target


@contextmanager
def picker(client, store, cid, ids, cert, key):
    if not ids or len(ids) > 100 or any(type(i) is not int or not 0 < i < 2**53 for i in ids):
        raise ValueError("Укажите от 1 до 100 разрешённых ID")
    allowed = sorted(set(ids))
    with scratch(store.root, "delivery") as tmp:
        dest = Directory(tmp, store.plan)
        delivery = Delivery(store.owner, tmp)

        def select(payload):
            if payload == {"action": "list"}:
                return {"ids": allowed}
            selection = payload["ids"]
            if (
                not isinstance(selection, list)
                or not 1 <= len(selection) <= 100
                or any(type(mid) is not int or mid not in allowed for mid in selection)
            ):
                raise PermissionError("Вне разрешённого набора")
            mode = payload["format"]
            # HTTPServer обслуживает одну операцию за раз. Основная задача не опрашивает TDLib.
            result = asyncio.run(
                one_off(client, store, dest, cid, ids=selection, mode=mode, retryable=False)
            )
            path = dest.path(result["name"])
            try:
                if mode == "media":
                    if not result["media_bytes"]:
                        raise ValueError("Нет доступных файлов")
                    if len(selection) == 1:
                        path = original(path, store.plan)
                return {
                    "file": delivery.issue(store.owner, path),
                    "skipped": result["skipped"],
                    "missing": len(result["missing"]),
                }
            except BaseException:
                path.unlink(missing_ok=True)
                raise

        with serve(delivery, cert, key, select):
            yield delivery


async def launch(args, store, dest, client=None):
    if not 1 <= args.seconds <= 1800:
        raise ValueError("Продолжительность от 1 до 1800 секунд")
    if args.action == "reissue":
        path = await asyncio.to_thread(reissue, store, dest, args.name)
        with serve(Delivery(store.owner, dest.root), args.cert, args.key) as delivery:
            print(delivery.issue(store.owner, path, args.seconds)["url"], flush=True)
            await asyncio.sleep(args.seconds)
    else:
        with picker(client, store, args.chat, args.ids, args.cert, args.key) as delivery:
            print(delivery.origin + "/#" + delivery.access, flush=True)
            await asyncio.sleep(args.seconds)
