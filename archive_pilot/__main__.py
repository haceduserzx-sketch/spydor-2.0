"""Команды личного локального пилота."""

import argparse
import asyncio
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import BadZipFile

from .config import Plan
from .demo import Fixture, demo
from .demo_chat import DemoChat
from .diagnostics import diagnose
from .export import check_snapshot, one_off, snapshot
from .history import check_chat, normalize, pages
from .issued import periods
from .local import profile, recover_scratch, scratch, single_instance
from .media import resolve_link
from .messenger import launch_messenger
from .monitor import watch
from .picker import launch
from .storage import Directory
from .store import Store
from .td import Client, Native, parameters


def cli():
    parser = argparse.ArgumentParser(
        description="Личный архив. Только собственный тестовый аккаунт."
    )
    parser.add_argument("--config", default=Path(__file__).resolve().parent.parent / "pilot.toml")
    parser.add_argument("--owner", type=int, default=0, help="Ваш числовой Telegram ID. 0 — демо")
    parser.add_argument("--out", type=Path, help="Приватная папка готовых выгрузок")
    sub = parser.add_subparsers(dest="action", required=True)
    for action, help_text in {
        "probe": "Проверить библиотеку без входа",
        "demo": "Создать два тестовых архива",
        "login": "Подключить свой тестовый аккаунт",
        "logout": "Завершить сессию Telegram",
        "dialogs": "Список диалогов",
        "status": "Состояние локального архива",
        "snapshot": "Проверенная выгрузка всех версий архива",
        "retry": "Повторить последнюю незавершённую выгрузку по сохранённому плану",
    }.items():
        sub.add_parser(action, help=help_text)
    sub.add_parser("grant-demo", help="Добавить тестовый пакет").add_argument("receipt")
    diag = sub.add_parser("diagnose", help="Сравнить источник, обработку и HTML без вывода текста")
    diag.add_argument("--id", type=int)
    diag.add_argument("--consent", action="store_true")
    for action in ("picker", "reissue", "messenger"):
        cmd = sub.add_parser(action, help="Локальная временная HTTPS-выдача")
        cmd.add_argument("--cert", type=Path, required=True)
        cmd.add_argument("--key", type=Path, required=True)
        cmd.add_argument("--seconds", type=int, default=600)
        if action == "messenger":
            cmd.add_argument(
                "--chats",
                type=int,
                nargs="+",
                required=True,
                help="Разрешённые личные тестовые чаты",
            )
            cmd.add_argument(
                "--allow-send", action="store_true", help="Разрешить отправку после подтверждения"
            )
        elif action == "picker":
            cmd.add_argument("chat", type=int)
            cmd.add_argument("--ids", type=int, nargs="+", required=True)
        else:
            cmd.add_argument("name")
    lookup = sub.add_parser("archives", help="Найти выданные ранее снимки по дням UTC")
    lookup.add_argument("chat", type=int)
    lookup.add_argument("--start", required=True)
    lookup.add_argument("--end", required=True)
    for action in ("add", "remove", "history", "export"):
        cmd = sub.add_parser(action)
        cmd.add_argument("chat", type=int)
        if action in ("history", "export"):
            cmd.add_argument("--start", help="Первая дата YYYY-MM-DD UTC")
            cmd.add_argument("--end", help="Последняя дата YYYY-MM-DD UTC")
        if action == "export":
            source = cmd.add_mutually_exclusive_group()
            source.add_argument("--ids", type=int, nargs="+", help="ID сообщений TDLib")
            source.add_argument("--link", help="Ссылка https://t.me/ на одно сообщение")
            cmd.add_argument("--format", choices=("html", "both", "media", "txt"), default="html")
            cmd.add_argument(
                "--fresh",
                action="store_true",
                help="Повторно запросить период в Telegram при наличии квитанций",
            )
    for action in ("verify", "clean"):
        cmd = sub.add_parser(action)
        cmd.add_argument("name")
        if action == "clean":
            cmd.add_argument("--confirm-sha256", required=True)
    sub.add_parser("monitor").add_argument("--seconds", type=int, default=0)
    return parser.parse_args()


def dates(args):
    def midnight(value):
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)

    lower = int(midnight(args.start).timestamp()) if args.start else 0
    upper = int((midnight(args.end) + timedelta(days=1)).timestamp()) if args.end else None
    if upper is not None and lower >= upper:
        raise ValueError("Конечная дата раньше начальной")
    return lower, upper


def output(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2), flush=True)


