"""TDLib JSON, один приёмник на процесс. Нет передачи сессии сторонним службам."""

import asyncio
import base64
import json
import os
import re
import sys
import threading
import time
from collections import deque
from getpass import getpass
from pathlib import Path


class TelegramError(RuntimeError):
    def __init__(self, result):
        self.code = result.get("code")
        wait = re.search(r"(?:retry after |FLOOD_WAIT_)(\d+)", result.get("message", ""), re.I)
        self.delay = int(wait[1]) if wait else None
        super().__init__(f"TDLib {self.code}" + (f", ждать {self.delay} с" if wait else ""))


class Native:
    # При Ctrl+C предыдущий вызов в рабочем потоке может ещё ждать ответа.
    _receiver = threading.Lock()
    _mailboxes = {}

    def __init__(self):
        import tdjson

        self.lib = tdjson
        tdjson.td_execute(
            json.dumps({"@type": "setLogVerbosityLevel", "new_verbosity_level": 0}).encode()
        )
        with self._receiver:
            self.id = tdjson.td_create_client_id()
            self._mailboxes[self.id] = deque()

    def send(self, data):
        self.lib.td_send(self.id, json.dumps(data).encode())

    def receive(self, timeout=0.2):
        with self._receiver:
            inbox = self._mailboxes[self.id]
            if inbox:
                return inbox.popleft()
            raw = self.lib.td_receive(timeout)
            if raw:
                obj = json.loads(raw)
                dest = obj.get("@client_id")
                if dest == self.id:
                    return obj
                if dest in self._mailboxes:
                    other = self._mailboxes[dest]
                    if len(other) >= 512:
                        raise RuntimeError(
                            "Переполнение очереди обновлений. Нужна повторная сверка"
                        )
                    other.append(obj)

    def release(self):
        with self._receiver:
            self._mailboxes.pop(self.id, None)


def parameters(root: Path, *, api_id=None, api_hash=None, password=None):
    if api_id is None:
        api_id = int(os.environ.get("PILOT_API_ID", "0"))
    if api_hash is None:
        api_hash = os.environ.get("PILOT_API_HASH")
    if api_id <= 0 or not api_hash:
        raise ValueError("Задайте PILOT_API_ID и PILOT_API_HASH в локальном окружении")
    if password is None:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise RuntimeError("Для входа используйте личный интерактивный терминал")
        password = getpass("Отдельный ключ локальной базы TDLib (сохраните у себя): ")
    if len(password) < 16:
        raise ValueError("Нужен отдельный случайный ключ длиной от 16 символов")
    return dict(
        api_id=api_id,
        api_hash=api_hash,
        database_directory=str(root / "td"),
        files_directory=str(root / "cache"),
        database_encryption_key=base64.b64encode(password.encode()).decode(),
        use_message_database=False,
        use_chat_info_database=False,
        use_file_database=False,
        use_secret_chats=False,
        use_test_dc=False,
        system_language_code="ru",
        device_model="Archive pilot CLI",
        application_version="0.1",
    )


def display_qr(link):
    import qrcode

    if not link.startswith("tg://login?token="):
        raise ValueError("Неизвестная ссылка авторизации")
    qr = qrcode.QRCode(border=4)
    qr.add_data(link)
    print("Подтвердите на своём устройстве в Telegram → Устройства. Не делитесь QR.")
    qr.print_ascii(tty=False, invert=True)


