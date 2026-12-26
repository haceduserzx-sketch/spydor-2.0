import unittest

from archive_pilot.history import normalize, pages


def raw(mid=1, chat=10, text="привет", date=100, **opts):
    return dict(
        {
            "chat_id": chat,
            "id": mid,
            "can_be_saved": True,
            "auto_delete_in": 0,
            "date": date,
            "is_outgoing": False,
            "sender_id": {"@type": "messageSenderUser", "user_id": chat},
            "content": {"@type": "messageText", "text": {"text": text}},
        },
        **opts,
    )


class History:
    def __init__(self, rows, protected=False):
        self.rows = rows
        self.protected = protected
        self.handler = None

    async def call(self, method, **kw):
        if method == "getMessageProperties":
            return {"can_be_saved": True, "can_be_forwarded": True}
        if method == "getChat":
            return {
                "id": kw["chat_id"],
                "type": {"@type": "chatTypePrivate"},
                "has_protected_content": self.protected,
                "message_auto_delete_time": 0,
            }
        assert method == "getChatHistory"
        return {"messages": self.rows.pop(0)}


class TestHistory(unittest.IsolatedAsyncioTestCase):
    async def test_overlap_and_dates(self):
        m = [raw(i, date=i) for i in range(1, 5)]
        api = History([[m[3]], [m[3], m[2], m[1]], [m[1], m[0]]])
        ids = [r["id"] async for pack, _ in pages(api, 10, 2, 4) for r in pack]
        self.assertEqual(ids, [3, 2])

    async def test_boundary(self):
        api = History([[raw()], [raw()]])
        self.assertEqual([state async for _, state in pages(api, 10)], ["page", "boundary"])

    async def test_block(self):
        for api in (History([], True), History([[raw(chat=42)]])):
            with self.assertRaises(PermissionError):
                await anext(pages(api, 10))
        for kw in (
            {"can_be_saved": False},
            {"auto_delete_in": 1},
            {"self_destruct_type": {"x": 1}},
            {"ephemeral_content": {"x": 1}},
            {"restriction_info": {"x": 1}},
        ):
            self.assertIsNone(normalize(raw(**kw)))
        self.assertEqual(normalize(raw()).text, "привет")
