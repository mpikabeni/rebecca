"""Client Jikan (API non officielle de MyAnimeList) : enrichissement, secours, recherche."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

import httpx

from app.services.http import RateLimiter, request_json
from app.services.links import pick_official_watch_url
from app.services.schemas import AnimeData
from app.services.text import clean_description

logger = logging.getLogger(__name__)

_STATUS_MAP = {
    "Currently Airing": "RELEASING",
    "Finished Airing": "FINISHED",
    "Not yet aired": "NOT_YET_RELEASED",
}


class JikanClient:
    def __init__(
        self, client: httpx.AsyncClient, base_url: str, limiter: RateLimiter,
        api_key: str | None = None, extra_domains: Iterable[str] = (),
    ) -> None:
        self._client = client
        self.base_url = base_url.rstrip("/")
        self._limiter = limiter
        self._api_key = api_key
        self._extra_domains = tuple(extra_domains)

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return await request_json(
            self._client, "GET", f"{self.base_url}{path}", params=params, headers=headers, limiter=self._limiter
        )

    def _parse(self, item: dict[str, Any] | None) -> AnimeData | None:
        if not item:
            return None
        rating = (item.get("rating") or "")
        genre_names = [g.get("name") for g in (item.get("genres") or []) if g.get("name")]
        if rating.startswith("Rx") or "Hentai" in genre_names:
            return None
        title = item.get("title") or item.get("title_english")
        if not title:
            return None
        images = (item.get("images") or {}).get("jpg") or {}
        start: date | None = None
        aired_from = (item.get("aired") or {}).get("from")
        if aired_from:
            try:
                start = date.fromisoformat(aired_from[:10])
            except ValueError:
                start = None
        streaming = [(s.get("name"), s.get("url")) for s in (item.get("streaming") or [])]
        return AnimeData(
            title=title,
            mal_id=item.get("mal_id"),
            title_english=item.get("title_english"),
            cover_url=images.get("large_image_url") or images.get("image_url"),
            synopsis=clean_description(item.get("synopsis")),
            start_date=start,
            status=_STATUS_MAP.get(item.get("status") or ""),
            genres=genre_names,
            score=item.get("score"),
            total_episodes=item.get("episodes"),
            site_url=item.get("url"),
            watch_url=pick_official_watch_url(streaming, self._extra_domains),
            popularity=item.get("members") or 0,
            source="jikan",
        )

    async def anime_full(self, mal_id: int) -> AnimeData | None:
        payload = await self._get(f"/anime/{mal_id}/full")
        return self._parse(payload.get("data"))

    async def new_animes(self, days: int, min_popularity: int, max_pages: int = 3) -> list[AnimeData]:
        """Secours quand AniList est indisponible : séries de la saison qui viennent de démarrer."""
        cutoff = datetime.now(timezone.utc).date() - timedelta(days=days)
        results: list[AnimeData] = []
        seen: set[int] = set()
        for page in range(1, max_pages + 1):
            payload = await self._get("/seasons/now", {"page": page, "limit": 25, "filter": "tv", "sfw": "true"})
            for item in payload.get("data") or []:
                anime = self._parse(item)
                if (
                    anime and anime.mal_id not in seen and anime.start_date and anime.start_date >= cutoff
                    and anime.status == "RELEASING" and anime.popularity >= min_popularity
                ):
                    seen.add(anime.mal_id)
                    results.append(anime)
            if not (payload.get("pagination") or {}).get("has_next_page"):
                break
        logger.info("Jikan : %d nouvel(s) anime(s) retenu(s)", len(results))
        return results

    async def search(self, text: str, limit: int = 6) -> list[AnimeData]:
        payload = await self._get("/anime", {"q": text, "limit": limit, "sfw": "true"})
        return [a for a in (self._parse(i) for i in payload.get("data") or []) if a]
