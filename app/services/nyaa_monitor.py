"""Surveillance des métadonnées RSS Nyaa pour Tsundere-Raws et Erai-Raws.

Aucun torrent, magnet ou fichier vidéo n'est téléchargé par ce module.
"""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import escape

import httpx
from aiogram import Bot
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.database.models import NyaaRelease

logger = logging.getLogger(__name__)
RSS_URL = "https://nyaa.si/"
SOURCES = {
    "Tsundere-Raws": "tsundere-raws",
    "Erai-Raws": "erai-raws",
}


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


def _language(title: str) -> str:
    value = title.lower()
    if re.search(r"\b(vostfr|vost\s*fr|french\s*sub|fr\s*sub)\b", value):
        return "VOSTFR"
    if re.search(r"\b(vf|french\s*dub|truefrench|vff|vfq)\b", value):
        return "VF"
    return "UNKNOWN"


class NyaaTsundereMonitor:
    def __init__(self, bot: Bot, session_factory: async_sessionmaker[AsyncSession], admin_ids: tuple[int, ...]):
        self.bot = bot
        self.sf = session_factory
        self.admin_ids = admin_ids
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(25.0, connect=10.0),
            headers={"User-Agent": "AnimeAutoPublisher/1.1 (RSS metadata monitor)"},
            follow_redirects=True,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def check(self) -> int:
        """Enregistre les nouvelles fiches des deux groupes et notifie les admins."""
        async with self.sf() as session:
            result = await session.execute(select(func.count(NyaaRelease.id)))
            is_first_run = result.scalar_one() == 0

        total = 0
        for source_name, query in SOURCES.items():
            params = {"page": "rss", "q": query, "c": "0_0", "f": "0"}
            response = await self._http.get(RSS_URL, params=params)
            response.raise_for_status()
            root = ET.fromstring(response.content)
            channel = root.find("channel")
            if channel is None:
                continue
            for item in channel.findall("item"):
                title = _clean(item.findtext("title"))
                link = _clean(item.findtext("link"))
                guid = _clean(item.findtext("guid")) or link
                if not title or not link or query not in title.lower():
                    continue
                published = _date(item.findtext("pubDate"))
                description = _clean(item.findtext("description"))[:1500]
                language = _language(title)
                async with self.sf() as session:
                    exists = (await session.execute(
                        select(NyaaRelease.id).where(NyaaRelease.guid == guid)
                    )).scalar_one_or_none()
                    if exists:
                        continue
                    await session.execute(
                        pg_insert(NyaaRelease)
                        .values(
                            guid=guid, title=title[:500], page_url=link,
                            published_at=published, description=description,
                            source=source_name, language=language,
                        )
                        .on_conflict_do_nothing(index_elements=["guid"])
                    )
                    await session.commit()
                total += 1
                if is_first_run:
                    continue
                message = (
                    f"<b>Nouvelle fiche Nyaa — {escape(source_name)}</b>\n\n"
                    f"{escape(title)}\n"
                    f"Langue détectée : <b>{language}</b>\n"
                    f"Date d'apparition : {published.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n"
                    f"<a href=\"{escape(link, quote=True)}\">Ouvrir la fiche Nyaa</a>\n\n"
                    "<i>Métadonnées uniquement : aucun torrent ni média n'a été téléchargé.</i>"
                )
                for admin_id in self.admin_ids:
                    try:
                        await self.bot.send_message(admin_id, message, disable_web_page_preview=True)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Notification Nyaa impossible pour admin %s : %s", admin_id, exc)
        if is_first_run and total:
            logger.info("Initialisation du suivi Nyaa : %d fiches mémorisées sans notification", total)
            return 0
        return total
