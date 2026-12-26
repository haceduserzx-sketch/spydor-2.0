import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from archive_pilot.config import Plan
from archive_pilot.demo import Fixture
from archive_pilot.diagnostics import compare, diagnose
from archive_pilot.export import one_off
from archive_pilot.storage import Directory
from archive_pilot.store import Store


class Own(Fixture):
    async def call(self, method, **kw):
        if method == "getMe":
            return {"id": self.cid}
        return await super().call(method, **kw)


class Diagnostics(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.store = Store(self.base / "demo", 0, Plan.load("pilot.toml"))

    async def test_synthetic(self):
        report = await diagnose(self.store)
        self.assertEqual(report["rendered"], 2)
        self.assertTrue(all(report.values()))
        self.assertNotIn("кавычек", str(report))
        source = Fixture(106).data[0][0]
        bad = compare(
            [source], ['<div class="msg-row out" id="msg-2"><div class="text">x</div></div>']
        )
        self.assertTrue(bad["order_matches"])
        self.assertFalse(bad["text_matches"])
        self.assertFalse(bad["search_matches"])
        self.assertFalse(list(self.store.root.rglob("*.zip")))

    async def test_only_own_with_consent(self):
        store = Store(self.base / "own", 42, self.store.plan)
        api = Own(42)
        msg = api.data[0][0]
        msg["sender_id"]["user_id"] = 42
        for client, mid, consent in [(Own(10), 2, True), (api, 2, False), (api, 1, True)]:
            with self.assertRaises(PermissionError):
                await diagnose(store, client, mid, consent)
        report = await diagnose(store, api, 2, True)
        self.assertTrue(report["text_matches"])
        self.assertNotIn("выгрузка", str(report))
        msg["forward_info"] = {"test": True}
        with self.assertRaises(PermissionError):
            await diagnose(store, api, 2, True)

    @unittest.skipUnless(os.environ.get("SPYDOR_CHROME"), "Отдельный тест в Chromium")
    async def test_browser(self):
        # Только синтетический HTML. Отдельный чистый временный профиль браузера.
        dest = Directory(self.base / "out", self.store.plan)
        result = await one_off(Fixture(106), self.store, dest, 106)
        with ZipFile(dest.path(result["name"])) as z:
            page = z.read("part-00001.html").decode()
        driver = """<script>
        const el=id=>document.getElementById(id);
        const bg=()=>getComputedStyle(document.querySelector('.wallpaper')).backgroundImage;
        const before=bg();
        el('themeToggle').click();
        const theme=before.includes('data:image/jpeg') && bg()!==before;
        el('searchToggle').click();
        el('search').value='ОТДЕЛЬНАЯ';
        el('search').dispatchEvent(new Event('input'));
        const shown=id=>getComputedStyle(el('msg-'+id)).display!=='none';
        const found=el('searchCount').textContent==='1' && shown(2) && !shown(1);
        el('searchToggle').click();
        if(theme && found && shown(1) && shown(2)) document.body.dataset.passed='yes';
        </script>"""
        path = self.base / "synthetic.html"
        path.write_text(page.replace("</body>", driver + "</body>"), encoding="utf-8")
        browser = subprocess.run(
            [
                os.environ["SPYDOR_CHROME"],
                "--headless",
                "--disable-background-networking",
                "--disable-extensions",
                "--no-first-run",
                "--user-data-dir=" + str(self.base / "browser"),
                "--dump-dom",
                path.as_uri(),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        self.assertTrue(b'data-passed="yes"' in browser.stdout)
