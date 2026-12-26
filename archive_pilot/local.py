"""Локальные пути и блокировка второго процесса для той же сессии."""

import os
import re
import shutil
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


def home():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "archive-pilot"


@contextmanager
def scratch(root, purpose):
    with TemporaryDirectory(dir=root, prefix="spydor-" + purpose + "-") as tmp:
        (Path(tmp) / ".spydor-temporary").touch(exist_ok=False)
        yield tmp


def recover_scratch(root):
    """Только при удерживаемой блокировке текущего профиля после аварийной остановки."""
    root = Path(root).resolve()
    for child in root.glob("spydor-*-*"):
        if not re.fullmatch(
            r"spydor-(stage|delivery|diagnostic|messenger)-[a-z0-9_]{8}", child.name
        ):
            continue
        if child.is_symlink() or child.is_junction() or child.resolve().parent != root:
            continue
        marker = child / ".spydor-temporary"
        if not marker.is_symlink() and marker.is_file():
            shutil.rmtree(child)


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
