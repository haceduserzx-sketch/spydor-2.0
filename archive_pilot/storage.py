"""Хранилище готовых файлов. Квитанция основана на прочитанных обратно байтах."""

import json
import os
import re
import time
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO, ContextManager, Protocol


class Destination(Protocol):
    def writing(self, name: str, estimate: int) -> ContextManager[BinaryIO]: ...
    def reading(self, name: str) -> ContextManager[BinaryIO]: ...


class CheckedWriter:
    """Учитываем конкурентное заполнение тома во время упаковки."""

    def __init__(self, stream, plan, root):
        self.stream, self.plan, self.root = stream, plan, root
        self.remaining = 0

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def write(self, data):
        if len(data) > self.remaining:
            self.remaining = max(len(data), 1_048_576)
            self.plan.space(self.root, self.remaining)
        self.remaining -= len(data)
        return self.stream.write(data)


class Directory:
    def __init__(self, path, plan):
        self.root = Path(path).resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.plan = plan

    def path(self, name):
        if not re.fullmatch(r"(snapshot|history)-[0-9a-f]{32}\.zip", name):
            raise ValueError("Ожидается имя выгрузки без пути")
        path = self.root / name
        if path.is_symlink() or path.resolve().parent != self.root:
            raise PermissionError("Недопустимый путь")
        return path

    @contextmanager
    def writing(self, name, estimate):
        path = self.path(name)
        self.plan.space(self.root, estimate)
        tmp = path.with_suffix(".part")
        if path.exists():
            raise FileExistsError(name)
        with tmp.open("xb+") as stream:
            try:
                yield CheckedWriter(stream, self.plan, self.root)
                stream.flush()
                os.fsync(stream.fileno())
                self.plan.space(self.root)
            except BaseException:
                stream.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def reading(self, name):
        return self.path(name).open("rb")


def fingerprint(stream):
    stream.seek(0)
    digest = sha256()
    while data := stream.read(256 * 1024):
        digest.update(data)
    return digest.hexdigest(), stream.tell()


class Vault(Directory):
    """Только серверные ZIP беты. Пользовательские каталоги CLI не обслуживаются."""

    lifetime = 86400

    def __init__(self, store):
        if (
            store.vault.resolve().parent != store.root.parent.resolve()
            or store.vault.is_symlink()
            or store.vault.is_junction()
        ):
            raise PermissionError
        super().__init__(store.vault, store.plan)
        self.store = store

    @staticmethod
    def register(db, name, digest, size, scope):
        db.execute(
            """INSERT INTO deliveries(name,digest,size,scope,created)
          VALUES(?,?,?,?,?)""",
            (name, digest, size, json.dumps(sorted(set(scope))), time.time()),
        )

    @classmethod
    def entry(cls, db, name):
        row = db.execute(
            "SELECT * FROM deliveries WHERE name=? AND removed IS NULL AND revoked=0", (name,)
        ).fetchone()
        if not row or (
            row["confirmed"] is not None and row["confirmed"] + cls.lifetime <= time.time()
        ):
            raise PermissionError("Копия недоступна")
        return dict(row)

    @classmethod
    def confirm(cls, db, name, digest):
        row = cls.entry(db, name)
        if digest != row["digest"]:
            raise ValueError("Сверьте SHA-256 полученного ZIP")
        db.execute(
            "UPDATE deliveries SET confirmed=coalesce(confirmed,?) WHERE name=?",
            (time.time(), name),
        )
        return cls.entry(db, name)["confirmed"] + cls.lifetime

    def expire(self):
        with self.store.tx() as db:
            due = db.execute(
                """SELECT name,digest,size FROM deliveries
               WHERE removed IS NULL AND confirmed IS NOT NULL AND confirmed<=?""",
                (time.time() - self.lifetime,),
            ).fetchall()
            for name, digest, size in due:
                try:
                    path = self.path(name)
                    if path.exists():
                        with path.open("rb") as stream:
                            if fingerprint(stream) != (digest, size):
                                continue
                        path.unlink()
                    db.execute(
                        "UPDATE deliveries SET removed=?,scope='[]' WHERE name=?",
                        (time.time(), name),
                    )
                except (OSError, ValueError):
                    continue
