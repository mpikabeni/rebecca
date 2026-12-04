"""Envoi d'un fichier/vidéo FOURNI par le propriétaire d'une chaîne : renommage, miniature, légende, conversion MP4.

Sources possibles : un fichier reçu sur Telegram, ou un lien direct HTTPS d'un domaine autorisé
(contenus libres de droits, voir linkfetch.py). Aucun torrent / magnet n'est géré.
"""
from __future__ import annotations

import asyncio
import html
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass, field

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import BufferedInputFile, FSInputFile, Message

from app.constants import DEFAULT_NAME_TEMPLATE
from app.database.models import Channel
from app.services import linkfetch, transcode
from app.services.naming import render_template, safe_filename

logger = logging.getLogger(__name__)

CLOUD_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # limite de téléchargement des bots avec l'API Telegram officielle
CLOUD_UPLOAD_LIMIT = 50 * 1024 * 1024    # limite d'envoi avec l'API Telegram officielle
MAX_UPLOAD = 2000 * 1024 * 1024          # limite d'envoi avec un serveur Bot API local
_MIME_EXT = {
    "video/mp4": ".mp4", "video/x-matroska": ".mkv", "video/webm": ".webm",
    "video/quicktime": ".mov", "application/zip": ".zip", "application/x-rar-compressed": ".rar",
}


class SendError(Exception):
    """Envoi impossible ; le message est destiné à l'utilisateur."""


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
    url: str | None = None  # source = lien direct (domaine autorisé) au lieu d'un fichier Telegram

    @property
    def ext(self) -> str:
        if self.name:
            ext = os.path.splitext(self.name)[1]
            if ext:
                return ext.lower()
        if self.mime in _MIME_EXT:
            return _MIME_EXT[self.mime]
        return ".mp4" if self.kind == "video" else ""


@dataclass
class SendResult:
    message: Message
    filename: str
    customized: bool
    converted: bool = False
    notes: list[str] = field(default_factory=list)


def can_customize(info: FileInfo, local_api: bool) -> bool:
    """Renommage + miniature possibles ? (re-téléversement requis : ≤ 20 Mo, sauf serveur Bot API local / lien)."""
    return bool(info.url) or local_api or not info.size or info.size <= CLOUD_DOWNLOAD_LIMIT


def _mktemp(suffix: str) -> str:
    fd, path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    return path


async def send_file(
    bot: Bot, channel: Channel, info: FileInfo, ctx: dict[str, str], *, local_api: bool = False,
    convert_timeout: float = 5400, domains: tuple[str, ...] = (),
) -> SendResult:
    """Envoie le fichier dans la chaîne / le groupe. Lève SendError avec un message lisible."""
    label = render_template(channel.name_template or DEFAULT_NAME_TEMPLATE, ctx)
    base_name = safe_filename(label) or "fichier"
    caption = f"<b>{html.escape(label)}</b>"
    upload_limit = MAX_UPLOAD if local_api else CLOUD_UPLOAD_LIMIT
    notes: list[str] = []
    tmp_files: list[str] = []
    local_path: str | None = None
    converted = False
    ext = info.ext
    duration, width, height = info.duration, info.width, info.height
    thumb_bytes = channel.thumbnail
    media: FSInputFile | str = info.file_id
    try:
        # 1) Récupération du fichier à re-téléverser
        if info.url:
            local_path = _mktemp(ext or ".mp4")
            tmp_files.append(local_path)
            try:
                await linkfetch.download(info.url, local_path, domains=domains, max_bytes=upload_limit)
            except linkfetch.LinkError as exc:
                raise SendError(str(exc)) from exc
        elif can_customize(info, local_api):
            ok = True
            if info.size and info.size > MAX_UPLOAD:
                logger.warning("Fichier > 2 Go : envoi tel quel (%s octets)", info.size)
                ok = False
            elif info.size and shutil.disk_usage(tempfile.gettempdir()).free < info.size * 1.2:
                logger.error("Espace disque insuffisant pour re-téléverser %s octets : envoi tel quel", info.size)
                ok = False
            if ok:
                path = _mktemp(ext)
                tmp_files.append(path)
                try:
                    await bot.download(info.file_id, destination=path, timeout=3600)
                    local_path = path
                except TelegramBadRequest as exc:
                    if "too big" not in str(exc).lower():
                        raise
                    logger.warning("Fichier trop gros pour être re-téléversé, envoi tel quel : %s", exc)

        # 2) Conversion MP4 (option de la chaîne)
        if local_path and channel.convert_mp4:
            if not transcode.available():
                notes.append("FFmpeg n'est pas installé sur le serveur : conversion MP4 ignorée.")
            else:
                out = _mktemp(".mp4")
                tmp_files.append(out)
                try:
                    await transcode.to_mp4(local_path, out, timeout=convert_timeout)
                except transcode.TranscodeError as exc:
                    raise SendError(f"Conversion MP4 échouée : {exc}") from exc
                local_path, ext, converted = out, ".mp4", True
                meta = await transcode.probe(out)
                duration, width, height = meta.duration, meta.width, meta.height
                if not thumb_bytes:
                    thumb_bytes = await transcode.make_thumbnail(out)

        # 3) Contrôle de taille puis préparation du média
        filename = base_name + ext
        if local_path:
            size = os.path.getsize(local_path)
            if size > upload_limit:
                hint = "" if local_api else " Avec l'API Telegram officielle la limite est de 50 Mo : utilise un serveur Bot API local (README)."
                raise SendError(f"Fichier trop gros pour Telegram ({size // 1048576} Mo, limite {upload_limit // 1048576} Mo).{hint}")
            media = FSInputFile(local_path, filename=filename)
        thumb_ok = bool(local_path and thumb_bytes)

        # 4) Envoi
        for _attempt in range(3):
            thumb = BufferedInputFile(thumb_bytes, filename="thumbnail.jpg") if thumb_ok else None
            try:
                if channel.send_mode == "video":
                    message = await bot.send_video(
                        channel.chat_id, media, caption=caption, thumbnail=thumb, supports_streaming=True,
                        duration=duration, width=width, height=height,
                    )
                else:
                    message = await bot.send_document(channel.chat_id, media, caption=caption, thumbnail=thumb)
                return SendResult(message, filename, bool(local_path), converted, notes)
            except TelegramRetryAfter as exc:
                logger.warning("Limite Telegram, pause de %ss", exc.retry_after)
                await asyncio.sleep(exc.retry_after + 1)
        raise SendError("Envoi abandonné : limite de débit Telegram.")
    finally:
        for path in tmp_files:
            if os.path.exists(path):
                os.remove(path)
