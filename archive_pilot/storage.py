"""Хранилище готовых файлов. Квитанция основана на прочитанных обратно байтах."""

import os
import re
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
