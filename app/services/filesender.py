"""Envoi d'un fichier/vidéo FOURNI par le propriétaire d'une chaîne : renommage, miniature, légende.

Le bot ne télécharge rien depuis Internet : il récupère uniquement le fichier que l'utilisateur
vient de lui envoyer sur Telegram, puis le republie dans sa chaîne avec le nom et la miniature choisis.
"""
from __future__ import annotations

import asyncio
import html
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import BufferedInputFile, FSInputFile, Message

from app.constants import DEFAULT_NAME_TEMPLATE
from app.database.models import Channel
from app.services.naming import render_template, safe_filename

logger = logging.getLogger(__name__)

CLOUD_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # limite des bots avec l'API Telegram officielle
MAX_UPLOAD = 2000 * 1024 * 1024          # limite d'envoi Telegram avec un serveur Bot API local
_MIME_EXT = {
    "video/mp4": ".mp4", "video/x-matroska": ".mkv", "video/webm": ".webm",
    "video/quicktime": ".mov", "application/zip": ".zip", "application/x-rar-compressed": ".rar",
}


@dataclass
class FileInfo:
    file_id: str
    kind: str  # video | document (type du fichier reçu)
    size: int | None = None
    name: str | None = None
    mime: str | None = None
    duration: int | None = None
    width: int | None = None
    height: int | None = None

    @property
    def ext(self) -> str:
        if self.name:
            ext = os.path.splitext(self.name)[1]
            if ext:
                return ext.lower()
        if self.mime in _MIME_EXT:
            return _MIME_EXT[self.mime]
        return ".mp4" if self.kind == "video" else ""


def can_customize(info: FileInfo, local_api: bool) -> bool:
    """Renommage + miniature possibles ? (re-téléversement requis : ≤ 20 Mo, sauf serveur Bot API local)."""
    return local_api or not info.size or info.size <= CLOUD_DOWNLOAD_LIMIT


async def send_file(
    bot: Bot, channel: Channel, info: FileInfo, ctx: dict[str, str], *, local_api: bool = False
) -> list[tuple[Message, str, bool]]:
    """Envoie en vidéo, document ou les deux ; retourne les messages publiés."""
    label = render_template(channel.name_template or DEFAULT_NAME_TEMPLATE, ctx)
    filename = (safe_filename(label) or "fichier") + info.ext
    caption = f"<b>{html.escape(label)}</b>"
    customized = can_customize(info, local_api)
    tmp_path: str | None = None
    media: FSInputFile | str = info.file_id
    if customized and info.size:
        if info.size > MAX_UPLOAD:
            logger.warning("Fichier > 2 Go : envoi tel quel (%s octets)", info.size)
            customized = False
        elif shutil.disk_usage(tempfile.gettempdir()).free < info.size * 1.2:
            logger.error("Espace disque insuffisant pour re-téléverser %s octets : envoi tel quel", info.size)
            customized = False
    try:
        if customized:
            try:
                fd, tmp_path = tempfile.mkstemp(suffix=info.ext)
                os.close(fd)
                await bot.download(info.file_id, destination=tmp_path, timeout=3600)
                media = FSInputFile(tmp_path, filename=filename)
            except TelegramBadRequest as exc:
                if "too big" not in str(exc).lower():
                    raise
                logger.warning("Fichier trop gros pour être re-téléversé, envoi tel quel : %s", exc)
                customized, media = False, info.file_id

        modes = ("video", "document") if channel.send_mode == "both" else (channel.send_mode,)
        sent: list[tuple[Message, str, bool]] = []
        for mode in modes:
            for _attempt in range(3):
                thumb = BufferedInputFile(channel.thumbnail, filename="thumbnail.jpg") if (customized and channel.thumbnail) else None
                current_media = FSInputFile(tmp_path, filename=filename) if tmp_path else media
                try:
                    if mode == "video":
                        message = await bot.send_video(
                            channel.chat_id, current_media, caption=caption, thumbnail=thumb, supports_streaming=True,
                            duration=info.duration, width=info.width, height=info.height,
                        )
                    else:
                        message = await bot.send_document(channel.chat_id, current_media, caption=caption, thumbnail=thumb)
                    sent.append((message, filename, customized))
                    break
                except TelegramRetryAfter as exc:
                    logger.warning("Limite Telegram, pause de %ss", exc.retry_after)
                    await asyncio.sleep(exc.retry_after + 1)
            else:
                raise RuntimeError("Envoi abandonné : limite de débit Telegram.")
        return sent
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
