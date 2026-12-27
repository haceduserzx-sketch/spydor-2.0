"""Закрытый допуск Telegram WebApp. Нет регистрации из HTTP."""

import hmac
import json
import secrets
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qsl

from .accounts import integer


@dataclass(frozen=True)
class Roster:
    admin: int
    scopes: dict
    send: bool = False
    developer_mode: bool = True
    retained_chats: dict[int, tuple[int, ...]] = field(default_factory=dict)

    @classmethod
    def read(cls, path):
        config = tomllib.loads(Path(path).read_text("utf8"))
        # У списков этапа 4 режим диагностики уже был включён и требовал согласия.
        developer = config.get("developer_mode", True)
        if type(developer) is not bool or config.get("public_access", False) is not False:
            raise ValueError("Проверьте режим разработчика. Публичный доступ запрещён")
        admin = integer(config["admin"], 1, 2**53 - 1)
        scopes = {}
        retention = {}
        for entry in config["accounts"]:
            user = integer(entry["id"], 1, 2**53 - 1)
            chats = entry["chats"]
            if (
                user in scopes
                or entry.get("diagnostic_consent") is not True
                or not isinstance(chats, list)
                or not 1 <= len(chats) <= 20
                or any(not integer(cid, -(2**53) + 1, 2**53 - 1) for cid in chats)
            ):
                raise ValueError("Проверьте ID, согласие на диагностику и список тестовых чатов")
            scopes[user] = tuple(dict.fromkeys(chats))
            retained = entry.get("retained_chats", [])
            if not isinstance(retained, list) or any(
                type(cid) is not int or cid not in scopes[user] for cid in retained
            ):
                raise ValueError(
                    "Хранение удалённых записей допускается только для выбранных чатов"
                )
            retention[user] = tuple(dict.fromkeys(retained))
        if admin not in scopes or not 1 <= len(scopes) <= 5:
            raise ValueError("Требуется один администратор в списке до пяти аккаунтов")
        if any(cid > 0 and cid not in scopes for chats in scopes.values() for cid in chats):
            raise ValueError("Личные чаты допускаются только между одобренными аккаунтами")
        if any(
            cid > 0 and user not in retention[cid]
            for user, selected in retention.items()
            for cid in selected
        ):
            raise ValueError("Для хранения удалённых записей требуется согласие обеих сторон")
        return cls(admin, scopes, config.get("allow_send") is True, developer, retention)


def verify_init(raw, bot_token, now):
    if not bot_token or not isinstance(raw, str) or not 1 <= len(raw) <= 16384:
        raise PermissionError
    pairs = parse_qsl(raw, strict_parsing=True, keep_blank_values=True, max_num_fields=40)
    fields = dict(pairs)
    if len(fields) != len(pairs) or any("\n" in k + v or "\r" in k + v for k, v in pairs):
        raise PermissionError
    received = fields.pop("hash", "")
    payload = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    key = hmac.digest(b"WebAppData", bot_token.encode(), "sha256")
    signature = hmac.digest(key, payload.encode(), "sha256").hex()
    if (
        not hmac.compare_digest(signature, received)
        or not -15 <= now - int(fields["auth_date"]) <= 300
    ):
        raise PermissionError("Откройте Mini App заново")
    user = json.loads(fields["user"])
    if not isinstance(user, dict) or user.get("is_bot"):
        raise PermissionError
    return integer(user["id"], 1, 2**53 - 1), signature


class Gate:
    def __init__(self, roster, accounts, token):
        self.roster = roster
        self.accounts = accounts
        self._token = token
        self.sessions = {}
        self.lock = threading.RLock()

    def active(self, uid):
        if type(uid) is not int or uid not in self.roster.scopes:
            raise PermissionError
        state = self.accounts[uid].state()
        if state["blocked"]:
            raise PermissionError
        return state["epoch"]

    def login(self, raw):
        uid, signature = verify_init(raw, self._token, int(time.time()))
        epoch = self.active(uid)
        self.accounts[uid].consume(signature)
        token = secrets.token_urlsafe(32)
        with self.lock:
            for key, record in list(self.sessions.items()):
                if record[0] == uid or time.monotonic() >= record[2]:
                    self.sessions.pop(key, None)
            self.sessions[token] = (uid, epoch, time.monotonic() + 1800)
        return token

    def viewer(self, token):
        with self.lock:
            session = self.sessions.get(token)
            if (
                not session
                or time.monotonic() >= session[2]
                or self.active(session[0]) != session[1]
            ):
                raise PermissionError("Сессия недоступна")
            return session[0]

    def subject(self, token, subject):
        viewer = self.viewer(token)
        if viewer != subject and (viewer != self.roster.admin or not self.roster.developer_mode):
            raise PermissionError
        return self.active(subject)