async def telegram(args, store, dest):
    settings = parameters(store.root)
    api = Client(Native())
    try:
        await api.login(settings, store.owner)
        a = args.action
        if a == "login":
            return {"connected": store.owner}
        if a == "messenger":
            return await launch_messenger(args, store, api)
        if a == "diagnose":
            return await diagnose(store, api, args.id, args.consent)
        if a == "reissue":
            return await launch(args, store, dest)
        if a == "picker":
            await check_chat(api, args.chat)
            return await launch(args, store, dest, api)
        if a == "logout":
            await api.close(logout=True)
            return {"logged_out": True}
        if a == "dialogs":
            async for chat in api.dialogs():
                output({k: chat[k] for k in ("id", "title", "type")})
            return
        if a == "add":
            await check_chat(api, args.chat)
            await asyncio.to_thread(store.choose, args.chat)
            return store.status()
        if a == "monitor":
            if args.seconds < 0:
                raise ValueError("Укажите неотрицательное время")
            print("Мониторинг запущен. Для остановки нажмите Ctrl+C", flush=True)
            await watch(api, store, lambda s, auto: snapshot(s, dest, auto), args.seconds)
            return store.status()
        if a == "snapshot":
            with store.tx() as db:
                chats = [r[0] for r in db.execute("SELECT DISTINCT chat FROM heads")]
            for chat in chats:
                await check_chat(api, chat)
            return await asyncio.to_thread(snapshot, store, dest)
        if a == "retry":
            job = store.history_job()
            if not job or job["state"] != "pending":
                raise ValueError("Нет незавершённой выгрузки")
            return await one_off(
                api,
                store,
                dest,
                job["chat"],
                job["start"],
                job["upper"],
                ids=job.get("ids"),
                mode=job.get("mode", "html"),
                linked=job.get("linked", False),
            )
        start, end = dates(args)
        if a == "export":
            ids = [await resolve_link(api, args.chat, args.link)] if args.link else args.ids
            return await one_off(
                api,
                store,
                dest,
                args.chat,
                start,
                end,
                ids=ids,
                mode=args.format,
                linked=bool(args.link),
            )
        async for group, note in pages(api, args.chat, start, end, store.plan.max_pages):
            for raw in group:
                m = normalize(raw)
                if m:
                    output({"id": m.mid, "utc": m.sent, "text": m.text, "type": m.kind})
            if note != "page":
                print("Граница истории не подтверждена")
    finally:
        await api.close()


async def run(args):
    if args.action == "probe":
        client = Client(Native())
        try:
            return await client.call("getOption", name="version")
        finally:
            await client.close()
    if args.owner < 0:
        raise ValueError("Неверный ID владельца")
    plan = Plan.load(args.config)
    root = profile(args.owner)
    folder = (args.out or root.parent / "exports" / root.name).resolve()
    if folder == root or root in folder.parents:
        raise ValueError("Каталог выдачи должен быть вне рабочей базы")
    with single_instance(root):
        recover_scratch(root)
        if args.action == "messenger" and not args.owner:
            with scratch(root, "messenger") as folder:
                demo_root = Path(folder)
                return await launch_messenger(args, Store(demo_root, 0, plan), DemoChat(demo_root))
        db = Store(root, args.owner, plan)
        dest = Directory(folder, plan)
        print("Каталог выдачи:", dest.root)
        action = args.action
        if action == "diagnose":
            if not args.owner:
                return await diagnose(db, mid=args.id)
            if not args.id or not args.consent:
                raise PermissionError(
                    "Нужны --id и --consent для своего тестового сообщения в Избранном"
                )
        if action == "demo":
            return await demo(db, dest)
        if action == "reissue" and not args.owner:
            return await launch(args, db, dest)
        if action == "picker" and not args.owner:
            if args.chat != 106 or not set(args.ids) <= {1, 2}:
                raise ValueError("В демо доступны только 106 --ids 1 2")
            return await launch(args, db, dest, Fixture(106))
        if action == "grant-demo":
            db.test_grant(args.receipt)
            return db.status()
        if action == "status":
            return db.status() | {"last_export": db.history_job(), "disk": db.disk()}
        if action == "archives":
            return periods(db, dest, args.chat, *dates(args))
        if (
            action == "export"
            and args.start
            and args.end
            and not (args.link or args.ids or args.fresh)
        ):
            found = periods(db, dest, args.chat, *dates(args))
            if found["copies"]:
                return found | {
                    "next": "Для целой проверенной копии используйте reissue. "
                    "Для новой выборки укажите период без квитанции или добавьте --fresh."
                }
        if action == "remove":
            db.choose(args.chat, False)
            return db.status()
        if action == "snapshot" and not args.owner:
            return snapshot(db, dest)
        if action in ("verify", "clean"):
            if root.stat().st_dev == folder.stat().st_dev:
                print("Внимание! Выгрузка и база на одном томе. Сохраните отдельную копию.")
            return check_snapshot(
                db, dest, args.name, confirm=getattr(args, "confirm_sha256", None)
            )
        if not args.owner:
            raise ValueError("Нужен --owner с ID собственного тестового аккаунта")
        return await telegram(args, db, dest)


def main():
    if os.name != "nt":
        os.umask(0o077)
    try:
        result = asyncio.run(run(cli()))
        if result is not None:
            output(result)
    except KeyboardInterrupt:
        print("Работа остановлена")
    except (OSError, RuntimeError, ValueError, sqlite3.Error, BadZipFile) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
