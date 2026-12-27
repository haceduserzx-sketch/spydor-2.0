import asyncio
import gzip
import hmac
import json
import os
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from zipfile import ZipFile

from archive_pilot.accounts import DAY
from archive_pilot.beta import updates
from archive_pilot.config import Plan
from archive_pilot.convert import convert
from archive_pilot.demo import sample
from archive_pilot.demo_chat import DemoChat
from archive_pilot.gate import Roster
from archive_pilot.portal import Portal
from archive_pilot.store import Store
from archive_pilot.td import Client, Native

SECRET = "synthetic-test-only"


def init(uid, stamp=None):
    data = dict(
        user=json.dumps({"id": uid}),
        auth_date=str(int(time.time()) if stamp is None else stamp),
        query_id=os.urandom(8).hex(),
    )
    text = "\n".join(f"{key}={val}" for key, val in sorted(data.items()))
    key = hmac.digest(b"WebAppData", SECRET.encode(), "sha256")
    data["hash"] = hmac.digest(key, text.encode(), "sha256").hex()
    return urlencode(data)


class TestClient(DemoChat):
    def __init__(self, db):
        super().__init__(db.root)
        self.owner = db.owner
        self.approved_groups = {-10}
        msg = sample(106, 4, "😀 Привет <b>", False)
        msg["content"]["text"]["entities"] = [
            {"offset": 3, "length": 6, "type": {"@type": "textEntityTypeBold"}}
        ]
        msg["interaction_info"] = {
            "reactions": {
                "reactions": [
                    {"type": {"@type": "reactionTypeEmoji", "emoji": "👍"}, "total_count": 3}
                ]
            }
        }
        msg["forward_info"] = {"origin": {"sender_name": "Друг"}}
        msg["reply_to"] = {"message_id": 1}
        self.chats[106][4] = msg
        self.chats[-10] = {1: sample(-10, 1, "group")}
        self.reacts = []
        self.chats[106][1]["content"]["text"]["text"] = "profile " + str(self.owner)

    async def call(self, method, **kw):
        if method == "getMe":
            return dict(id=self.owner, first_name="Тест", phone_number="synthetic")
        if method in ("getChat", "getUser"):
            photo = {
                "small": dict(id=1, size=len(self.files[1]), local={"can_be_downloaded": True})
            }
            if method == "getUser":
                return dict(id=kw["user_id"], profile_photo=photo)
            chat = await super().call(method, **kw)
            chat["photo"] = photo
            if kw["chat_id"] < 0:
                chat["type"] = {
                    "@type": "chatTypeSupergroup",
                    "is_channel": False,
                    "supergroup_id": 10,
                }
            return chat
        if method == "getSupergroup":
            return {"id": kw["supergroup_id"], "status": {"@type": "chatMemberStatusMember"}}
        if method in ("addMessageReaction", "removeMessageReaction"):
            self.reacts.append(method)
            return {}
        return await super().call(method, **kw)


def build(base, n=5):
    path = base / "config.toml"
    path.write_text(
        "admin=106\nallow_send=true\n"
        + "".join(
            f"[[accounts]]\nid={uid}\nchats=[106,107,-10]\ndiagnostic_consent=true\n"
            for uid in range(106, 106 + n)
        )
    )
    roster = Roster.read(path)
    profiles = {}
    for uid in roster.scopes:
        store = Store(base / str(uid), uid, Plan.load("pilot.toml"))
        profiles[uid] = (TestClient(store), store)
    portal = Portal(roster, profiles, SECRET, base / "out")
    portal.origin = "https://127.0.0.1"
    return portal


