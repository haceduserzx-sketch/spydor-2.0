"""Ограниченные по времени превью. Не затрагивают исходный файл."""

import gzip
import json
import subprocess
import sys
from pathlib import Path


def voice_recording(path, plan):
    """Запись WebView (WebM/MP4) в голосовое Ogg Opus. Исходник принадлежит текущей загрузке."""
    import imageio_ffmpeg

    fmt = {".webm": "webm", ".m4a": "mov", ".mp4": "mov"}.get(path.suffix)
    if not fmt or not 0 < path.stat().st_size <= 12_000_000:
        raise ValueError("Недопустимый формат или размер записи")
    plan.space(path.parent, 4_000_000)
    result = path.with_suffix(".ogg")
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "1",
        "-protocol_whitelist",
        "file",
        "-f",
        fmt,
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "48000",
        "-c:a",
        "libopus",
        "-b:a",
        "48k",
        "-threads",
        "1",
        "-fs",
        "3000000",
        "-n",
        str(result),
    ]
    try:
        subprocess.run(
            cmd,
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if not 100 < result.stat().st_size < 3_000_000:
            raise ValueError("Пустая или слишком длинная запись")
        path.unlink()
        return result
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result.unlink(missing_ok=True)
        raise ValueError("Запись недоступна для преобразования") from exc


def convert(path, plan):
    path = Path(path)
    if path.suffix not in (".ogg", ".opus", ".oga", ".tgs"):
        return path
    plan.space(path.parent, 40_000_000)
    sticker = path.suffix == ".tgs"
    out = path.with_suffix(".gif" if sticker else ".m4a")
    if out.exists():
        return out
    if sticker:
        cmd = [sys.executable, "-m", "archive_pilot.convert", str(path), str(out)]
    else:
        import imageio_ffmpeg

        cmd = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-v",
            "error",
            "-threads",
            "1",
            "-protocol_whitelist",
            "file",
            "-f",
            "ogg",
            "-i",
            str(path),
            "-vn",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-threads",
            "1",
            "-fs",
            "30000000",
            "-n",
            str(out),
        ]
    try:
        subprocess.run(
            cmd,
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if not out.exists() or not 0 < out.stat().st_size < 30_000_000:
            raise ValueError
        return out
    except (OSError, ValueError, subprocess.SubprocessError):
        out.unlink(missing_ok=True)
        return path


def gif(source, target):
    from rlottie_python import LottieAnimation

    with gzip.open(source, "rb") as inp:
        buf = inp.read(1_048_577)
    if len(buf) > 1_048_576:
        raise ValueError
    obj = json.loads(buf)
    if not (
        1 <= obj["w"] <= 1024
        and 1 <= obj["h"] <= 1024
        and 1 <= obj["fr"] <= 120
        and 0 < obj["op"] - obj["ip"] <= 360
    ):
        raise ValueError
    if any("p" in asset or "u" in asset for asset in obj.get("assets", [])):
        raise ValueError
    anim = LottieAnimation.from_data(buf.decode())
    count = anim.lottie_animation_get_totalframe()
    if not 0 < count <= 360:
        raise ValueError
    step = max(1, (count + 47) // 48)
    frames = [anim.render_pillow_frame(i, width=192, height=192) for i in range(0, count, step)]
    frames[0].save(
        target,
        save_all=True,
        append_images=frames[1:],
        loop=0,
        duration=max(20, round(1000 * step / obj["fr"])),
    )


if __name__ == "__main__":
    gif(*sys.argv[1:])
