"""Локальная сверка. Результат содержит только типы, счётчики и признаки совпадения."""

from html.parser import HTMLParser
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .demo import Fixture
from .export import one_off
from .history import check_chat, normalize
from .media import permitted
from .storage import Directory


class Rows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.reading = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = a.get("class", "").split()
        if tag == "div" and "msg-row" in classes:
            self.rows.append(
                dict(id=a["id"], outgoing="out" in classes, search=a.get("data-search"), text="")
            )
        elif tag == "div" and "text" in classes:
            self.reading = True
        elif self.reading and tag == "br":
            self.handle_data("\n")

    def handle_endtag(self, tag):
        if tag == "div":
            self.reading = False

    def handle_data(self, data):
        if self.reading:
            self.rows[-1]["text"] += data


def compare(source, pages):
    parsed = Rows()
    for page in pages:
        parsed.feed(page)
    parsed.close()
    messages = [normalize(raw) for raw in source]
    if not all(messages):
        raise PermissionError("Содержимое не разрешено для диагностики")
    texts = [m.text for m in messages]
    return dict(
        source=len(source),
        processed=len(messages),
        rendered=len(parsed.rows),
        types=[raw["content"]["@type"] for raw in source],
        source_matches=all(
            (m.mid, m.kind, m.outgoing, m.text)
            == (
                raw["id"],
                raw["content"]["@type"],
                raw["is_outgoing"],
                raw["content"].get("text", raw["content"].get("caption", {})).get("text", ""),
            )
            for m, raw in zip(messages, source, strict=True)
        ),
        order_matches=[r["id"] for r in parsed.rows] == [f"msg-{m.mid}" for m in messages],
        direction_matches=[r["outgoing"] for r in parsed.rows] == [m.outgoing for m in messages],
        search_matches=[r["search"] for r in parsed.rows] == texts,
        text_matches=[r["text"] for r in parsed.rows] == texts,
        controls_present=all('id="search"' in p and 'id="themeToggle"' in p for p in pages),
    )


async def diagnose(store, client=None, mid=None, consent=False):
    if client is None:
        if store.owner or mid is not None:
            raise PermissionError("Доступен только синтетический профиль")
        cid = 106
        client = Fixture(cid)
        client.data[0][1]["content"]["text"]["text"] = 'Проверка <тега> & "кавычек"\n☀'
        ids = [1, 2]
    else:
        if (
            not consent
            or not store.owner
            or not mid
            or (await client.call("getMe"))["id"] != store.owner
        ):
            raise PermissionError("Нужно согласие владельца на одно своё тестовое сообщение")
        cid = store.owner
        ids = [mid]
    await check_chat(client, cid)
    source = []
    for i in ids:
        raw = await client.call("getMessage", chat_id=cid, message_id=i)
        if (
            raw["chat_id"] != cid
            or raw["id"] != i
            or not await permitted(client, raw)
            or (
                store.owner
                and (
                    not raw["is_outgoing"]
                    or raw["sender_id"].get("user_id") != cid
                    or raw.get("forward_info")
                    or raw.get("import_info")
                    or raw.get("via_bot_user_id")
                )
            )
        ):
            raise PermissionError("Допустимо только собственное тестовое сообщение без пересылки")
        source.append(raw)
    with TemporaryDirectory(dir=store.root, prefix="spydor-diagnostic-") as folder:
        dest = Directory(folder, store.plan)
        export = await one_off(client, store, dest, cid, ids=ids, retryable=False)
        with ZipFile(dest.path(export["name"])) as archive:
            pages = [archive.read(n).decode() for n in archive.namelist() if n.startswith("part-")]
        return compare(source, pages)
