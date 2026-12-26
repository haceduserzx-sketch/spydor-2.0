import unittest

from archive_pilot.td import Client, TelegramError


class Wire:
    def __init__(self, uid=42):
        self.uid = uid
        self.queue = []
        self.methods = []

    def send(self, obj):
        method = obj["@type"]
        self.methods.append(method)
        transition = {
            "getOption": "WaitTdlibParameters",
            "setTdlibParameters": "WaitPhoneNumber",
            "requestQrCodeAuthentication": "WaitOtherDeviceConfirmation",
            "logOut": "Closed",
            "close": "Closed",
        }
        if method in transition:
            self.state(transition[method])
        if method == "checkAuthenticationPassword":
            self.state("Ready")
        if "@extra" in obj:
            data = {"@type": "ok", "id": self.uid, "chat_ids": [5]}
            if method == "loadChats":
                data = {"@type": "error", "code": 404}
            self.queue.append({**data, "@extra": obj["@extra"]})

    def state(self, kind):
        self.queue.append(
            {
                "@type": "updateAuthorizationState",
                "authorization_state": {"@type": "authorizationState" + kind, "link": "test"},
            }
        )

    def receive(self):
        return self.queue.pop(0)


class Auth(unittest.IsolatedAsyncioTestCase):
    async def test_auth_dialogs_and_close(self):
        api = Client(Wire())
        shown = []

        def scan(link):
            shown.append(link)
            api.wire.state("WaitPassword")

        await api.login({}, 42, scan, lambda _: "test")
        self.assertEqual(shown, ["test"])
        self.assertTrue(api.ready)
        self.assertEqual(len([d async for d in api.dialogs()]), 1)
        await api.close()
        self.assertTrue(api.closed)

    async def test_mismatch(self):
        api = Client(Wire())
        with self.assertRaises(PermissionError):
            await api.login({}, 41, lambda _: api.wire.state("Ready"))
        self.assertIn("logOut", api.wire.methods)

    def test_rate_limit(self):
        error = TelegramError({"code": 429, "message": "Too Many Requests: retry after 31"})
        self.assertEqual(error.delay, 31)
