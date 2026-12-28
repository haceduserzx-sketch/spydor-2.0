"""Закрытый стенд. Секреты не передаются в аргументах командной строки и отчётах."""

import os
import re
import ssl
import stat
import tomllib
from dataclasses import dataclass
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit


class SetupError(ValueError):
    """Только постоянные сообщения без пользовательского ввода."""


def check_origin(value):
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        port = url.port
    except ValueError:
        raise SetupError("Некорректный адрес HTTPS") from None
    if ":" in host:
        host = f"[{host}]"
    elif not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in host.split(".")
    ):
        raise SetupError("Проверьте имя узла HTTPS")
    expected = "https://" + host + (f":{port}" if port and port != 443 else "")
    if value != expected:
        raise SetupError("Нужен точный HTTPS origin без пути и стандартного порта")


def check_tls(cert, key, *, handshake=False):
    """Проверка локального TLS между прокси и Python без сетевого подключения."""
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key, password=lambda: b"")
    if not handshake:
        return
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.load_verify_locations(cafile=cert)
    client.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    client.hostname_checks_common_name = False
    inbound, outbound = ssl.MemoryBIO(), ssl.MemoryBIO()
    proxy = client.wrap_bio(outbound, inbound, server_hostname="localhost")
    backend = server.wrap_bio(inbound, outbound, server_side=True)
    for _ in range(12):
        done = True
        for peer in (proxy, backend):
            try:
                peer.do_handshake()
            except ssl.SSLWantReadError:
                done = False
        if done:
            return
    raise SetupError("Не удалось согласовать внутреннее соединение TLS")


def _read_private_config(source):
    source = source.absolute()
    project = Path(__file__).resolve().parents[1]
    if source.resolve().is_relative_to(project) or source.is_relative_to(project):
        raise PermissionError
    if any(p.is_symlink() or p.is_junction() for p in (source, *source.parents)):
        raise PermissionError
    before = source.stat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise PermissionError
    with source.open("rb") as stream:
        # Проверяем тот дескриптор, из которого затем читается TOML.
        info = os.fstat(stream.fileno())
        if not os.path.samestat(before, info) or info.st_nlink != 1:
            raise PermissionError
        if os.name == "nt":
            from ._win_acl import private_acl

            if not private_acl(stream):
                raise PermissionError
        elif info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError
        limit = 64 * 1024
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError
        return data.decode("utf-8-sig")


def private_settings(path):
    if not path:
        return {}
    try:
        settings = tomllib.loads(_read_private_config(Path(path)))
    except PermissionError:
        raise SetupError(
            "Нужен отдельный приватный TOML вне проекта, без ссылок и доступа посторонних."
        ) from None
    except (ValueError, OSError, RecursionError):
        raise SetupError(
            "Проверьте формат TOML, размер до 64 КиБ и доступ к файлу секретов"
        ) from None
    if set(settings) - {"bot_token", "api_id", "api_hash", "db_keys"} or not isinstance(
        settings.get("db_keys", {}), dict
    ):
        raise SetupError("Проверьте имена полей файла секретов")
    return settings


@dataclass(frozen=True, repr=False)
class Credentials:
    bot_token: str
    api_id: int
    api_hash: str
    db_keys: dict[int, str]

    @classmethod
    def load(cls, owners, path=None, *, interactive=False):
        config = private_settings(path)
        keys = config.get("db_keys", {})
        token = os.environ.get("SPYDOR_BOT_TOKEN", config.get("bot_token"))
        api_id = os.environ.get("PILOT_API_ID", config.get("api_id"))
        api_hash = os.environ.get("PILOT_API_HASH", config.get("api_hash"))
        if isinstance(api_id, str) and re.fullmatch(r"[1-9][0-9]{0,9}", api_id):
            api_id = int(api_id)
        if (
            type(api_id) is not int
            or not 0 < api_id < 2**31
            or not isinstance(api_hash, str)
            or not api_hash.strip()
        ):
            raise SetupError("Проверьте API ID и API hash")
        if token is None and interactive:
            token = getpass("Токен отдельного бота закрытой Mini App: ").strip()
        if not isinstance(token, str) or not re.fullmatch(r"[1-9][0-9]*:[A-Za-z0-9_-]+", token):
            raise SetupError("Проверьте токен отдельного бота")
        passwords = {}
        for uid in owners:
            password = os.environ.get(f"SPYDOR_DB_KEY_{uid}", keys.get(str(uid)))
            if password is None and interactive:
                password = getpass(f"Ключ локальной БД TDLib профиля {uid}: ")
            if not isinstance(password, str) or len(password) < 16 or not password.strip():
                raise SetupError("Для каждого профиля нужен отдельный ключ TDLib от 16 символов")
            if password in passwords.values():
                raise SetupError("Ключи локальных баз TDLib должны различаться")
            passwords[uid] = password
        return cls(token, api_id, api_hash, passwords)

    def clear_environment(self):
        # Конвертеры и другие дочерние процессы не должны наследовать эти переменные.
        for key in list(os.environ):
            if key in {
                "SPYDOR_PRIVATE",
                "SPYDOR_BOT_TOKEN",
                "PILOT_API_ID",
                "PILOT_API_HASH",
            } or key.startswith("SPYDOR_DB_KEY_"):
                os.environ.pop(key, None)
