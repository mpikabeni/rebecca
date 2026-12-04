"""Cœur du bot : détection des nouveautés, publication dans les canaux, notifications."""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import httpx
from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardMarkup, LinkPreviewOptions, Message
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.formatter import build_notification, build_post
from app.bot.keyboards import info_keyboard, post_keyboard
from app.config import Settings
from app.database import repositories as repo
from app.database.models import Anime, Channel, Episode, NyaaRelease, Publication
from app.services.aggregator import MetadataAggregator
from app.services.naming import build_context, guess_season, render_template
from app.services.schemas import AnimeData
from app.services.translator import Translator
from app.utils import as_bool, as_int, split_csv

logger = logging.getLogger(__name__)

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
ENRICH_COOLDOWN = 6 * 3600  # secondes entre deux tentatives d'enrichissement du même anime


class Publisher:
    SEND_DELAY = 3.1  # secondes entre deux publications (limite Telegram ≈ 20 msg/min par canal)

    def __init__(self, bot: Bot, session_factory: async_sessionmaker[AsyncSession], settings: Settings) -> None:
        self.bot = bot
        self.sf = session_factory
        self.settings = settings
        self._lock = asyncio.Lock()
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=10.0),
            headers={"User-Agent": "AnimeAutoPublisher/1.0 (+telegram bot)"},
            follow_redirects=True,
        )
        self._bot_username: str | None = None
        self._enrich_at: dict[int, float] = {}
        self._translator = (
            Translator(self._http, settings.translate_url, settings.translate_api_key)
            if settings.translate_url else None
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def bot_username(self) -> str:
        if not self._bot_username:
            me = await self.bot.get_me()
            self._bot_username = me.username or ""
        return self._bot_username

    async def make_aggregator(self, session: AsyncSession) -> MetadataAggregator:
        sources = await repo.list_api_sources(session, enabled_only=True)
        return MetadataAggregator(sources, self._http, self.settings.extra_official_domains)

    # ------------------------------------------------------------------
    # Points d'entrée (appelés par le planificateur et le panneau admin)
    # ------------------------------------------------------------------
    async def cycle(self) -> None:
        """Détection périodique ; publie aussitôt si le mode « instantané » est actif."""
        async with self._lock:
            new_eps, new_animes = await self._detect()
            async with self.sf() as session:
                auto = as_bool(await repo.get_setting(session, "auto_publish"))
                mode = await repo.get_setting(session, "publish_mode")
            sent = await self._publish_pending() if (auto and mode == "instant") else 0
        logger.info("Cycle terminé : %d épisode(s) et %d anime(s) nouveaux en base, %d publication(s)",
                    new_eps, new_animes, sent)

    async def slot(self) -> None:
        """Créneau horaire programmé : publie les nouveautés en attente (mode « programmé »)."""
        async with self._lock:
            async with self.sf() as session:
                auto = as_bool(await repo.get_setting(session, "auto_publish"))
                mode = await repo.get_setting(session, "publish_mode")
            if not (auto and mode == "scheduled"):
                return
            sent = await self._publish_pending()
        logger.info("Créneau programmé : %d publication(s)", sent)

    async def run_now(self) -> tuple[int, int, int]:
        """Lancement manuel par un admin : détection + publication (ignore l'interrupteur auto)."""
        async with self._lock:
            new_eps, new_animes = await self._detect()
            sent = await self._publish_pending()
        return new_eps, new_animes, sent

    async def publish_manual(self, anime_id: int, episode_number: int | None = None) -> tuple[int, list[str]]:
        """Publication manuelle d'un anime (et éventuellement d'un épisode) dans tous les canaux actifs."""
        async with self._lock:
            async with self.sf() as session:
                anime = await session.get(Anime, anime_id)
                channels = [c for c in await repo.list_channels(session, active_only=True) if c.owner_id is None]
                episode: Episode | None = None
                if anime is not None and episode_number is not None:
                    episode, _ = await repo.get_or_create_episode(
                        session, anime_id, episode_number, datetime.now(timezone.utc)
                    )
                await session.commit()
            if anime is None:
                return 0, ["Anime introuvable."]
            if not channels:
                return 0, ["Aucun canal actif : ajoute-en un dans « Canaux »."]
            kind = "episode" if episode else "manual"
            sent, errors = 0, []
            for channel in channels:
                if episode is not None:
                    async with self.sf() as session:
                        if await repo.episode_published(session, channel.id, episode.id):
                            errors.append(f"{channel.title} : épisode déjà publié.")
                            continue
                ok, reason = await self._safe_post(channel, anime, episode, kind)
                if ok:
                    sent += 1
                    await self._notify_users(anime, episode, kind)
                    await asyncio.sleep(self.SEND_DELAY)
                else:
                    errors.append(f"{channel.title} : {reason}")
            return sent, errors

    async def delete_publication(self, publication_id: int) -> tuple[bool, str]:
        async with self.sf() as session:
            pub = await repo.get_publication(session, publication_id)
            if pub is None or pub.status != "sent":
                return False, "Publication introuvable ou déjà supprimée."
            note = ""
            try:
                await self.bot.delete_message(chat_id=pub.channel.chat_id, message_id=pub.message_id)
            except TelegramBadRequest as exc:
                note = f" (message déjà absent de Telegram : {exc})"
                logger.warning("Suppression Telegram impossible pour la publication %s : %s", pub.id, exc)
            except TelegramAPIError as exc:
                return False, f"Telegram a refusé la suppression : {exc}"
            pub.status = "deleted"  # on conserve la ligne : l'épisode ne sera jamais republié
            await session.commit()
        logger.info("Publication %s supprimée par un admin", publication_id)
        return True, f"Publication supprimée.{note}"

    async def edit_publication(self, publication_id: int, new_text: str) -> tuple[bool, str]:
        async with self.sf() as session:
            pub = await repo.get_publication(session, publication_id)
            if pub is None or pub.status != "sent":
                return False, "Publication introuvable ou supprimée."
            markup = None if pub.kind == "file" else post_keyboard(pub.anime, await self.bot_username())
            try:
                if pub.has_photo:
                    await self.bot.edit_message_caption(
                        chat_id=pub.channel.chat_id, message_id=pub.message_id,
                        caption=new_text, reply_markup=markup,
                    )
                else:
                    await self.bot.edit_message_text(
                        new_text, chat_id=pub.channel.chat_id, message_id=pub.message_id,
                        reply_markup=markup, link_preview_options=NO_PREVIEW,
                    )
            except TelegramAPIError as exc:
                return False, f"Telegram a refusé la modification : {exc}"
            pub.custom_caption = new_text
            await session.commit()
        logger.info("Publication %s modifiée par un admin", publication_id)
        return True, "Publication modifiée."

    # ------------------------------------------------------------------
    # Détection
    # ------------------------------------------------------------------
    async def _detect(self) -> tuple[int, int]:
        async with self.sf() as session:
            s = await repo.get_all_settings(session)
            aggregator = await self.make_aggregator(session)
        lookback = max(1, as_int(s["lookback_hours"], 24))
        min_pop = max(0, as_int(s["min_popularity"], 3000))
        days = max(1, as_int(s["new_anime_days"], 7))

        episodes = await aggregator.fetch_airing(lookback, min_pop)
        new_animes = await aggregator.fetch_new_animes(days, min_pop)

        new_episode_count = 0
        new_anime_count = 0
        cache: dict[object, Anime] = {}
        async with self.sf() as session:
            for item in episodes:
                anime, created = await self._store(session, aggregator, item.anime, cache)
                new_anime_count += int(created)
                _, ep_created = await repo.get_or_create_episode(session, anime.id, item.number, item.air_date)
                new_episode_count += int(ep_created)
            for data in new_animes:
                _, created = await self._store(session, aggregator, data, cache)
                new_anime_count += int(created)
            await session.commit()
        return new_episode_count, new_anime_count

    async def refresh_weekly_schedule(self) -> int:
        """Met en cache les épisodes annoncés pour les 7 prochains jours (horaires officiels AniList)."""
        now = datetime.now(timezone.utc)
        async with self.sf() as session:
            aggregator = await self.make_aggregator(session)
        items = await aggregator.fetch_schedule(now, now + timedelta(days=7), min_popularity=0)
        cache: dict[object, Anime] = {}
        stored = 0
        async with self.sf() as session:
            for item in items:
                anime, _ = await self._store(session, aggregator, item.anime, cache)
                _, created = await repo.get_or_create_episode(session, anime.id, item.number, item.air_date)
                stored += int(created)
            await session.commit()
        logger.info("Planning hebdomadaire actualisé : %d nouvel(aux) épisode(s)", stored)
        return stored

    async def _store(
        self, session: AsyncSession, aggregator: MetadataAggregator, data: AnimeData, cache: dict[object, Anime]
    ) -> tuple[Anime, bool]:
        key: object = data.anilist_id or ("mal", data.mal_id) or data.title
        if key in cache:
            return cache[key], False
        existing = await repo.find_anime(session, data.anilist_id, data.mal_id)
        if self._should_enrich(existing, data):
            data = await aggregator.enrich(data)
        anime, created = await repo.upsert_anime(session, data)
        cache[key] = anime
        return anime, created

    def _should_enrich(self, existing: Anime | None, data: AnimeData) -> bool:
        if not data.mal_id:
            return False
        if data.score is not None and data.watch_url and data.synopsis:
            return False
        if existing is not None and (existing.locked or (existing.watch_url and existing.score is not None and existing.synopsis)):
            return False
        last = self._enrich_at.get(data.mal_id)
        if last is not None and time.monotonic() - last < ENRICH_COOLDOWN:
            return False
        self._enrich_at[data.mal_id] = time.monotonic()
        return True

    # ------------------------------------------------------------------
    # Publication
    # ------------------------------------------------------------------
    async def _publish_pending(self) -> int:
        async with self.sf() as session:
            s = await repo.get_all_settings(session)
            channels = await repo.list_channels(session, active_only=True)
        if not as_bool(s["allow_user_channels"]):
            channels = [c for c in channels if c.owner_id is None]
        if not channels:
            logger.info("Aucun canal actif : rien à publier.")
            return 0

        do_episodes = as_bool(s["publish_episodes"])
        do_new = as_bool(s["publish_new_anime"])
        lookback = max(1, as_int(s["lookback_hours"], 24))
        max_per_run = max(1, as_int(s["max_per_run"], 15))
        new_days = max(1, as_int(s["new_anime_days"], 7))
        global_genres = split_csv(s["categories"])

        now = datetime.now(timezone.utc)
        since = now - timedelta(hours=lookback)
        since_date = (now - timedelta(days=new_days)).date()
        notified: set[tuple] = set()
        total = 0

        for channel in channels:
            genres = list(channel.genres) if channel.genres else global_genres
            remaining = max_per_run
            blocked = False

            # Les destinations personnelles reçoivent uniquement les anime/épisodes
            # explicitement sélectionnés dans leur planning ; pas de flux global de nouveaux anime.
            if do_new and channel.owner_id is None:
                async with self.sf() as session:
                    animes = await repo.pending_new_animes(session, channel.id, since_date, genres, remaining)
                for anime in animes:
                    if remaining <= 0:
                        break
                    ok, reason = await self._safe_post(channel, anime, None, "new_anime")
                    if ok:
                        remaining -= 1
                        total += 1
                        await self._notify_once(notified, anime, None, "new_anime")
                        await asyncio.sleep(self.SEND_DELAY)
                    elif reason == "forbidden":
                        blocked = True
                        break
            if blocked or not do_episodes or remaining <= 0:
                continue

            # Requête APRÈS les annonces : l'épisode 1 d'un anime annoncé n'est pas republié
            async with self.sf() as session:
                episodes = await repo.pending_episodes(session, channel.id, since, genres, remaining)
                if channel.owner_id is not None:
                    preferences = await repo.list_channel_preferences(session, channel.id)
                    release_rows = (await session.execute(
                        select(NyaaRelease).where(
                            NyaaRelease.published_at >= now - timedelta(days=7),
                            NyaaRelease.language.in_(["VF", "VOSTFR"]),
                        )
                    )).scalars().all()
                else:
                    preferences, release_rows = set(), []
            for episode in episodes:
                if remaining <= 0:
                    break
                if channel.owner_id is not None:
                    matched_language = self._match_release_language(episode.anime, episode.number, release_rows)
                    if not matched_language or (episode.anime_id, matched_language) not in preferences:
                        continue
                ok, reason = await self._safe_post(channel, episode.anime, episode, "episode")
                if ok:
                    remaining -= 1
                    total += 1
                    await self._notify_once(notified, episode.anime, episode, "episode")
                    await asyncio.sleep(self.SEND_DELAY)
                elif reason == "forbidden":
                    break
        return total

    @staticmethod
    def _match_release_language(anime: Anime, episode_number: int, releases: list[NyaaRelease]) -> str | None:
        """Associe prudemment une fiche Nyaa à un anime/épisode à partir du titre explicite."""
        candidates = [anime.title, anime.title_english]
        normalized = [re.sub(r"[^a-z0-9]", "", (value or "").lower()) for value in candidates]
        normalized = [value for value in normalized if len(value) >= 4]
        if not normalized:
            return None
        ep_patterns = (
            re.compile(rf"\b(?:ep|episode|e)\s*0*{episode_number}\b", re.I),
            re.compile(rf"[\s\-\[]0*{episode_number}(?:v\d+)?(?:[\s\].]|$)", re.I),
        )
        for release in releases:
            title = release.title.lower()
            compact = re.sub(r"[^a-z0-9]", "", title)
            if not any(name in compact for name in normalized):
                continue
            if any(pattern.search(title) for pattern in ep_patterns):
                return release.language if release.language in {"VF", "VOSTFR"} else None
        return None

    async def _safe_post(
        self, channel: Channel, anime: Anime, episode: Episode | None, kind: str
    ) -> tuple[bool, str | None]:
        try:
            await self._post(channel, anime, episode, kind)
            return True, None
        except TelegramForbiddenError as exc:
            logger.error("Canal %s (%s) inaccessible, désactivation : %s", channel.title, channel.chat_id, exc)
            async with self.sf() as session:
                await repo.set_channel_active(session, channel.id, False)
                await session.commit()
            await self._notify_admins(
                f"⚠️ Le canal <b>{html.escape(channel.title)}</b> est inaccessible (bot retiré ou sans droits). "
                "Il a été désactivé automatiquement."
            )
            return False, "forbidden"
        except TelegramAPIError as exc:
            logger.error("Échec de publication (anime=%s, canal=%s) : %s", anime.id, channel.chat_id, exc)
            return False, str(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Erreur inattendue pendant la publication (anime=%s)", anime.id)
            return False, str(exc)

    async def _post(self, channel: Channel, anime: Anime, episode: Episode | None, kind: str) -> None:
        username = await self.bot_username()
        await self._ensure_translation(anime)
        headline = None
        if channel.name_template:  # chaîne personnalisée : [@Tag] Nom EP01 S1 VF
            ctx = build_context(
                tag=channel.tag or channel.title, title=anime.title, title_en=anime.title_english,
                ep=episode.number if episode else None, season=guess_season(anime.title, anime.title_english),
                lang=anime.language or channel.default_lang,
                year=anime.start_date.year if anime.start_date else None,
            )
            headline = render_template(channel.name_template, ctx) or None
        caption = build_post(anime, episode, kind, self.settings.tz, headline=headline)
        markup = post_keyboard(anime, username)
        message, has_photo = await self._send(channel.chat_id, anime.cover_url, caption, markup)
        async with self.sf() as session:
            try:
                session.add(Publication(
                    anime_id=anime.id, episode_id=episode.id if episode else None, channel_id=channel.id,
                    message_id=message.message_id, kind=kind, has_photo=has_photo,
                ))
                await session.commit()
            except IntegrityError:
                await session.rollback()
                logger.warning("Doublon détecté à l'enregistrement (anime=%s, canal=%s)", anime.id, channel.id)
        logger.info("Publié : %s [%s] -> %s", anime.title, kind if not episode else f"ép.{episode.number}", channel.title)

    async def _send(
        self, chat_id: int, cover_url: str | None, caption: str, markup: InlineKeyboardMarkup
    ) -> tuple[Message, bool]:
        for _attempt in range(3):
            try:
                if cover_url:
                    try:
                        return await self.bot.send_photo(chat_id, cover_url, caption=caption, reply_markup=markup), True
                    except TelegramBadRequest as exc:
                        text = str(exc).lower()
                        if not any(w in text for w in ("photo", "url", "web page", "file", "image")):
                            raise
                        logger.warning("Image refusée par Telegram, repli en texte : %s", exc)
                message = await self.bot.send_message(
                    chat_id, caption, reply_markup=markup, link_preview_options=NO_PREVIEW
                )
                return message, False
            except TelegramRetryAfter as exc:
                logger.warning("Limite Telegram atteinte, pause de %ss", exc.retry_after)
                await asyncio.sleep(exc.retry_after + 1)
        raise RuntimeError("Trop de limitations de débit Telegram, publication abandonnée pour ce cycle.")

    async def _ensure_translation(self, anime: Anime) -> None:
        if not self._translator or not anime.synopsis or anime.synopsis_fr:
            return
        translated = await self._translator.translate(anime.synopsis[:1500])
        if translated:
            anime.synopsis_fr = translated
            async with self.sf() as session:
                row = await session.get(Anime, anime.id)
                if row is not None:
                    row.synopsis_fr = translated
                    await session.commit()

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------
    async def _notify_once(self, notified: set[tuple], anime: Anime, episode: Episode | None, kind: str) -> None:
        key = (kind, anime.id, episode.id if episode else None)
        if key in notified:
            return
        notified.add(key)
        await self._notify_users(anime, episode, kind)

    async def _notify_users(self, anime: Anime, episode: Episode | None, kind: str) -> None:
        """Message privé aux abonnés : à l'anime (épisodes) ou aux annonces générales (nouveaux animes)."""
        async with self.sf() as session:
            approved_only = as_bool(await repo.get_setting(session, "require_access"))
            users = (
                await repo.subscribers_of_anime(session, anime.id, approved_only)
                if episode is not None else await repo.global_subscribers(session, approved_only)
            )
        if not users:
            return
        text = build_notification(anime, episode, kind, self.settings.tz)
        markup = info_keyboard(anime, subscribed=episode is not None, with_info_button=True)
        delivered = 0
        for user in users:
            try:
                await self.bot.send_message(user.telegram_id, text, reply_markup=markup)
                delivered += 1
            except TelegramForbiddenError:
                async with self.sf() as session:
                    await repo.mark_user_blocked(session, user.id)
                    await session.commit()
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after + 1)
            except TelegramAPIError as exc:
                logger.warning("Notification impossible pour l'utilisateur %s : %s", user.telegram_id, exc)
            await asyncio.sleep(0.06)
        logger.info("Notifications envoyées : %d/%d (%s)", delivered, len(users), anime.title)

    async def _notify_admins(self, text: str) -> None:
        for admin_id in self.settings.super_admin_ids:
            try:
                await self.bot.send_message(admin_id, text)
            except TelegramAPIError as exc:
                logger.warning("Impossible de prévenir l'admin %s : %s", admin_id, exc)
