"""Tâches automatiques (APScheduler) : détection périodique + créneaux de publication."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.database import repositories as repo
from app.services.publisher import Publisher
from app.services.nyaa_monitor import NyaaTsundereMonitor
from app.utils import parse_hours

logger = logging.getLogger(__name__)


class BotScheduler:
    def __init__(
        self, publisher: Publisher, session_factory: async_sessionmaker[AsyncSession], settings: Settings
    ) -> None:
        self._publisher = publisher
        self._sf = session_factory
        self._settings = settings
        self._scheduler = AsyncIOScheduler(timezone=settings.timezone)
        self._nyaa = NyaaTsundereMonitor(publisher.bot, session_factory, settings.super_admin_ids)

    async def start(self) -> None:
        self._scheduler.add_job(
            self._detect_job,
            IntervalTrigger(minutes=self._settings.poll_interval_minutes),
            id="detect", name="Détection des nouveautés",
            max_instances=1, coalesce=True, misfire_grace_time=300,
            next_run_time=datetime.now(self._settings.tz) + timedelta(seconds=20),
        )
        self._scheduler.add_job(
            self._weekly_schedule_job,
            IntervalTrigger(hours=6),
            id="weekly_schedule", name="Actualisation du planning 7 jours (AniList)",
            max_instances=1, coalesce=True, misfire_grace_time=1800,
            next_run_time=datetime.now(self._settings.tz) + timedelta(seconds=25),
        )
        self._scheduler.add_job(
            self._nyaa_job,
            IntervalTrigger(minutes=self._settings.poll_interval_minutes),
            id="nyaa_sources_monitor", name="Surveillance RSS Tsundere-Raws + Erai-Raws (métadonnées)",
            max_instances=1, coalesce=True, misfire_grace_time=300,
            next_run_time=datetime.now(self._settings.tz) + timedelta(seconds=35),
        )
        await self.reload_slots()
        self._scheduler.start()
        logger.info("Planificateur démarré (vérification toutes les %d min)", self._settings.poll_interval_minutes)

    async def reload_slots(self) -> list[str]:
        """(Re)crée les créneaux de publication à partir du paramètre `publish_hours`."""
        async with self._sf() as session:
            hours = parse_hours(await repo.get_setting(session, "publish_hours")) or []
        for job in self._scheduler.get_jobs():
            if job.id.startswith("slot_"):
                job.remove()
        for value in hours:
            hour, minute = value.split(":")
            self._scheduler.add_job(
                self._slot_job,
                CronTrigger(hour=int(hour), minute=int(minute), timezone=self._settings.timezone),
                id=f"slot_{hour}{minute}", name=f"Créneau {value}",
                max_instances=1, coalesce=True, misfire_grace_time=600, replace_existing=True,
            )
        logger.info("Créneaux de publication : %s", ", ".join(hours) or "aucun")
        return hours

    async def _nyaa_job(self) -> None:
        try:
            count = await self._nyaa.check()
            if count:
                logger.info("%d nouvelle(s) fiche(s) Nyaa détectée(s) (Tsundere-Raws / Erai-Raws)", count)
        except Exception:  # noqa: BLE001
            logger.exception("Erreur de surveillance RSS Nyaa")

    async def _weekly_schedule_job(self) -> None:
        try:
            count = await self._publisher.refresh_weekly_schedule()
            logger.info("Planning hebdomadaire actualisé (%d nouveaux épisodes)", count)
        except Exception:  # noqa: BLE001
            logger.exception("Erreur d'actualisation du planning hebdomadaire")

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    async def close(self) -> None:
        await self._nyaa.close()

    async def _detect_job(self) -> None:
        try:
            await self._publisher.cycle()
        except Exception:  # noqa: BLE001
            logger.exception("Erreur dans la tâche de détection")

    async def _slot_job(self) -> None:
        try:
            await self._publisher.slot()
        except Exception:  # noqa: BLE001
            logger.exception("Erreur dans la tâche de publication programmée")