class Beta(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.h = build(self.base)
        self.addCleanup(self.h.close)
        self.t = {uid: self.h.login(init(uid)) for uid in self.h.profiles}

    def call(self, action, who=107, chat=106, **data):
        return self.h.request(self.t[who], dict(action=action, chat=chat, **data))

    def test_gate(self):
        with self.assertRaises(ValueError):
            build(self.base, 6)
        for raw in [
            init(111),
            init(107, 1),
            init(106) + "&hash=0",
            init(108).replace("108", "109"),
        ]:
            with self.assertRaises(PermissionError):
                self.h.login(raw)
        raw = init(107)
        token = self.h.login(raw)
        with self.assertRaises(PermissionError):
            self.h.login(raw)
        with self.assertRaises(PermissionError):
            self.call("list")
        self.assertEqual(self.h.request(token, {"action": "list"})["owner"], 107)
        with (
            patch("archive_pilot.gate.time.monotonic", return_value=10**14),
            self.assertRaises(PermissionError),
        ):
            self.h.current(token)

    def test_isolation_and_admin(self):
        for op in ("members", "manage", "switch", "broadcast"):
            with self.assertRaises(PermissionError):
                self.call(op, target=108)
        with self.assertRaises(PermissionError):
            self.call("open", chat=109)
        self.call("open")
        with self.assertRaises(PermissionError):
            self.call("diagnose", mid=1)
        self.call("switch", 106, target=108)
        self.assertTrue(self.call("list", 106)["readonly"])
        result = self.call("open", 106)
        self.assertEqual(result["rows"][0]["text"], "profile 108")
        self.assertTrue(result["rows"][2]["restricted"])
        self.assertIn("<strong>Привет</strong>", result["rows"][3]["html"])
        self.assertEqual(result["rows"][3]["reactions"], {"👍": 3})
        self.assertEqual(result["rows"][3]["forward"]["name"], "Друг")
        report = self.call("diagnose", 106, mid=4)
        self.assertEqual(report["source"], report["processed"])
        self.assertNotIn("phone_number", json.dumps(report))
        for op in ("prepare", "confirm", "watch", "export", "react", "clean", "forget", "trial"):
            with self.assertRaises(PermissionError):
                self.call(op, 106)
        with self.assertRaises(PermissionError):
            self.call("diagnose", 106, mid=3)
        self.call("open", 106, 107)
        url = self.call("preview", 106, 107, mid=2)["url"]
        self.assertIsNotNone(self.h.find(self.t[106], urlsplit(url).path))
        self.assertIsNone(self.h.find(self.t[109], urlsplit(url).path))
        self.call("switch", 106, target=106)
        self.assertIsNone(self.h.find(self.t[106], urlsplit(url).path))
        self.assertIn("диагностики", self.call("profile", 108)["inbox"][0]["body"])

    def test_revocation(self):
        self.call("open", 108, 107)
        path = urlsplit(self.call("preview", 108, 107, mid=2)["url"]).path
        self.assertIsNotNone(self.h.find(self.t[108], path))
        self.call("manage", 106, op="block", target=108, value=True, request="b")
        self.assertIsNone(self.h.find(self.t[108], path))
        with self.assertRaises(PermissionError):
            self.h.login(init(108))
        self.call("manage", 106, op="block", target=108, value=False, request="u")
        with self.assertRaises(PermissionError):
            self.call("list", 108)
        self.t[108] = self.h.login(init(108))
        self.assertEqual(self.call("list", 108)["owner"], 108)

    def test_accounts(self):
        self.call("trial")
        with self.assertRaises(ValueError):
            self.call("trial")
        expires = self.call("profile")["state"]["expires"]
        self.call("refer", inviter=106)
        with self.assertRaises(ValueError):
            self.call("refer", inviter=109)
        self.assertEqual(self.call("profile")["state"]["expires"], expires + 2 * DAY)

        def admin(op, val):
            self.call(
                "manage", 106, target=107, op=op, value=val, request=op + str(val), comment="тест"
            )

        admin("discount", 20)
        quote = self.call("quote", product="month")
        self.assertEqual(quote["stars"], 60)
        checkout = dict(order=quote["id"], currency="XTR", sandbox=True, stars=60)
        for changes in ({"stars": 1}, {"currency": "EUR"}, {"sandbox": False}):
            with self.assertRaises(ValueError):
                self.call("checkout", **(checkout | changes))
        with self.assertRaises(ValueError):
            self.call("checkout", 108, **checkout)
        self.call("checkout", **checkout)
        self.call("checkout", **checkout)
        self.assertEqual(self.call("profile")["state"]["expires"], expires + 32 * DAY)
        self.assertEqual(self.call("profile")["state"]["discount"], 0)
        admin("days", -2)
        admin("days", 4)
        self.assertEqual(self.call("profile")["state"]["expires"], expires + 34 * DAY)
        admin("space", 100)
        self.assertEqual(self.call("profile")["limit"], 1_100_000_000)
        with self.assertRaises(ValueError):
            admin("space", 100)
        q = self.call("quote", product="storage")
        self.assertEqual(q["stars"], 40)
        self.assertEqual(self.call("profile")["prices"]["storage"]["volume"], 500_000_000)
        for _ in range(2):
            self.call("checkout", order=q["id"], stars=q["stars"], sandbox=True, currency="XTR")
        self.assertEqual(self.call("profile")["limit"], 1_600_000_000)
        self.assertEqual(self.call("list")["quota"]["limit"], 1_600_000_000)
        self.assertEqual(self.call("profile", 109)["limit"], 1_000_000_000)
        self.assertTrue(self.call("members", 106)["active"])
        self.call("settings", 108, field="notify", value=False)
        msg = dict(group="selected", ids=[107, 108], message="Привет", request="x")
        self.assertEqual(self.call("broadcast", 106, **msg)["delivered"], 1)
        self.assertEqual(self.call("broadcast", 106, **msg)["delivered"], 0)
        self.assertEqual(self.call("profile")["inbox"][0]["body"], "Привет")
        self.call("seen")
        self.assertTrue(self.call("profile")["inbox"][0]["seen"])

    def test_prefs_archive_and_updates(self):
        self.call("alias", title="Тест чата", hidden=True)
        self.assertEqual(self.call("list")["dialogs"][0]["title"], "Тест чата")
        self.assertTrue(self.call("list")["dialogs"][0]["hidden"])
        self.call("reset")
        self.assertFalse(self.call("list")["dialogs"][0]["hidden"])
        self.assertEqual(self.call("open", chat=-10)["rows"][0]["text"], "group")
        self.call("open")
        self.assertTrue(self.call("avatar")["url"])
        self.assertTrue(self.call("avatar", mid=1)["url"])
        self.call("react", mid=1, emoji="👍")
        self.call("react", mid=1, emoji="👍", remove=True)
        api, db = self.h.profiles[107]
        self.assertEqual(api.reacts, ["addMessageReaction", "removeMessageReaction"])
        db.choose(106, since=0)
        self.call("history")
        asyncio.run(
            updates(self.h, 107)(
                {
                    "@type": "updateMessageInteractionInfo",
                    "chat_id": 106,
                    "message_id": 1,
                    "interaction_info": api.chats[106][4]["interaction_info"],
                }
            )
        )
        snap = self.call("snapshot")
        with ZipFile(self.base / "verified-107" / snap["name"]) as z:
            self.assertIn("reaction-badge", z.read("part-00001.html").decode())
        with self.assertRaises(ValueError):
            self.call("clean", name=snap["name"], digest="bad")
        self.assertGreater(db.status()["used"], 0)
        self.call("clean", name=snap["name"], digest=snap["sha256"])
        self.assertEqual(db.status()["used"], 0)
        api.chats[106][8] = sample(106, 8, "test")
        asyncio.run(
            updates(self.h, 107)({"@type": "updateNewMessage", "message": api.chats[106][8]})
        )
        self.assertGreater(db.status()["used"], 0)
        challenge = self.call("forget")["challenge"]
        self.call("forget", confirm=challenge)
        self.assertEqual(db.status()["used"], 0)
        with self.assertRaises(PermissionError):
            self.call("forget", confirm=challenge)

    def test_job_retry(self):
        self.call("open")
        plan = self.call("plan", format="both", page=1, ids=[1, 4])
        self.assertEqual(plan["parts"], 2)

        def finish():
            for _ in range(200):
                state = self.call("job")
                if not state.get("running"):
                    return state
                time.sleep(0.025)
            self.fail("Задание не завершилось")

        with patch("archive_pilot.jobs.one_off", side_effect=TimeoutError):
            self.call("run", first=2, last=2)
            self.assertTrue(finish()["retry"])
        self.t[107] = self.h.login(init(107))
        self.assertTrue(self.call("job")["retry"])
        self.call("retry")
        result = finish()
        self.assertEqual(result["phase"], "Готово", result)
        path = self.h.find(self.t[107], urlsplit(result["file"]["url"]).path)[0]
        with ZipFile(path) as z:
            html = z.read("part-00001.html").decode()
            self.assertIn('id="msg-4"', html)
            self.assertNotIn('id="msg-1"', html)
            self.assertIn("<strong>Привет</strong>", html)
            self.assertIn("avatars/106.jpg", html)
        self.assertEqual(self.call("profile")["used"], 0)
        self.assertFalse((self.base / "107" / "beta-retry.json").exists())

    def test_load(self):
        def read(uid):
            return self.call("open", uid)["rows"][0]["text"]

        seq = list(self.t) * 12
        with ThreadPoolExecutor(max_workers=5) as pool:
            result = list(pool.map(read, seq))
        self.assertEqual(result, [f"profile {uid}" for uid in seq])

    def test_release_ticket(self):
        self.call("open", chat=107)
        uri = self.call("preview", chat=107, mid=2)["url"]
        path = self.h.find(self.t[107], urlsplit(uri).path)[0]
        self.assertTrue(path.exists())
        asyncio.run(
            updates(self.h, 107)(
                {"@type": "updateMessageEphemeralContent", "chat_id": 107, "message_id": 2}
            )
        )
        self.assertIsNone(self.h.find(self.t[107], urlsplit(uri).path))
        self.h.sweep()
        self.assertFalse(path.exists())
        directory = self.h.current(self.t[107]).dest.root
        self.call("logout")
        self.h.sweep()
        self.assertFalse(directory.exists())

    def test_copy_and_range(self):
        api, db = self.h.profiles[107]
        db.choose(106, since=0)
        self.call("open")
        dates = {"start": "2026-01-01", "end": "2026-01-02"}
        plan = self.call("plan", **dates, format="txt", page=2, filter="text")
        self.assertEqual((plan["parts"], plan["total"]), (2, 3))
        self.assertTrue(plan["boundary"])
        with self.assertRaises(ValueError):
            self.call("run", first=1, last=2)
        item = sample(106, 5, "первая версия")
        db.apply({"@type": "updateNewMessage", "message": item})
        db.apply(
            {
                "@type": "updateMessageContent",
                "chat_id": 106,
                "message_id": 5,
                "new_content": sample(106, 5, "вторая версия")["content"],
            }
        )
        snap = self.call("snapshot")
        name = snap["name"]
        with ZipFile(self.base / "verified-107" / name) as z:
            page = z.read("part-00001.html").decode()
            self.assertIn("первая версия", page)
            self.assertIn("вторая версия", page)
        self.assertEqual(self.call("latest", name=name)["sha256"], snap["sha256"])
        self.call("clean", name=name, digest=snap["sha256"])
        issued = self.call("archives", **dates)
        self.assertEqual(issued["coverage"], "partial")
        self.assertTrue(issued["copies"][name]["available"])
        self.assertIn("file", self.call("copy", name=name))
        with self.assertRaises(PermissionError):
            self.call("copy", 108, name=name)

    def test_native_five_clients(self):
        async def probe():
            clients = [Client(Native()) for _ in range(5)]
            try:
                answers = await asyncio.gather(
                    *(api.call("getOption", name="version") for api in clients)
                )
                self.assertEqual(
                    [x["@client_id"] for x in answers], [api.wire.id for api in clients]
                )
            finally:
                await asyncio.gather(*(api.close() for api in clients))
            self.assertFalse(any(api.wire.id in Native._mailboxes for api in clients))

        asyncio.run(probe())

    def test_codecs(self):
        import imageio_ffmpeg
        from PIL import Image

        voice = self.base / "voice.ogg"
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=300:duration=0.2",
                "-c:a",
                "libopus",
                str(voice),
            ],
            check=True,
        )
        plan = Plan.load("pilot.toml")
        music = convert(voice, plan)
        self.assertEqual(music.suffix, ".m4a")
        subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(music), "-f", "null", "-"],
            check=True,
        )
        tgs = self.base / "a.tgs"
        tgs.write_bytes(
            gzip.compress(
                json.dumps(
                    {
                        "v": "5.5.0",
                        "w": 128,
                        "h": 128,
                        "fr": 30,
                        "ip": 0,
                        "op": 10,
                        "layers": [
                            {
                                "ty": 1,
                                "ind": 1,
                                "sw": 128,
                                "sh": 128,
                                "sc": "#2e8acc",
                                "ip": 0,
                                "op": 10,
                                "ks": {
                                    "o": {"k": 100},
                                    "r": {"k": 0},
                                    "p": {"k": [0, 0]},
                                    "a": {"k": [0, 0]},
                                    "s": {"k": [100, 100]},
                                },
                            }
                        ],
                    }
                ).encode()
            )
        )
        out = convert(tgs, plan)
        self.assertEqual(out.suffix, ".gif")
        with Image.open(out) as image:
            self.assertEqual(image.size, (192, 192))
        self.assertTrue(voice.exists() and tgs.exists())
