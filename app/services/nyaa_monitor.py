"""Surveillance des métadonnées Nyaa pour Tsundere-Raws uniquement.

Ce module lit le flux RSS public et signale aux administrateurs les fiches de releases.
Il ne télécharge pas de torrents, de magnet links ni de fichiers vidéo.
"""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx
from aiogram import Bot
from aiogram.types import LinkPreviewOptions
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import NyaaRelease

logger = logging.getLogger(__name__)

RSS_URL = "https://nyaa.si/"
SOURCE_MARKER = "tsundere-raws"


def _clean(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def _date(value: str | None) -> datetime:
    if value:
        try:
            parsed = parsedate_to_datetime(value)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError, OverflowError):
            pass
    return datetime.now(timezone.utc)


class NyaaTsundereMonitor:
    def __init__(self, bot: Bot, session_factory: async_sessionmaker[AsyncSession], admin_ids: tuple[int, ...]):
        self.bot = bot
        self.sf = session_factory
        self.admin_ids = admin_ids
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(25.0, connect=10.0),
            headers={"User-Agent": "AnimeAutoPublisher/1.0 (RSS metadata monitor)"},
            follow_redirects=True,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def check(self) -> int:
        """Enregistre les nouvelles fiches Tsundere-Raws et prévient les admins."""
        params = {"page": "rss", "q": "Tsundere-Raws", "c": "0_0", "f": "0"}
        response = await self._http.get(RSS_URL, params=params)
        response.raise_for_status()
        root = ET.fromstring(response.content)
        channel = root.find("channel")
        if channel is None:
            return 0

        found = 0
        async with self.sf() as session:
            result = await session.execute(select(func.count(NyaaRelease.id)))
            is_first_run = result.scalar_one() == 0

        for item in channel.findall("item"):
            title = _clean(item.findtext("title"))
            link = _clean(item.findtext("link"))
            guid = _clean(item.findtext("guid")) or link
            if not title or not link or SOURCE_MARKER not in title.lower():
                continue
            # <link> pointe vers le .torrent ; <guid> est la page de la fiche (/view/ID)
            if guid.startswith("https://") and "/download/" not in guid:
                link = guid
            elif "/download/" in link:
                link = link.replace("/download/", "/view/").removesuffix(".torrent")
            published = _date(item.findtext("pubDate"))
            description = _clean(item.findtext("description"))[:1500]
            async with self.sf() as session:
                exists = (await session.execute(select(NyaaRelease.id).where(NyaaRelease.guid == guid))).scalar_one_or_none()
                if exists:
                    continue
                await session.execute(
                    pg_insert(NyaaRelease)
                    .values(guid=guid, title=title[:500], page_url=link, published_at=published, description=description)
                    .on_conflict_do_nothing(index_elements=["guid"])
                )
                await session.commit()
            found += 1
            if is_first_run:
                continue
            message = (
                "<b>Nouvelle fiche Nyaa — Tsundere-Raws</b>\n\n"
                f"{_escape(title)}\n\n"
                f"Date RSS : {published.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n"
                f"<a href=\"{_escape(link)}\">Ouvrir la fiche Nyaa</a>\n\n"
                "<i>Notification de métadonnées uniquement : aucun torrent ni fichier vidéo n'a été téléchargé.</i>"
            )
            for admin_id in self.admin_ids:
                try:
                    await self.bot.send_message(admin_id, message, link_preview_options=LinkPreviewOptions(is_disabled=True))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Notification Nyaa impossible pour admin %s : %s", admin_id, exc)
        if is_first_run and found:
            logger.info("Initialisation du suivi Nyaa : %d fiches existantes mémorisées sans notification", found)
            return 0
        return found


def _escape(value: str) -> str:
    from html import escape
    return escape(value, quote=True)