class Client:
    def __init__(self, wire):
        self.wire = wire
        self.number = 0
        self.pending = None
        self.catalog = {}
        self.supergroup_chats = {}
        self.basic_group_chats = {}
        self.denied_chats = set()
        self.handler = None
        self.state = {}
        self.state_no = 0
        self.closed = False
        self.ready = False
        self.cooldown = 0

    async def poll(self, *, immediate=False):
        obj = (
            await asyncio.to_thread(self.wire.receive, 0.0)
            if immediate
            else await asyncio.to_thread(self.wire.receive)
        )
        if not obj:
            return
        kind = obj["@type"]
        if "@extra" in obj:
            return obj
        if kind == "updateAuthorizationState":
            self.state = obj["authorization_state"]
            self.state_no += 1
            self.closed = self.state["@type"] == "authorizationStateClosed"
            if self.closed and isinstance(self.wire, Native):
                self.wire.release()
            if self.ready and self.state["@type"] != "authorizationStateReady":
                self.ready = False
                raise RuntimeError("Сессия отозвана или закрыта")
        elif kind == "updateNewChat":
            c = obj["chat"]
            # Не держать последние сообщения и черновики каталога.
            self.catalog[c["id"]] = {
                k: c.get(k) for k in ("id", "title", "type", "has_protected_content")
            }
        elif kind == "updateChatHasProtectedContent":
            if obj["chat_id"] in self.catalog:
                self.catalog[obj["chat_id"]]["has_protected_content"] = obj["has_protected_content"]
        if self.handler:
            await self.handler(obj)

    async def call(self, method, **values):
        if self.pending:
            raise RuntimeError("Запросы этого клиента должны выполняться последовательно")
        while time.monotonic() < self.cooldown:
            await self.poll()
        self.number += 1
        self.pending = str(self.number)
        try:
            self.wire.send({"@type": method, "@extra": self.pending, **values})
            deadline = time.monotonic() + (1800 if method == "downloadFile" else 45)
            while time.monotonic() < deadline:
                result = await self.poll()
                if result and result.get("@extra") == self.pending:
                    if result["@type"] != "error":
                        return result
                    error = TelegramError(result)
                    if error.code == 429 or error.delay:
                        self.cooldown = time.monotonic() + (error.delay or 60)
                    raise error
            raise TimeoutError("Нет ответа TDLib")
        finally:
            self.pending = None

    async def login(self, settings, owner, show_qr=display_qr, secret=getpass, *, interactive=True):
        await self.call("getOption", name="version")
        handled = 0
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            if handled == self.state_no:
                await self.poll()
                continue
            handled = self.state_no
            state = self.state["@type"]
            if not interactive and state in {
                "authorizationStateWaitPhoneNumber",
                "authorizationStateWaitOtherDeviceConfirmation",
                "authorizationStateWaitPassword",
                "authorizationStateWaitCode",
            }:
                raise PermissionError("Требуется вход в личном терминале")
            if state == "authorizationStateWaitTdlibParameters":
                await self.call("setTdlibParameters", **settings)
            elif state == "authorizationStateWaitPhoneNumber":
                await self.call("requestQrCodeAuthentication", other_user_ids=[])
            elif state == "authorizationStateWaitOtherDeviceConfirmation":
                show_qr(self.state["link"])
            elif state == "authorizationStateWaitPassword":
                await self.call(
                    "checkAuthenticationPassword",
                    password=secret("2FA Telegram (только локальный ввод): "),
                )
            elif state == "authorizationStateWaitCode":
                await self.call("checkAuthenticationCode", code=secret("Код в локальном клиенте: "))
            elif state == "authorizationStateReady":
                user = await self.call("getMe")
                if user["id"] != owner:
                    await self.close(logout=True)
                    raise PermissionError("Подключён другой аккаунт. Вход отменён")
                self.ready = True
                return
            else:
                raise RuntimeError(f"Требуется другой шаг входа: {state}")
        raise TimeoutError("Время входа истекло")

    async def dialogs(self):
        seen = set()
        for kind in ("chatListMain", "chatListArchive"):
            listing = {"@type": kind}
            limit = 100
            while True:
                try:
                    await self.call("loadChats", chat_list=listing, limit=100)
                except TelegramError as error:
                    if error.code != 404:
                        raise
                    break
                limit += 100
            result = await self.call("getChats", chat_list=listing, limit=limit)
            for cid in result["chat_ids"]:
                if cid not in seen:
                    seen.add(cid)
                    yield self.catalog.get(cid) or await self.call("getChat", chat_id=cid)

    async def close(self, logout=False):
        self.handler = None
        self.ready = False
        if self.closed:
            return
        self.wire.send({"@type": "logOut" if logout else "close"})
        deadline = time.monotonic() + 20
        while not self.closed and time.monotonic() < deadline:
            result = await self.poll()
            if result and result["@type"] == "error":
                raise TelegramError(result)
        if not self.closed:
            raise TimeoutError("Закрытие сессии не подтверждено TDLib")
