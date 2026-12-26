"""Только память процесса. Сетевых запросов и отправки в Telegram нет."""

import time
from pathlib import Path

from .demo import Fixture, sample


class DemoChat:
    handler = None

    def __init__(self, root):
        self.root = root
        self.chats = {}
        for cid in (106, 107):
            items = (
                Fixture(cid).data[0] if cid == 106 else [sample(cid, 1, "Проверяем передачу фото")]
            )
            self.chats[cid] = {r["id"]: r for r in items}
        self.chats[106][3] = dict(
            sample(106, 3, ""), self_destruct_type={"@type": "messageSelfDestructTypeImmediately"}
        )
        self.files = {}
        path = Path(__file__).parent / "assets" / "light.jpg"
        self.files[1] = path.read_bytes()
        self.chats[107][2] = dict(
            sample(107, 2, ""),
            content={
                "@type": "messagePhoto",
                "photo": {
                    "sizes": [
                        {
                            "width": 1500,
                            "height": 1984,
                            "photo": dict(
                                id=1, size=len(self.files[1]), local={"can_be_downloaded": True}
                            ),
                        }
                    ]
                },
            },
        )

    async def call(self, method, **kw):
        cid = kw.get("chat_id")
        if method == "getChat":
            if cid not in self.chats:
                raise PermissionError
            return dict(
                await Fixture(cid).call(method, **kw),
                title="Диалог для теста" if cid == 106 else "Медиа",
            )
        if method == "getMessageProperties":
            return {"can_be_saved": True, "can_be_forwarded": True}
        if method in ("openChat", "closeChat", "sendChatAction", "viewMessages"):
            return {}
        if method == "getMessage":
            return self.chats[cid][kw["message_id"]]
        if method in ("getChatHistory", "searchChatMessages"):
            return {
                "messages": [
                    r
                    for i, r in sorted(self.chats[cid].items(), reverse=True)
                    if (not kw["from_message_id"] or i <= kw["from_message_id"])
                    and kw.get("query", "").casefold()
                    in r["content"].get("text", {}).get("text", "").casefold()
                ][:30]
            }
        if method in ("downloadFile", "deleteFile"):
            fid = kw["file_id"]
            path = self.root / "cache" / f"demo-{fid}.jpg"
            if method == "deleteFile":
                path.unlink(missing_ok=True)
                return {}
            path.parent.mkdir(exist_ok=True)
            with path.open("xb") as out:
                out.write(self.files[fid])
            return dict(id=fid, local=dict(path=str(path), is_downloading_completed=True))
        if method == "sendMessage":
            content = kw["input_message_content"]
            text = content.get("text", content.get("caption", {})).get("text", "")
            if content["@type"] != "inputMessageText":
                text += " [тест вложения без отправки]"
            mid = max(self.chats[cid]) + 1
            m = sample(cid, mid, text, True)
            m["date"] = int(time.time())
            m["reply_to"] = kw.get("reply_to")
            self.chats[cid][mid] = m
            return m
        raise ValueError(method)
