"""Только искусственные записи. Модуль не открывает сетевых подключений."""

from .export import one_off, snapshot


def sample(cid, mid, text, outgoing=False):
    return {
        "id": mid,
        "chat_id": cid,
        "date": 1767225600 + mid * 120,
        "can_be_saved": True,
        "auto_delete_in": 0,
        "is_outgoing": outgoing,
        "sender_id": {"@type": "messageSenderUser", "user_id": 0 if outgoing else cid},
        "content": {"@type": "messageText", "text": {"text": text}},
    }


class Fixture:
    handler = None

    def __init__(self, cid):
        self.cid = cid
        self.data = [
            [
                sample(cid, 2, "Да, это отдельная выгрузка.", True),
                sample(cid, 1, "Этот диалог в мониторинге?"),
            ],
            [],
        ]

    async def call(self, method, **params):
        if method == "getMessage":
            for m in self.data[0]:
                if m["id"] == params["message_id"] and params["chat_id"] == self.cid:
                    return m
            raise ValueError("Нет такого тестового сообщения")
        if method == "getMessageProperties":
            return {"can_be_saved": True, "can_be_forwarded": True}
        if method == "getChat":
            return {
                "id": self.cid,
                "has_protected_content": False,
                "type": {"@type": "chatTypePrivate"},
                "message_auto_delete_time": 0,
            }
        if method == "getChatHistory":
            return {"messages": self.data.pop(0)}
        raise ValueError(method)


async def demo(store, dest):
    if store.owner:
        raise PermissionError("Для демо используется отдельная база")
    for cid in range(101, 106):
        store.choose(cid, since=0)
    for i, line in enumerate(
        ("Встречаемся в субботу?", "Да. В 10:00 у входа.", "Возьму термос ☕", "До встречи!"), 1
    ):
        store.apply(
            {"@type": "updateNewMessage", "message": sample(101, i, line, i % 2 == 0)}, True
        )
    store.apply(
        {
            "@type": "updateMessageContent",
            "chat_id": 101,
            "message_id": 2,
            "new_content": sample(101, 2, "Да. В 10:30 у входа.")["content"],
        }
    )
    q = store.status(True)
    name = snapshot(store, dest, q["auto_due"]) if q["used"] else None
    result = await one_off(Fixture(106), store, dest, 106)
    return {
        "snapshot": name,
        "history": result,
        "watch": len(q["watch"]),
        "quota_alert": q["warning"],
        "auto": q["auto_due"],
    }
