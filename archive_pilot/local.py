"""Локальные пути и блокировка второго процесса для той же сессии."""

import os
from contextlib import contextmanager
from pathlib import Path


def home():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "archive-pilot"


def profile(owner):
    path = home() / ("demo" if owner == 0 else f"owner-{owner}")
    if path.is_symlink():
        raise PermissionError("Недопустимая ссылка на каталог профиля")
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    return path.resolve()


@contextmanager
def single_instance(root):
    with (root / "process.lock").open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as ex:
            raise RuntimeError("Для данного профиля уже запущен процесс") from ex
        yield
