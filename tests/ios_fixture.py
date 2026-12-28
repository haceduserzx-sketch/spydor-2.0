"""Локальный HTTPS-стенд для tests/ios_visual.cjs. Только синтетические данные."""

import asyncio
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

from test_beta import build, init
from test_download import Download

from archive_pilot.demo import sample
from archive_pilot.download import serve
from archive_pilot.export import one_off
from archive_pilot.jobs import avatar
from archive_pilot.storage import Directory


def setup(api, assets):
    cid = 107
    api.files = {
        1: (assets / "avatar.jpg").read_bytes(),
        2: (assets / "sticker.webp").read_bytes(),
        3: (assets / "photo.jpg").read_bytes(),
    }
    original = api.call

    async def call(method, **kw):
        result = await original(method, **kw)
        if method == "getChat":
            if kw["chat_id"] == cid:
                result.update(title="имя пользователя", notification_settings={"mute_for": 600})
            elif kw["chat_id"] < 0:
                result.update(title="Команда Spydor")
            else:
                result.update(title="Избранное", unread_count=849)
        if method == "getUser":
            result["status"] = {"@type": "userStatusRecently"}
        if method == "getMe":
            result["first_name"] = "Александр"
        return result

    api.call = call

    def attachment(fid):
        return dict(id=fid, size=len(api.files[fid]), local={"can_be_downloaded": True})

    base = int(
        datetime.now(timezone.utc).replace(hour=23, minute=4, second=0, microsecond=0).timestamp()
    )
    lines = [
        "привет!",
        "здарова, это ты ищешь референсы для своего мессенджера?",
        "да я",
        "",
        "крутой стикер?",
        "смотри какой корабль нарисовал",
    ]
    items = {i: sample(cid, i, text, i in (1, 3, 6)) for i, text in enumerate(lines, 1)}
    for entry, offset in zip(items.values(), (0, 60, 61, 120, 121, 180), strict=True):
        entry["date"] = base + offset
    items[4]["content"] = {
        "@type": "messageSticker",
        "sticker": {
            "emoji": "😏",
            "format": {"@type": "stickerFormatWebp"},
            "sticker": attachment(2),
        },
    }
    items[5]["reply_to"] = {"message_id": 4}
    items[6]["content"] = {
        "@type": "messagePhoto",
        "caption": {"text": lines[-1]},
        "photo": {"sizes": [{"photo": attachment(3), "width": 580, "height": 448}]},
    }
    api.chats[cid] = items


def invoice_fixture(portal):
    """Моделируем ответ Test DC только через канал родительского процесса."""
    invoice = {}

    def bot(method, **params):
        if method == "createInvoiceLink":
            invoice.update(params)
            return "https://t.me/$synthetic"
        if method == "answerPreCheckoutQuery":
            return params["ok"]
        if method == "refundStarPayment":
            return params["telegram_payment_charge_id"] == "local-telegram-test"
        raise AssertionError(method)

    buyer = {"id": 107}
    for command in sys.stdin:
        if command.strip() == "switch":
            portal.billing.bot = bot
            print(init(107), flush=True)
            continue
        data = dict(
            invoice_payload=invoice["payload"],
            currency=invoice["currency"],
            total_amount=invoice["prices"][0]["amount"],
        )
        if command.strip() == "approve":
            update = {"pre_checkout_query": dict(data, id="synthetic", **{"from": buyer})}
        elif command.strip() == "settle":
            update = {
                "message": {
                    "chat": dict(buyer, type="private"),
                    "from": buyer,
                    "successful_payment": dict(
                        data, telegram_payment_charge_id="local-telegram-test"
                    ),
                }
            }
        else:
            raise AssertionError("Неизвестная команда стенда")
        portal.billing.update(update)
        print(portal.accounts[107].summary()["limit"], flush=True)


def main():
    assets = Path(sys.argv[1])
    tls = Download()
    try:
        tls.setUp()
        portal = build(tls.path, 2)
        tls.addCleanup(portal.close)
        api, store = portal.profiles[106]
        setup(api, assets)
        destination = Directory(tls.path / "exports", store.plan)
        options = SimpleNamespace(
            avatar=avatar, progress=lambda *_: None, page_size=100, convert=False, boundary=False
        )
        result = asyncio.run(
            one_off(
                api,
                store,
                destination,
                107,
                ids=[1, 2, 3, 4, 5, 6],
                end=int(time.time()) + 86400,
                mode="both",
                options=options,
            )
        )
        preview = assets / "Spydor-stage6.zip"
        shutil.copyfile(destination.path(result["name"]), preview)
        with ZipFile(preview) as archive:
            archive.extractall(assets / "offline")
        with serve(tls.d, tls.cert, tls.key, portal=portal) as http:
            print(
                json.dumps({"origin": http.origin, "init": [init(106) for _ in range(8)]}),
                flush=True,
            )
            invoice_fixture(portal)
    finally:
        tls.doCleanups()


if __name__ == "__main__":
    main()
