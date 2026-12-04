"""Conversion MP4 (FFmpeg) : remux rapide si possible, sinon ré-encodage H.264/AAC.

Une seule conversion à la fois (sémaphore) pour ne pas saturer la machine.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
from asyncio.subprocess import DEVNULL, PIPE
from dataclasses import dataclass

logger = logging.getLogger(__name__)

THUMB_MAX_BYTES = 200 * 1024
_SEM = asyncio.Semaphore(1)


class TranscodeError(RuntimeError):
    """Conversion impossible ou trop longue."""


@dataclass
class MediaInfo:
    duration: int | None = None
    width: int | None = None
    height: int | None = None
    vcodec: str | None = None
    acodec: str | None = None


def available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


async def _run(cmd: list[str], timeout: float) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(*cmd, stdin=DEVNULL, stdout=PIPE, stderr=PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise TranscodeError("délai dépassé") from exc
    return proc.returncode or 0, out, err


async def probe(path: str) -> MediaInfo:
    try:
        rc, out, _ = await _run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], 60
        )
        data = json.loads(out.decode("utf-8", "replace")) if rc == 0 else {}
    except (TranscodeError, ValueError, OSError):
        return MediaInfo()
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    try:
        duration = int(float((data.get("format") or {}).get("duration") or 0)) or None
    except ValueError:
        duration = None
    return MediaInfo(
        duration=duration, width=video.get("width"), height=video.get("height"),
        vcodec=video.get("codec_name"), acodec=audio.get("codec_name") if audio else None,
    )


async def to_mp4(src: str, dst: str, timeout: float = 5400) -> None:
    """Convertit `src` en MP4 (faststart). Lève TranscodeError en cas d'échec."""
    async with _SEM:
        info = await probe(src)
        base = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", src, "-map", "0:v:0", "-map", "0:a:0?"]
        encode = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-b:a", "160k"]
        tail = ["-movflags", "+faststart", dst]
        attempts: list[list[str]] = []
        if info.vcodec == "h264" and info.acodec in (None, "aac", "mp3"):
            attempts.append(base + ["-c", "copy"] + tail)  # remux : rapide, sans perte
        attempts.append(base + ["-map", "0:s:0?", "-c:s", "mov_text"] + encode + tail)  # avec sous-titres texte
        attempts.append(base + encode + tail)  # sans sous-titres (ex : sous-titres image)
        last_error = "erreur inconnue"
        for command in attempts:
            rc, _, err = await _run(command, timeout)
            if rc == 0 and os.path.exists(dst) and os.path.getsize(dst) > 0:
                return
            last_error = err.decode("utf-8", "replace").strip().splitlines()[-1:] and \
                err.decode("utf-8", "replace").strip().splitlines()[-1] or last_error
            logger.warning("FFmpeg a échoué (%s), essai suivant : %s", rc, last_error)
        raise TranscodeError(last_error[:200])


async def make_thumbnail(video: str, timeout: float = 120) -> bytes | None:
    """Miniature JPEG ≤ 320 px et ≤ 200 Ko prise dans la vidéo, ou None."""
    info = await probe(video)
    seek = min(30.0, (info.duration or 0) / 2)
    fd, out = tempfile.mkstemp(suffix=".jpg")
    os.close(fd)
    try:
        for quality in ("4", "10", "20"):
            try:
                rc, _, _ = await _run(
                    ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{seek:.2f}", "-i", video,
                     "-frames:v", "1", "-vf", "scale='min(320,iw)':-2", "-q:v", quality, out], timeout)
            except TranscodeError:
                return None
            if rc == 0 and os.path.exists(out):
                content = open(out, "rb").read()
                if content and len(content) <= THUMB_MAX_BYTES:
                    return content
        return None
    finally:
        if os.path.exists(out):
            os.remove(out)
