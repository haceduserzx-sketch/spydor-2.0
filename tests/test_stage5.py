import asyncio
import io
import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import test_download
from test_beta import SECRET, build, init

from archive_pilot.beta import updates
from archive_pilot.capture import capture
from archive_pilot.demo import sample
from archive_pilot.download import serve
from archive_pilot.errors import ApiError
from archive_pilot.jobs import boundaries, part_range
from archive_pilot.journal import configure
from archive_pilot.portal import Portal


class StageFive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.h = build(self.root, 2)
        self.api, self.db = self.h.profiles[107]
        self.addCleanup(self.h.close)
        self.restart()

    def restart(self, **flags):
        old = self.h
        old.close()
        settings = dict(retained_chats={106: (107,), 107: (106,)}) | flags
        self.h = Portal(replace(old.roster, **settings), old.profiles, SECRET, self.root / "out")
        self.addCleanup(self.h.close)
        self.h.origin = "https://127.0.0.1"
        self.t = {uid: self.h.login(init(uid)) for uid in (106, 107)}

    def call(self, action, who=107, chat=106, **params):
        return self.h.request(self.t[who], dict(action=action, chat=chat, **params))

    def event(self, kind, **args):
        asyncio.run(updates(self.h, 107)({"@type": kind, **args}))

    def delete(self, mid, permanent=True):
        self.event(
            "updateDeleteMessages",
            chat_id=106,
            message_ids=[mid],
            is_permanent=permanent,
            from_cache=False,
        )
        self.api.chats[106].pop(mid, None)

    def test_account_id_scope_and_comparison(self):
        result = self.call("list", 106)
        self.assertEqual({a["account_id"] for a in result["accounts"]}, {106, 107})
        self.assertEqual(self.call("list")["accounts"], [])
        with self.assertRaises(PermissionError):
            self.call("switch", account_id=106)
        with self.assertRaises(PermissionError):
            self.call("switch", 106, account_id=107, target=106)
        with self.assertRaises(PermissionError):
            self.call("search_all", query="profile", all=True)
        for uid in (106, 107):
            self.h.profiles[uid][1].choose(106, since=0)
            self.call("open", uid)
        for source in ("archive", "telegram"):
            rows = self.call("search_all", 106, query="PrOfIlE", all=True, source=source)["groups"]
            for group in rows:
                report = group["hits"][0]["comparison"]
                self.assertEqual(report["source"], report["processed"])
                self.assertIn("profile " + str(group["account_id"]), report["rendered"])
            self.assertEqual(
                [(r["account_id"], [h["text"] for h in r["hits"]]) for r in rows],
                [(106, ["profile 106"]), (107, ["profile 107"])],
            )
        self.assertIn("поиск", self.call("profile")["inbox"][0]["body"])
        self.assertEqual(self.call("switch", 106, account_id=107)["account_id"], 107)
        with self.assertRaises(PermissionError):
            self.call("inspect", 106, account_id=106, mid=1)
        report = self.call("inspect", 106, account_id=107, mid=1)
        self.assertEqual(report["comparison"]["source"]["text"], "profile 107")
        self.assertNotIn("comparison", self.call("inspect", mid=1))
        with self.assertRaises(PermissionError):
            self.call("prepare", 106, text="no")
        self.call("switch", 106, account_id=106)
        self.call("manage", 106, op="block", target=107, value=True, request="b")
        rows = self.call("search_all", 106, query="profile", all=True)["groups"]
        self.assertEqual(rows[1]["status"], "unavailable")
        self.assertFalse(rows[1]["hits"])

    def test_developer_disabled(self):
        self.restart(developer_mode=False)
        self.assertFalse(self.call("list", 106)["developer_mode"])
        self.call("open", 106)
        self.assertNotIn("comparison", self.call("inspect", 106, mid=1))
        for op, params in [
            ("switch", dict(target=107)),
            ("search_all", dict(query="profile", all=True)),
            ("diagnose", dict(mid=1)),
        ]:
            with self.assertRaises(PermissionError):
                self.call(op, 106, **params)

    def test_search_cursor_and_privacy(self):
        self.db.choose(106, since=0)
        for mid in range(10, 38):
            self.api.chats[106][mid] = sample(106, mid, "Искра " + str(mid))
        self.call("open")
        for source in ("telegram", "archive"):
            hits = []
            offset = 0
            while True:
                result = self.call("search_all", source=source, query="исКРА", offset=offset)
                hits.extend(h["mid"] for h in result["groups"][0]["hits"])
                if not result["more"]:
                    break
                offset = result["next"]
                with self.assertRaises(ApiError):
                    self.call("search_all", query="другое", source=source, offset=offset)
            self.assertEqual(hits, list(range(37, 9, -1)))
        self.assertEqual(len(self.call("history", query="ИСКРА", archive=True)["rows"]), 28)
        self.assertFalse(self.call("search_all", query="%", source="archive")["groups"][0]["hits"])

    def test_versions_archive_after_deletion(self):
        self.db.choose(106, since=0)
        self.call("open")
        for i in range(33):
            updated = sample(106, 1, "Замена " + str(i))
            self.api.chats[106][1] = updated
            self.event(
                "updateMessageContent", chat_id=106, message_id=1, new_content=updated["content"]
            )
        self.assertTrue(asyncio.run(capture(self.h, 107)))
        first = self.call("inspect", mid=1)
        last = self.call("inspect", mid=1, offset=first["next"])
        self.assertEqual(len(first["versions"]) + len(last["versions"]), 34)
        self.assertEqual(last["versions"][-1]["text"], "profile 107")
        used = self.db.status()["used"]
        self.delete(1)
        self.delete(1)
        self.assertEqual(self.db.status()["used"], used)
        self.restart()
        self.call("open")
        copies = self.call("history", archive=True, query="Замена")["rows"]
        self.assertEqual(len(copies), 1)
        self.assertTrue(copies[0]["retained"])
        self.assertEqual(copies[0]["text"], "Замена 32")
        self.assertTrue(self.call("inspect", mid=1)["retained"])
        self.assertTrue(self.call("search_all", query="замена")["groups"][0]["hits"][0]["retained"])
        with self.assertRaises(PermissionError):
            self.call("react", mid=1, emoji="👍")
        receipt = self.call("snapshot")
        with ZipFile(self.db.vault / receipt["name"]) as z:
            html = z.read("part-00001.html").decode()
            self.assertIn("Замена 32", html)
            self.assertIn('data-del="1"', html)
        self.restart(retained_chats={})
        self.assertFalse(self.call("deliveries")["items"])
        self.assertFalse(self.call("search_all", query="Замена")["groups"][0]["hits"])

    def test_retention_fail_closed(self):
        self.db.choose(106, since=0)
        self.event("updateNewMessage", message=self.api.chats[106][1])
        self.delete(1)
        self.assertEqual(self.db.status()["used"], 0)
        self.call("open")
        self.delete(4, False)
        self.assertFalse(self.call("history", archive=True, query="Привет")["rows"])
        self.delete(2)
        self.assertTrue(self.call("inspect", mid=2)["retained"])
        self.event("updateMessageEphemeralContent", chat_id=106, message_id=2)
        self.assertFalse(self.call("history", archive=True)["rows"])
        with self.assertRaises(ApiError) as err:
            self.call("inspect", mid=3)
        self.assertEqual(err.exception.code, "ephemeral_restricted")
        configure(self.db, ())
        self.db.apply(
            {"@type": "updateNewMessage", "message": sample(106, 12, "test")}, verified=True
        )
        self.delete(12)
        self.assertEqual(self.db.status()["used"], 0)

    def test_explicit_errors_and_reactions(self):
        self.call("open")
        for action in self.call("capabilities")["todo"]:
            with self.assertRaises(ApiError) as err:
                self.call(action)
            self.assertEqual(err.exception.status, 501)
            self.assertEqual(err.exception.payload()["status"], "todo")
        with self.assertRaises(ApiError) as err:
            self.call("unknown")
        self.assertEqual(err.exception.code, "unknown_action")
        self.call("react", mid=1, emoji="🤝")
        self.assertEqual(self.api.reacts, ["addMessageReaction"])
        with self.assertRaises(PermissionError):
            self.call("react", mid=1, emoji="⭐")

    def test_confirm_all_and_unhide(self):
        self.call("alias", title="Первый", hidden=True)
        self.call("unhide_all")
        dialog = self.call("list")["dialogs"][0]
        self.assertEqual((dialog["title"], dialog["hidden"]), ("Первый", False))
        self.db.choose(106, since=0)
        self.call("open")
        wrong = self.call("forget")["challenge"]
        with self.assertRaises(PermissionError):
            self.call("forget_all", confirm=wrong)
        stale = self.call("forget_all")["challenge"]
        self.event("updateNewMessage", message=sample(106, 12, "новое"))
        with self.assertRaises(PermissionError):
            self.call("forget_all", confirm=stale)
        self.assertGreater(self.db.status()["used"], 0)
        key = self.call("forget_all")["challenge"]
        self.assertEqual(self.call("forget_all", confirm=key)["used"], 0)
        self.assertFalse(self.db.status()["watch"])
        self.assertFalse(self.h.accounts[107].preferences())
        self.assertTrue(self.api.chats[106])

    def test_legacy_parts(self):
        self.assertEqual(boundaries([10, 8, 2, 100, 3], 3, 10), [0, 1, 3, 4])
        for expr, expected in [
            ("все", (1, 5)),
            ("с 5 по 3", (3, 5)),
            ("-3", (1, 3)),
            ("2-", (2, 5)),
            ("2", (2, 2)),
            ("2..4", (2, 4)),
        ]:
            self.assertEqual(part_range(expr, 5), expected)
        for expr in ("", "-", "0", "2-6"):
            with self.assertRaises(ApiError):
                part_range(expr, 5)
        self.call("open")
        with patch("archive_pilot.jobs.boundaries", return_value=[0, 1, 2]):
            plan = self.call("plan", page=100, format="html", ids=[1, 2, 4])
            self.assertEqual(plan["parts"], 3)
            self.call("run", part_range="2-")
        for _ in range(300):
            state = self.call("job")
            if not state.get("running"):
                break
            time.sleep(0.025)
        self.assertEqual(state["phase"], "Готово", state)
        with ZipFile(self.db.vault / state["file"]["file_name"]) as z:
            self.assertIn('id="msg-2"', z.read("part-00001.html").decode())
            self.assertIn('id="msg-4"', z.read("part-00002.html").decode())

    def test_live_pair_send_and_receipt(self):
        self.call("open", chat=107)
        primary = self.h.upload(self.t[107], io.BytesIO(b"jpeg"), 4, "jpg")["upload"]
        with self.assertRaises(ApiError):
            self.h.upload(self.t[107], io.BytesIO(b"clip"), 4, "mov", "wrong")
        with self.assertRaises(ApiError):
            self.h.upload(self.t[107], io.BytesIO(b""), 500_000_000, "mov", primary)
        clip = self.h.upload(self.t[107], io.BytesIO(b"clip"), 4, "mov", primary)["upload"]
        with self.assertRaises(PermissionError):
            self.call("prepare", chat=107, text="", kind="live_photo", upload=primary)
        prepared = self.call(
            "prepare", chat=107, text="пара", kind="live_photo", upload=primary, live_upload=clip
        )
        self.assertEqual(prepared["bytes"], 8)
        app = self.h.current(self.t[107])
        self.h.sweep()
        sent = []
        original = self.api.call

        async def submit(method, **kw):
            if method == "sendMessage":
                data = kw["input_message_content"]
                self.assertEqual(data["@type"], "inputMessagePhoto")
                sent.append(
                    [Path(data["photo"][key]["path"]).read_bytes() for key in ("photo", "video")]
                )
            return await original(method, **kw)

        self.api.call = submit
        self.call("confirm", chat=107, token=prepared["token"])
        self.assertEqual(sent, [[b"jpeg", b"clip"]])
        self.assertFalse(list(app.dest.root.glob("upload-*")))
        with self.assertRaises(PermissionError):
            self.call("confirm", chat=107, token=prepared["token"])
        content = self.api.chats[107][2]["content"]
        content["video"] = {"video": content["photo"]["sizes"][0]["photo"]}
        result = self.call("export", chat=107, format="media", ids=[2])
        self.assertEqual(result["file"]["file_name"], self.call("deliveries")["items"][0]["name"])
        with ZipFile(self.db.vault / result["file"]["file_name"]) as z:
            self.assertEqual(len([s for s in z.namelist() if s.startswith("media/")]), 2)

    def test_upload_cancel_and_timeout(self):
        self.call("open")
        app = self.h.current(self.t[107])
        for cancel in (True, False):
            token = app.upload(io.BytesIO(b"png"), 3, "png")["upload"]
            app.upload(io.BytesIO(b"same"), 4, "mp4", token)
            if cancel:
                self.call("cancel")
            else:
                app.upload_until = 0
                self.h.sweep()
            self.assertIsNone(app.file)
            self.assertIsNone(app.clip)
            self.assertFalse(list(app.dest.root.glob("upload-*")))

    def test_api_contract_over_https(self):
        test_download.Download.setUp(self)
        with serve(self.d, self.cert, self.key, portal=self.h) as d:
            headers = {"Origin": d.origin}

            def post(path, payload, **more):
                return test_download.Download.request(
                    self,
                    d.origin + path,
                    "POST",
                    headers | more,
                    payload if isinstance(payload, bytes) else json.dumps(payload),
                )

            session = post("/session", dict(initData=init(107)))
            headers["Cookie"] = session.getheader("Set-Cookie").split(";")[0]
            for operation, code, status in [
                ({"action": "send_album"}, "send_album", 501),
                ({"action": "list", "account_id": 106}, "access_denied", 403),
                ({"action": "inspect", "chat": 106, "mid": 3}, "ephemeral_restricted", 403),
                ({"action": "search_all", "query": "q", "all": True}, "access_denied", 403),
                ({"action": "get_something"}, "unknown_action", 400),
            ]:
                response = post("/select", operation)
                self.assertEqual(response.status, status)
                obj = json.load(response)
                self.assertEqual(obj["error"], code)
                self.assertEqual(obj["status"], "todo" if status == 501 else "error")
                self.assertTrue(obj["message"])
            self.assertEqual(post("/select", dict(action="open", chat=106)).status, 200)
            primary = json.load(post("/upload", b"photo", **{"X-Extension": "jpg"}))["upload"]
            clip = json.load(
                post("/upload", b"movie", **{"X-Extension": "mp4", "X-Live-Upload": primary})
            )["upload"]
            prepared = json.load(
                post(
                    "/select",
                    dict(
                        action="prepare",
                        chat=106,
                        kind="live_photo",
                        upload=primary,
                        live_upload=clip,
                        text="pair",
                    ),
                )
            )
            self.assertEqual(prepared["bytes"], 10)
            self.assertEqual(post("/select", dict(action="cancel", chat=106)).status, 200)

    def test_reactions_do_not_duplicate_history(self):
        self.db.choose(106, since=0)
        self.call("open")
        self.api.chats[106][1]["interaction_info"] = self.api.chats[106][4]["interaction_info"]
        row = self.call("history")["rows"][0]
        self.assertEqual(row["reactions"], {"👍": 3})
        self.assertEqual(row["versions"], 1)
        self.assertEqual(len(self.call("inspect", mid=1)["versions"]), 1)
