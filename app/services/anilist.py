"""Client AniList (GraphQL) : épisodes diffusés, nouveaux animes, recherche."""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, Iterable

import httpx

from app.services.http import ApiError, request_json
from app.services.links import pick_official_watch_url
from app.services.schemas import AnimeData, EpisodeData
from app.services.text import clean_description

logger = logging.getLogger(__name__)

_MEDIA_FIELDS = """
  id idMal
  title { romaji english native }
  coverImage { extraLarge large }
  description(asHtml: false)
  startDate { year month day }
  status genres averageScore episodes siteUrl isAdult popularity
  externalLinks { site url type }
"""

AIRING_QUERY = """
query ($page: Int, $perPage: Int, $from: Int, $to: Int) {
  Page(page: $page, perPage: $perPage) {
    pageInfo { hasNextPage }
    airingSchedules(airingAt_greater: $from, airingAt_lesser: $to, sort: TIME_DESC) {
      episode
      airingAt
      media { __MEDIA__ }
    }
  }
}
""".replace("__MEDIA__", _MEDIA_FIELDS)

NEW_ANIME_QUERY = """
query ($page: Int, $perPage: Int, $from: FuzzyDateInt, $to: FuzzyDateInt) {
  Page(page: $page, perPage: $perPage) {
    pageInfo { hasNextPage }
    media(type: ANIME, status: RELEASING, startDate_greater: $from, startDate_lesser: $to,
          isAdult: false, sort: [POPULARITY_DESC]) { __MEDIA__ }
  }
}
""".replace("__MEDIA__", _MEDIA_FIELDS)

SEARCH_QUERY = """
query ($search: String, $perPage: Int) {
  Page(page: 1, perPage: $perPage) {
    media(type: ANIME, search: $search, isAdult: false, sort: [SEARCH_MATCH]) { __MEDIA__ }
  }
}
""".replace("__MEDIA__", _MEDIA_FIELDS)

BY_ID_QUERY = """
query ($id: Int) {
  Media(id: $id, type: ANIME) { __MEDIA__ }
}
""".replace("__MEDIA__", _MEDIA_FIELDS)


def _fuzzy(d: date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


class AniListClient:
    def __init__(
        self, client: httpx.AsyncClient, base_url: str, api_key: str | None = None,
        extra_domains: Iterable[str] = (),
    ) -> None:
        self._client = client
        self.base_url = base_url
        self._api_key = api_key
        self._extra_domains = tuple(extra_domains)

    async def _query(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        payload = await request_json(
            self._client, "POST", self.base_url,
            json={"query": query, "variables": variables}, headers=headers,
        )
        if payload.get("errors"):
            raise ApiError(f"AniList GraphQL : {payload['errors'][0].get('message', 'erreur inconnue')}")
        return payload.get("data") or {}

    def _parse(self, media: dict[str, Any] | None) -> AnimeData | None:
        if not media or media.get("isAdult"):
            return None
        titles = media.get("title") or {}
        title = titles.get("romaji") or titles.get("english") or titles.get("native")
        if not title:
            return None
        cover = media.get("coverImage") or {}
        sd = media.get("startDate") or {}
        start: date | None = None
        if sd.get("year") and sd.get("month") and sd.get("day"):
            try:
                start = date(sd["year"], sd["month"], sd["day"])
            except ValueError:
                start = None
        avg = media.get("averageScore")
        links = [
            (link.get("site"), link.get("url"))
            for link in (media.get("externalLinks") or [])
            if link.get("type") == "STREAMING"
        ]
        return AnimeData(
            title=title,
            anilist_id=media.get("id"),
            mal_id=media.get("idMal"),
            title_english=titles.get("english"),
            cover_url=cover.get("extraLarge") or cover.get("large"),
            synopsis=clean_description(media.get("description")),
            start_date=start,
            status=media.get("status"),
            genres=list(media.get("genres") or []),
            score=round(avg / 10, 1) if avg else None,
            total_episodes=media.get("episodes"),
            site_url=media.get("siteUrl"),
            watch_url=pick_official_watch_url(links, self._extra_domains),
            popularity=media.get("popularity") or 0,
            source="anilist",
        )

    async def airing_episodes(
        self, since: datetime, until: datetime, min_popularity: int, max_pages: int = 6
    ) -> list[EpisodeData]:
        results: list[EpisodeData] = []
        for page in range(1, max_pages + 1):
            data = await self._query(
                AIRING_QUERY,
                {"page": page, "perPage": 50, "from": int(since.timestamp()), "to": int(until.timestamp())},
            )
            page_data = data.get("Page") or {}
            for item in page_data.get("airingSchedules") or []:
                anime = self._parse(item.get("media"))
                episode, airing_at = item.get("episode"), item.get("airingAt")
                if anime is None or anime.popularity < min_popularity or not episode or not airing_at:
                    continue
                results.append(
                    EpisodeData(anime=anime, number=int(episode),
                                air_date=datetime.fromtimestamp(airing_at, tz=timezone.utc))
                )
            if not (page_data.get("pageInfo") or {}).get("hasNextPage"):
                break
        logger.info("AniList : %d épisode(s) récent(s) retenu(s)", len(results))
        return results

    async def new_animes(
        self, from_date: date, to_date: date, min_popularity: int, max_pages: int = 3
    ) -> list[AnimeData]:
        results: list[AnimeData] = []
        for page in range(1, max_pages + 1):
            data = await self._query(
                NEW_ANIME_QUERY,
                {"page": page, "perPage": 50, "from": _fuzzy(from_date), "to": _fuzzy(to_date)},
            )
            page_data = data.get("Page") or {}
            for media in page_data.get("media") or []:
                anime = self._parse(media)
                if anime and anime.popularity >= min_popularity:
                    results.append(anime)
            if not (page_data.get("pageInfo") or {}).get("hasNextPage"):
                break
        logger.info("AniList : %d nouvel(s) anime(s) retenu(s)", len(results))
        return results

    async def search(self, text: str, limit: int = 6) -> list[AnimeData]:
        data = await self._query(SEARCH_QUERY, {"search": text, "perPage": limit})
        items = (data.get("Page") or {}).get("media") or []
        return [a for a in (self._parse(m) for m in items) if a]

    async def get_by_id(self, anilist_id: int) -> AnimeData | None:
        data = await self._query(BY_ID_QUERY, {"id": anilist_id})
        return self._parse(data.get("Media"))
