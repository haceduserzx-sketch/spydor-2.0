import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from archive_pilot.config import Plan
from archive_pilot.demo_chat import DemoChat
from archive_pilot.messenger import Messenger, outgoing
from archive_pilot.store import Store


class MessengerTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("SPYDOR_CHROME"), "Для проверки интерфейса нужен Chrome")
    def test_chrome(self):
        root = self.db.root
        web = Path("archive_pilot/web")
        page = (web / "messenger.html").read_text("utf8")
        for name in ("messenger.js", "download.js"):
            (root / name).write_bytes((web / name).read_bytes())
            page = page.replace('src="/' + name + '"', 'src="' + name + '"')
        driver = """<script>
        history.replaceState=()=>{};
        let sent=0;
        const q={used:100,limit:500000000,watch:[],percent:0};
        const sample={rows:[{id:5,text:'<img src=x> hello',kind:'messageText',date:1},
          {restricted:true,temporary:true}],before:5,quota:q};
        window.fetch=async (path,opts)=>{
          const p=JSON.parse(opts.body);
          if(p.action==='confirm') sent++;
          const responses={list:{dialogs:[{id:106,title:'Тест'}],demo:true,send:true,quota:q},
            open:sample,history:sample,prepare:{token:'t',title:'Тест',chat:106,reply:p.reply,text:p.text},
            confirm:{state:'sent'}};
          return {ok:true,json:async()=>responses[p.action]||{}};
        };
        window.addEventListener('load',async()=>{
          const by=id=>document.getElementById(id);
          await document.querySelector('nav button').onclick();
          if(document.querySelector('#feed img') || document.querySelectorAll('#feed input').length!==1) return;
          const box=document.querySelector('#feed input');
          box.click();
          if(by('selection').hidden)return;
          box.click();
          document.querySelector('#feed button').click();
          by('text').value='Ответ';
          await by('prepare').onclick();
          if(sent || !by('confirm').open || !by('summary').textContent.includes('Ответ на 5'))return;
          await by('cancel').onclick();
          if(sent || by('confirm').open)return;
          await by('prepare').onclick();
          await by('send').onclick();
          if(sent===1 && by('text').value==='')document.body.dataset.passed='yes';
        });
        </script>"""
        path = root / "messenger.html"
        path.write_text(page.replace("</head>", driver + "</head>"), encoding="utf8")
        result = subprocess.run(
            [
                os.environ["SPYDOR_CHROME"],
                "--headless",
                "--disable-background-networking",
                "--disable-extensions",
                "--no-first-run",
                "--user-data-dir=" + str(root / "browser"),
                "--window-size=390,844",
                "--dump-dom",
                path.as_uri(),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        self.assertTrue(b'data-passed="yes"' in result.stdout)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.db = Store(root / "profile", 0, Plan.load("pilot.toml"))
        self.api = DemoChat(self.db.root)
        self.msg = Messenger(self.api, self.db, {106: "Тест", 107: "Медиа"}, root / "out", True)
        self.msg.delivery.origin = "https://127.0.0.1"
        self.first = self.call("open")

    def call(self, action, chat=106, **values):
        return self.msg.request(dict(action=action, chat=chat, **values))

    def test_history_search_and_privacy(self):
        self.assertEqual(len(self.call("list")["dialogs"]), 2)
        self.assertEqual(self.first["rows"][-1], {"restricted": True, "temporary": True})
        self.assertEqual(self.call("history", query="мониторинге")["rows"][0]["id"], 1)
        self.assertEqual(len(self.call("history", before=2)["rows"]), 1)
        for chat in (True, 99, 107):
            with self.assertRaises(PermissionError):
                self.call("history", chat)
        for mid in (2, 3, True):
            with self.assertRaises(PermissionError):
                self.call("export", ids=[mid], format="html")
        self.assertIn("/d/", self.call("export", ids=[1], format="html")["file"]["url"])
        self.assertEqual(self.db.status()["used"], 0)
        self.assertIsNone(self.db.history_job())

    def test_reply_confirm_once_and_archive(self):
        self.call("watch", enabled=True)
        before = len(self.api.chats[106])
        draft = self.call("prepare", text="Да", reply=1)
        for token, cid in [("bad", 106), (draft["token"], 107)]:
            with self.assertRaises(PermissionError):
                self.call("confirm", cid, token=token)
        self.assertEqual(len(self.api.chats[106]), before)
        self.assertEqual(self.call("confirm", token=draft["token"])["state"], "sent")
        with self.assertRaises(PermissionError):
            self.call("confirm", token=draft["token"])
        row = self.call("history")["rows"][-1]
        self.assertEqual((row["reply"], row["text"]), (1, "Да"))
        self.assertEqual([row], self.call("history", archive=True)["rows"])
        self.assertGreater(self.db.status()["used"], 0)
        self.api.chats[106][row["id"]]["ephemeral_content"] = {"@type": "ephemeralMessageContent"}
        self.assertEqual(
            self.call("history", archive=True)["rows"], [{"restricted": True, "temporary": True}]
        )
        self.assertEqual(self.db.status()["used"], 0)
        self.assertFalse(self.call("history", archive=True)["rows"])
        self.call("watch", enabled=False)
        self.assertEqual(len(self.api.chats[106]), before + 1)

    def test_cancel_expiry_and_readonly(self):
        draft = self.call("prepare", text="первый")
        with patch("archive_pilot.messenger.time.monotonic", return_value=10**12):
            with self.assertRaises(PermissionError):
                self.call("confirm", token=draft["token"])
        self.call("cancel")
        with self.assertRaises(PermissionError):
            self.call("confirm", token=draft["token"])
        self.msg.allow_send = False
        with self.assertRaises(PermissionError):
            self.call("prepare", text="нет")
        with self.assertRaises(PermissionError):
            self.msg.upload(io.BytesIO(b"a"), 1, "txt")
        self.assertEqual(len(self.api.chats[106]), 3)

    def test_media_types(self):
        for kind, ext, typ, field in [
            ("document", "pdf", "Document", "document"),
            ("photo", "jpg", "Photo", "photo"),
            ("round", "mp4", "VideoNote", "video_note"),
            ("video", "mp4", "Video", "video"),
            ("animation", "gif", "Animation", "animation"),
            ("audio", "mp3", "Audio", "audio"),
            ("voice", "ogg", "VoiceNote", "voice_note"),
            ("sticker", "webp", "Sticker", "sticker"),
        ]:
            result = outgoing("", Path("local." + ext), kind)
            self.assertEqual(result["@type"], "inputMessage" + typ)
            self.assertEqual(result[field]["@type"], "input" + typ)
            self.assertEqual(result[field][field]["@type"], "inputFileLocal")
        with self.assertRaises(ValueError):
            outgoing("caption", Path("a.mp4"), "round")
        with self.assertRaises(ValueError):
            self.msg.upload(io.BytesIO(b"abc"), 4, "pdf")
        self.assertFalse(list(self.msg.dest.root.iterdir()))
        upload = self.msg.upload(io.BytesIO(b"abc"), 3, "jpg")
        data = self.call("prepare", text="подпись", kind="photo", **upload)
        self.assertEqual(data["bytes"], 3)
        self.call("open", 107)
        self.assertFalse(list(self.msg.dest.root.iterdir()))
        self.assertIn(
            ".jpg", self.call("export", 107, format="media", ids=[2])["file"]["file_name"]
        )

    def test_unknown_result_disables_send(self):
        old = self.api.call

        async def broken(method, **kw):
            if method == "sendMessage":
                raise TimeoutError
            return await old(method, **kw)

        self.api.call = broken
        draft = self.call("prepare", text="x")
        with self.assertRaises(TimeoutError):
            self.call("confirm", token=draft["token"])
        self.assertFalse(self.call("list")["send"])
        with self.assertRaises(PermissionError):
            self.call("prepare", text="x")

    def test_pending_results(self):
        old = self.api.call

        async def pending(method, **kw):
            if method == "sendMessage":
                return {
                    "id": 123,
                    "chat_id": 106,
                    "sending_state": {"@type": "messageSendingStatePending"},
                }
            return await old(method, **kw)

        self.api.call = pending
        for outcome, expected in [("Succeeded", "sent"), ("Failed", "failed")]:

            async def poll():
                await self.api.handler(
                    {
                        "@type": "updateMessageSend" + outcome,
                        "old_message_id": 123,
                        "message": {"chat_id": 106},
                    }
                )

            self.api.poll = poll
            draft = self.call("prepare", text="x")
            self.assertEqual(self.call("confirm", token=draft["token"])["state"], expected)
            self.assertIsNone(self.api.handler)
