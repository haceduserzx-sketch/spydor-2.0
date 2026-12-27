"""Фактическая передача по loopback TLS, без Telegram и внешних загрузок."""

import base64
import hashlib
import http.client
import io
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from test_beta import build, init
from test_media import Files

from archive_pilot.config import Plan
from archive_pilot.demo_chat import DemoChat
from archive_pilot.download import Delivery, serve
from archive_pilot.messenger import Messenger
from archive_pilot.picker import picker
from archive_pilot.store import Store


class Download(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        openssl = shutil.which("openssl") or Path(r"C:\Program Files\Git\usr\bin\openssl.exe")
        if not Path(openssl).is_file():
            self.skipTest("Для локальной проверки TLS нужен OpenSSL")
        self.key = self.path / "private.pem"
        self.openssl = str(openssl)
        self.cert = self.path / "tls.pem"
        subprocess.run(
            [
                str(openssl),
                "req",
                "-x509",
                "-nodes",
                "-newkey",
                "rsa:2048",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
                "-keyout",
                self.key,
                "-out",
                self.cert,
            ],
            check=True,
            capture_output=True,
        )
        self.context = ssl.create_default_context(cafile=str(self.cert))
        self.folder = self.path / "out"
        self.folder.mkdir()
        self.d = Delivery(42, self.folder)

    def request(self, url, method="GET", headers=None, body=None):
        u = urlsplit(url)
        con = http.client.HTTPSConnection(u.hostname, u.port, context=self.context, timeout=120)
        con.request(method, u.path, headers=headers or {}, body=body)
        res = con.getresponse()
        self.addCleanup(con.close)
        self.addCleanup(res.close)
        return res

    def test_beta_tls(self):
        portal = build(self.path, 2)
        self.addCleanup(portal.close)
        with serve(self.d, self.cert, self.key, portal=portal) as d:
            origin = d.origin

            def post(path, body, cookie="", source=origin):
                return self.request(
                    origin + path, "POST", {"Origin": source, "Cookie": cookie}, json.dumps(body)
                )

            self.assertEqual(post("/select", {"action": "list"}).status, 401)
            self.assertEqual(
                post("/session", {"initData": init(107)}, source="https://invalid.test").status, 403
            )

            def login(uid):
                res = post("/session", {"initData": init(uid)})
                self.assertEqual(res.status, 200)
                self.assertIn("HttpOnly", res.getheader("Set-Cookie"))
                return res.getheader("Set-Cookie").split(";")[0]

            token = login(107)
            other = login(106)
            self.assertEqual(post("/select", dict(action="open", chat=107), token).status, 200)
            res = post("/select", dict(action="preview", chat=107, mid=2), token)
            self.assertEqual(res.status, 200)
            url = json.load(res)["url"]
            self.assertEqual(self.request(url, headers={"Cookie": other}).status, 404)
            self.assertEqual(self.request(url).status, 404)
            with self.request(url, headers={"Cookie": token, "Range": "bytes=0-63"}) as res:
                self.assertEqual(res.status, 206)
                self.assertEqual(res.getheader("Content-Type"), "image/jpeg")
                self.assertEqual(len(res.read()), 64)

            def select(action, **params):
                return json.load(post("/select", dict(action=action, chat=107, **params), token))

            file = select("export", ids=[2], format="both")["file"]
            archive = file["url"]
            headers = {"Cookie": token}
            self.assertEqual(self.request(archive, headers={"Cookie": other}).status, 404)
            self.assertEqual(self.request(archive, "HEAD", headers).status, 200)
            with self.request(archive, headers=headers | {"Range": "bytes=0-63"}) as res:
                first = res.read()
                self.assertEqual(len(first), 64)
            self.assertIsNone(select("deliveries")["items"][0]["expires"])
            with self.request(archive, headers=headers | {"Range": "bytes=64-"}) as res:
                digest = hashlib.sha256(first + res.read()).hexdigest()
            self.assertIsNone(select("deliveries")["items"][0]["expires"])
            self.assertTrue(select("receive", name=file["file_name"], digest=digest)["expires"])
            self.assertEqual(post("/select", dict(action="logout"), token).status, 200)
            self.assertEqual(self.request(archive, headers=headers).status, 404)
            self.assertEqual(self.request(url, headers={"Cookie": token}).status, 404)

    @unittest.skipUnless(os.getenv("SPYDOR_CHROME"), "Нужен изолированный Chrome")
    def test_beta_mobile(self):
        portal = build(self.path, 2)
        self.addCleanup(portal.close)
        key = subprocess.check_output(
            [self.openssl, "pkey", "-in", str(self.key), "-pubout", "-outform", "DER"]
        )
        pin = base64.b64encode(hashlib.sha256(key).digest()).decode()
        prefix = "window.Telegram={WebApp:{ready(){},initData:" + json.dumps(init(106)) + "}};"
        driver = r"""
        window.addEventListener("load",async()=>{
          const pick=(root,t)=>[...document.querySelectorAll(root+" button")].find(b=>b.textContent.includes(t));
          const wait=async(test)=>{for(let i=0;i<200;i++){if(test())return;await new Promise(r=>setTimeout(r,25));}throw Error("timeout");};
          const mark=t=>document.body.dataset.check=t;
          mark("login");
          await wait(()=>pick("nav","106"));
          mark("developer");
          const by=id=>document.getElementById(id);
          if(by("accountSwitch").options.length!==2)return;
          await by("globalSearch").onclick();
          by("searchText").value="profile";by("allAccounts").checked=true;
          await pick("#sheet","Искать").onclick();
          const hits=document.querySelectorAll("#sheet .hit");
          if(hits.length!==2||!hits[0].textContent.includes("profile 106")||!hits[1].textContent.includes("profile 107"))return;
          mark("comparison");
          if(document.querySelectorAll("#sheet details").length!==2)return;
          await hits[1].onclick();
          if(!by("sheet").textContent.includes("История редактирования")||by("accountSwitch").value!=="107")return;
          by("sheet").close();
          by("accountSwitch").value="106";
          await by("accountSwitch").onchange();
          if(by("accountSwitch").value!=="106")return;
          mark("dialog");
          await pick("nav","106").onclick();
          mark("link");
          await by("contextMenu").onclick();
          await by("linkMedia").onclick();
          by("mediaUrl").value="http://example.invalid/";
          await pick("#sheet","Проверить и загрузить").onclick();
          if(!by("sheet").textContent.includes("HTTPS"))return;
          by("sheet").close();
          mark("live");
          const choose=(id,name)=>{
            const data=new DataTransfer();
            data.items.add(new File(["123"],name));
            by(id).files=data.files;by(id).onchange?.();
          };
          choose("file","image.jpg");by("kind").value="live_photo";by("kind").onchange();
          if(by("clipPicker").hidden)return;
          choose("clip","clip.mov");
          await by("prepare").onclick();
          if(!by("confirm").open||!by("summary").textContent.includes("clip.mov"))return;
          await by("cancel").onclick();by("clearFile").click();
          mark("row");
          if(!document.querySelector("article strong")||document.documentElement.scrollWidth>innerWidth)return;
          await pick("#feed","Сверить").onclick();
          if(!document.querySelector("#sheet").textContent.includes("TDLib"))return;
          mark("profile");
          document.querySelector("#sheet").close();
          document.querySelector("#back").click();
          await pick("aside","Профиль").onclick();
          if(!pick("#sheet","30 дней"))return;
          mark("storage");
          await pick("#sheet","500 МБ · 40 XTR").onclick();
          await pick("#sheet","Подтвердить тест").onclick();
          if(!document.querySelector("#quota").textContent.replace(/\s/g,"").includes("1500МБ"))return;
          await pick("#sheet","Выдача ZIP").onclick();
          if(!document.querySelector("#sheet").textContent.includes("24 часа"))return;
          document.querySelector("#sheet").close();
          mark("admin");
          await pick("aside","Админ").onclick();
          document.querySelector("#sheet select").value="107";
          await pick("#sheet","Открыть профиль").onclick();
          if(document.querySelector("#account").textContent.includes("Диагностика"))mark("ok");
        });
        """
        original = Path.read_bytes

        def inject(path):
            js = original(path)
            if path.name == "beta.js":
                return prefix.encode() + js + driver.encode()
            return js

        with (
            patch.object(Path, "read_bytes", inject),
            serve(self.d, self.cert, self.key, portal=portal) as d,
        ):
            result = subprocess.run(
                [
                    os.environ["SPYDOR_CHROME"],
                    "--headless",
                    "--disable-background-networking",
                    "--disable-extensions",
                    "--no-first-run",
                    "--user-data-dir=" + str(self.path / "browser"),
                    "--ignore-certificate-errors-spki-list=" + pin,
                    "--host-resolver-rules=MAP telegram.org ~NOTFOUND",
                    "--no-proxy-server",
                    "--virtual-time-budget=8500",
                    "--window-size=390,844",
                    "--dump-dom",
                    d.origin + "/",
                ],
                check=True,
                capture_output=True,
                timeout=45,
            )
            html = result.stdout.decode("utf8", "replace")
            self.assertTrue(
                'data-check="ok"' in html, html[html.find("<body") : html.find("<body") + 500]
            )

    def test_messenger(self):
        store = Store(self.path / "profile", 0, Plan.load("pilot.toml"))
        client = DemoChat(store.root)
        app = Messenger(client, store, {107: "Медиа"}, self.folder, True)
        with serve(app.delivery, self.cert, self.key, app.request, messenger=app) as d:
            headers = {
                "Authorization": "Bearer " + d.access,
                "Origin": d.origin,
                "X-Extension": "mp4",
            }

            def post(action, **data):
                res = self.request(
                    d.origin + "/select",
                    "POST",
                    headers,
                    json.dumps(dict(action=action, chat=107, **data)),
                )
                self.assertEqual(res.status, 200)
                return json.load(res)

            self.assertIn("messenger.js", self.request(d.origin + "/").read().decode())
            self.assertIn("confirm", self.request(d.origin + "/messenger.js").read().decode())
            post("open")
            url = d.origin + "/upload"
            self.assertEqual(self.request(url, "POST", body=b"x").status, 403)
            self.assertEqual(
                self.request(
                    url, "POST", dict(headers, Origin="https://invalid.test"), b"x"
                ).status,
                403,
            )
            upload = json.load(self.request(url, "POST", headers, b"sample bytes"))
            preview = post("prepare", kind="video", text="тест", **upload)
            self.assertEqual(len(client.chats[107]), 2)
            self.assertEqual(post("confirm", token=preview["token"])["state"], "sent")
            self.assertFalse(list(self.folder.iterdir()))

    def test_selection(self):
        store = Store(self.path / "profile", 42, Plan.load("pilot.toml"))
        api = Files(store.root)
        with picker(api, store, 106, [4, 6, 8], self.cert, self.key) as d:

            def post(payload):
                return self.request(
                    d.origin + "/select",
                    "POST",
                    {"Authorization": "Bearer " + d.access, "Origin": d.origin},
                    json.dumps(payload),
                )

            self.assertIn("Spydor", self.request(d.origin + "/").read().decode())
            self.assertIn("downloadFile", self.request(d.origin + "/download.js").read().decode())
            self.assertEqual(json.load(post({"action": "list"}))["ids"], [4, 6, 8])
            for ids in ([], [1], [True], [4, 7], [8]):
                self.assertEqual(post({"ids": ids, "format": "media"}).status, 400)
            result = json.load(post({"ids": [4], "format": "media"}))
            self.assertTrue(result["file"]["file_name"].endswith(".pdf"))
            self.assertEqual(self.request(result["file"]["url"]).read(), bytes([4]) * 64)
            result = json.load(post({"ids": [6, 4, 8], "format": "both"}))
            self.assertEqual(result["missing"], 1)
            with ZipFile(io.BytesIO(self.request(result["file"]["url"]).read())) as z:
                self.assertEqual(z.read("media/6.webm"), bytes([6]) * 64)
                self.assertIn('id="msg-4"', z.read("part-00001.html").decode())
        self.assertFalse(d.folder.exists())
        self.assertFalse(d.tickets)
        self.assertIsNone(store.history_job())
        self.assertEqual(store.status()["used"], 0)

    def test_ticket(self):
        file = self.folder / "record.zip"
        file.write_bytes(b"record")
        with serve(self.d, self.cert, self.key, lambda p: file):
            with self.assertRaises(PermissionError):
                self.d.issue(43, file)
            with self.assertRaises(PermissionError):
                self.d.issue(42, self.key)
            select = self.d.origin + "/select"
            self.assertEqual(self.request(select, "POST", body=b"{}").status, 403)
            self.assertEqual(
                self.request(
                    select, "POST", {"Authorization": "Bearer " + self.d.access}, b"{}"
                ).status,
                200,
            )
            url = self.d.issue(42, file)["url"]
            self.assertEqual(self.request(url + "a").status, 404)
            self.assertEqual(self.request(url, headers={"Range": "bytes=10-"}).status, 416)
            self.assertEqual(self.request(url, headers={"Range": "bytes=1-3"}).read(), b"eco")
            with patch(
                "archive_pilot.download.time.monotonic", return_value=time.monotonic() + 1200
            ):
                self.assertEqual(self.request(url).status, 404)
            file.write_bytes(b"modified")
            self.assertEqual(self.request(url).status, 404)

    @unittest.skipUnless(os.getenv("SPYDOR_LARGE") == "1", "Большой локальный прогон по запросу")
    def test_beta_large(self):
        portal = build(self.path, 2)
        self.addCleanup(portal.close)
        api, store = portal.profiles[107]
        src = api.chats[107][2]["content"]["photo"]["sizes"][0]["photo"]
        original = api.call

        async def generate(method, **kw):
            if method != "downloadFile":
                return await original(method, **kw)
            file = store.root / "cache" / "demo-1.jpg"
            file.parent.mkdir(exist_ok=True)
            with file.open("xb") as out:
                for _ in range(kw["limit"] // 1_000_000):
                    block = os.urandom(1_000_000)
                    expected.update(block)
                    out.write(block)
            return dict(id=1, local=dict(path=str(file), is_downloading_completed=True))

        api.call = generate
        with serve(self.d, self.cert, self.key, portal=portal) as d:
            headers = {"Origin": d.origin}
            result = self.request(
                d.origin + "/session", "POST", headers, json.dumps({"initData": init(107)})
            )
            headers["Cookie"] = result.getheader("Set-Cookie").split(";")[0]

            def post(action, **kw):
                response = self.request(
                    d.origin + "/select",
                    "POST",
                    headers,
                    json.dumps(dict(action=action, chat=107, **kw)),
                )
                self.assertEqual(response.status, 200)
                return json.load(response)

            post("open")
            for mb in (60, 150, 500):
                size = src["size"] = mb * 1_000_000
                self.assertGreater(shutil.disk_usage(self.folder).free, 2 * size + 3260000000)
                expected = hashlib.sha256()
                start = time.monotonic()
                url = post("export", ids=[2], format="media")["file"]["url"]
                data = hashlib.sha256()
                received = 0
                for stop in (1234567, size // 2 + 9, size):
                    extra = {"Range": f"bytes={received}-"} if received else {}
                    with self.request(url, headers=headers | extra) as res:
                        self.assertEqual(res.status, 206 if received else 200)
                        while received < stop:
                            chunk = res.read(min(262144, stop - received))
                            self.assertTrue(chunk)
                            data.update(chunk)
                            received += len(chunk)
                self.assertEqual(data.digest(), expected.digest())
                self.assertEqual(received, size)
                self.assertEqual(store.status()["used"], 0)
                print(
                    f"Beta HTTPS: {mb} MB, two reconnects, verified in {time.monotonic() - start:.2f}s"
                )
            post("logout")
            portal.sweep()
            self.assertFalse(list(portal.root.rglob("*.jpg")))

    @unittest.skipUnless(os.getenv("SPYDOR_LARGE") == "1", "Большой локальный прогон по запросу")
    def test_real_sizes(self):
        class Large(Files):
            async def call(self, method, **params):
                if method == "downloadFile":
                    path = self.cache / "1"
                    with path.open("xb") as out:
                        for _ in range(params["limit"] // 1_000_000):
                            block = os.urandom(1_000_000)
                            self.expected.update(block)
                            out.write(block)
                    return dict(id=1, local=dict(path=str(path), is_downloading_completed=True))
                return await super().call(method, **params)

        store = Store(self.path / "profile", 42, Plan.load("pilot.toml"))
        api = Large(store.root)
        for mb in (60, 150, 500):
            with self.subTest(mb=mb), picker(api, store, 106, [1], self.cert, self.key) as d:
                size = mb * 10**6
                self.assertGreater(shutil.disk_usage(self.folder).free, 2 * size + 3260000000)
                api.messages[1]["content"]["video"]["video"]["size"] = size
                expected = api.expected = hashlib.sha256()
                tracemalloc.start()
                start = time.monotonic()
                r = self.request(
                    d.origin + "/select",
                    "POST",
                    {"Authorization": "Bearer " + d.access},
                    b'{"ids":[1],"format":"media"}',
                )
                self.assertEqual(r.status, 200)
                url = json.load(r)["file"]["url"]
                self.assertFalse(list(api.cache.iterdir()))
                head = self.request(url, "HEAD")
                self.assertEqual(int(head.getheader("Content-Length")), size)
                self.assertEqual(
                    head.getheader("Access-Control-Allow-Origin"), "https://web.telegram.org"
                )
                self.assertIn("attachment", head.getheader("Content-Disposition"))
                digest = hashlib.sha256()
                res = self.request(url)
                self.assertEqual(res.status, 200)
                received = 0
                for boundary in [1_234_567, size // 2 + 9]:
                    while received < boundary:
                        part = res.read(min(262144, boundary - received))
                        self.assertTrue(part)
                        digest.update(part)
                        received += len(part)
                    res.close()
                    res = self.request(
                        url,
                        headers={"Range": f"bytes={received}-", "If-Range": head.getheader("ETag")},
                    )
                    self.assertEqual(res.status, 206)
                    self.assertEqual(
                        res.getheader("Content-Range"), f"bytes {received}-{size - 1}/{size}"
                    )
                while part := res.read(262144):
                    digest.update(part)
                    received += len(part)
                peak = tracemalloc.get_traced_memory()[1]
                tracemalloc.stop()
                self.assertEqual(received, size)
                self.assertEqual(expected.digest(), digest.digest())
                self.assertLess(peak, 16 * 1024 * 1024)
                print(
                    f"{mb} MB, 2 resumes, SHA-256 OK, {time.monotonic() - start:.2f}s, peak Python {peak} bytes"
                )
            self.assertFalse(d.folder.exists())
            self.assertEqual(store.status()["used"], 0)
