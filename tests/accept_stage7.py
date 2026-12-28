"""Воспроизводимая локальная приёмка зафиксированной версии без подключения аккаунтов."""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BASE = "a83f34b7f1142a36fb49bf1d2644e84d45a95002"
PATHS = ("archive_pilot", "tests", "pilot.toml", "roster.example.toml", "stand.example.toml")
MANUAL = ("gate", "history", "journal", "portal", "capture", "beta", "store")
WIDTHS = (320, 375, 376, 390, 393, 430)
OBSERVATIONS = {
    "admin_subject_with_developer_mode_off",
    "visible_marker_in_sqlite",
    "document_stored_as_supplied",
    "server_zip_readable_without_key",
}


def checkout_copy(temp, revision):
    tree = temp / revision
    package = temp / (revision + ".zip")
    subprocess.run(
        ["git", "archive", "--format=zip", "--output", package, revision, "--", *PATHS],
        check=True,
        cwd=ROOT,
    )
    with ZipFile(package) as source:
        source.extractall(tree)
    return tree


def verify_export(folder):
    package = folder / "Spydor-stage6.zip"
    with ZipFile(package) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if (
            archive.testzip()
            or manifest["messages"] != 6
            or manifest["missing"]
            or manifest["skipped"]
            or manifest["owner"] != 106
        ):
            raise ValueError("Повреждён тестовый ZIP или не все записи доступны")
        for path in ("part-00001.html", "avatars/107.jpg", "media/4.webp", "media/6.jpg"):
            if path not in manifest["files"]:
                raise ValueError("Утеряно тестовое вложение или HTML")
        if sorted(archive.namelist()) != sorted(["manifest.json", *manifest["files"]]):
            raise ValueError("Состав ZIP расходится с манифестом")
        for path, digest in manifest["files"].items():
            data = archive.read(path)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("Не совпала контрольная сумма")
            if data != (folder / "offline" / path).read_bytes():
                raise ValueError("Распакованный файл отличается")
    return hashlib.sha256(package.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Новый каталог результатов вне проекта")
    args = parser.parse_args()
    if not importlib.util.find_spec("cryptography"):
        parser.error("Нужны зависимости из tests/requirements-stage7.txt")
    if not shutil.which("node") or not shutil.which("git"):
        parser.error("Нужны локальные Node.js и Git")
    if args.out:
        out = args.out.resolve()
        if out.is_relative_to(ROOT):
            parser.error("Результаты должны быть вне рабочего дерева")
        out.mkdir(mode=0o700, exist_ok=False)
    else:
        out = Path(tempfile.mkdtemp(prefix="spydor7-check-"))
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    print(f"Git {head[:7]}. Результаты в {out}", flush=True)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("PILOT_", "SPYDOR_", "TELEGRAM_", "BOT_TOKEN", "TG_"))
    }
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", SPYDOR_PY=sys.executable)
    if os.environ.get("SPYDOR_CHROME"):
        env["SPYDOR_CHROME"] = os.environ["SPYDOR_CHROME"]
    summary = {"baseline": BASE, "commit": head, "engines": {}}

    def run(tree, name, cmd, allowed=(0,)):
        log = out / (name + ".log")
        print(name, flush=True)
        with log.open("xb") as stream:
            result = subprocess.run(
                cmd, cwd=tree, env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=1200
            )
        if result.returncode not in allowed:
            raise RuntimeError(f"Ошибка проверки {name}. Журнал в {log}")
        return log.read_text(encoding="utf-8", errors="replace")

    with tempfile.TemporaryDirectory(prefix="spydor7-tree-") as directory:
        temp = Path(directory)
        current = checkout_copy(temp, head)
        before = checkout_copy(temp, BASE)
        same = []
        for name in MANUAL:
            p = Path("archive_pilot", name + ".py")
            if (before / p).read_bytes() == (current / p).read_bytes():
                same.append(name)
        summary["unchanged_manual_modules"] = same
        if len(same) != len(MANUAL):
            print("Изменены ручные модули. Нужна отдельная сверка.", flush=True)
        runner = Path("tests/stage7_offline.py")
        shutil.copyfile(current / runner, before / runner)
        cmd = [sys.executable, "-B", runner]
        tests = {}
        for tree, label, options in ((before, "baseline", ["--baseline"]), (current, "local", [])):
            log = run(tree, label, cmd + options)
            cases = re.findall(r"^test_\w+ \(([\w.]+)\) \.\.\.", log, re.M)
            if (
                len(cases) < 58
                or len(set(cases)) != len(cases)
                or f"Ran {len(cases)} tests" not in log
                or "TDLib native calls: 0. Non-loopback attempts: 0." not in log
            ):
                raise ValueError("Проверьте состав и число тестов")
            tests[label] = set(cases)
            summary[label + "_passed"] = len(cases)
        if not tests["baseline"] <= tests["local"] or len(tests["local"] - tests["baseline"]) < 14:
            raise ValueError("В новом наборе отсутствуют исходные проверки")
        summary["new_tests"] = sorted(tests["local"] - tests["baseline"])
        summary["observations"] = json.loads(
            run(current, "observations", cmd + ["--observe"], (0, 2))
        )
        if set(summary["observations"]) != OBSERVATIONS or any(
            type(v) is not bool for v in summary["observations"].values()
        ):
            raise ValueError("Неполные результаты наблюдений")
        run(current, "webapp", ["node", "tests/webapp.cjs"])
        for engine in ("chromium", "webkit"):
            folder = out / engine
            log = run(current, engine, ["node", "tests/ios_visual.cjs", folder, engine])
            if not all(f"{engine}-{width} OK" in log.splitlines() for width in WIDTHS):
                raise ValueError("Не пройдены все размеры экрана")
            summary["engines"][engine] = dict(
                widths=WIDTHS,
                screenshots=len(list(folder.glob("*.png"))),
                zip_sha256=verify_export(folder),
            )
    blockers = any(summary["observations"].values())
    summary["observed_blockers"] = blockers
    (out / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("Результаты сохранены. Разрешение на развёртывание не выдаётся.")
    return 2 if blockers or len(same) != len(MANUAL) else 0


if __name__ == "__main__":
    sys.exit(main())
