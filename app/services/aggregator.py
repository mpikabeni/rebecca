"""Agrégateur : interroge les sources API actives avec bascule automatique en cas d'erreur."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Iterable, Sequence

import httpx

from app.database.models import ApiSource
from app.services.anilist import AniListClient
from app.services.http import ApiError, RateLimiter
from app.services.jikan import JikanClient
from app.services.schemas import AnimeData, EpisodeData

logger = logging.getLogger(__name__)

# Jikan : 3 requêtes/seconde et 60/minute maximum -> on reste prudent
_JIKAN_LIMITER = RateLimiter(1.1)


def merge_missing(base: AnimeData, extra: AnimeData) -> AnimeData:
    """Complète `base` avec les champs absents provenant de `extra` (sans rien écraser)."""
    for attr in ("synopsis", "cover_url", "watch_url", "site_url", "start_date", "total_episodes", "status"):
        if not getattr(base, attr) and getattr(extra, attr):
            setattr(base, attr, getattr(extra, attr))
    if base.score is None and extra.score is not None:
        base.score = extra.score
    if not base.genres and extra.genres:
        base.genres = list(extra.genres)
    return base


class MetadataAggregator:
    def __init__(self, sources: Sequence[ApiSource], http: httpx.AsyncClient, extra_domains: Iterable[str] = ()):
        self.anilist: list[AniListClient] = []
        self.jikan: list[JikanClient] = []
        for source in sources:
            if source.kind == "anilist":
                self.anilist.append(AniListClient(http, source.base_url, source.api_key, extra_domains))
            elif source.kind == "jikan":
                self.jikan.append(JikanClient(http, source.base_url, _JIKAN_LIMITER, source.api_key, extra_domains))
            else:
                logger.warning("Type de source API inconnu ignoré : %s", source.kind)

    async def fetch_airing(self, lookback_hours: int, min_popularity: int) -> list[EpisodeData]:
        now = datetime.now(timezone.utc)
        since = now - timedelta(hours=lookback_hours)
        for client in self.anilist:
            try:
                return await client.airing_episodes(since, now, min_popularity)
            except ApiError as exc:
                logger.error("AniList (%s) indisponible pour les épisodes : %s", client.base_url, exc)
        if not self.anilist:
            logger.warning("Aucune source AniList active : détection des épisodes impossible.")
        return []

    async def fetch_schedule(self, since: datetime, until: datetime, min_popularity: int = 0) -> list[EpisodeData]:
        """Récupère les horaires officiels de diffusion connus pour une fenêtre future."""
        for client in self.anilist:
            try:
                return await client.airing_episodes(since, until, min_popularity, max_pages=8)
            except ApiError as exc:
                logger.error("AniList (%s) indisponible pour le planning : %s", client.base_url, exc)
        if not self.anilist:
            logger.warning("Aucune source AniList active : planning officiel indisponible.")
        return []

    async def fetch_new_animes(self, days: int, min_popularity: int) -> list[AnimeData]:
        today = datetime.now(timezone.utc).date()
        for client in self.anilist:
            try:
                return await client.new_animes(today - timedelta(days=days), today + timedelta(days=1), min_popularity)
            except ApiError as exc:
                logger.error("AniList (%s) indisponible pour les nouveaux animes : %s", client.base_url, exc)
        for jikan in self.jikan:
            try:
                animes = await jikan.new_animes(days, min_popularity)
                return [await self.enrich(a) for a in animes[:10]]
            except ApiError as exc:
                logger.error("Jikan (%s) indisponible pour les nouveaux animes : %s", jikan.base_url, exc)
        return []

    async def enrich(self, data: AnimeData) -> AnimeData:
        """Complète score / synopsis / lien officiel via Jikan grâce à l'identifiant MyAnimeList."""
        if not data.mal_id:
            return data
        for client in self.jikan:
            try:
                full = await client.anime_full(data.mal_id)
            except ApiError as exc:
                logger.warning("Enrichissement Jikan impossible (mal_id=%s) : %s", data.mal_id, exc)
                continue
            if full:
                return merge_missing(data, full)
        return data

    async def search(self, query: str, limit: int = 6) -> list[AnimeData]:
        query = query.strip()
        for client in self.anilist:
            try:
                if query.isdigit():
                    found = await client.get_by_id(int(query))
                    return [found] if found else []
                results = await client.search(query, limit)
                if results:
                    return results
            except ApiError as exc:
                logger.error("Recherche AniList impossible : %s", exc)
        for jikan in self.jikan:
            try:
                return await jikan.search(query, limit)
            except ApiError as exc:
                logger.error("Recherche Jikan impossible : %s", exc)
        return []
