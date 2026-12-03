"""Structures de données normalisées, indépendantes des API sources."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime


@dataclass
class AnimeData:
    title: str
    anilist_id: int | None = None
    mal_id: int | None = None
    title_english: str | None = None
    cover_url: str | None = None
    synopsis: str | None = None
    start_date: date | None = None
    status: str | None = None  # RELEASING | NOT_YET_RELEASED | FINISHED | CANCELLED | HIATUS
    genres: list[str] = field(default_factory=list)
    score: float | None = None  # sur 10
    total_episodes: int | None = None
    site_url: str | None = None
    watch_url: str | None = None  # lien de diffusion officiel
    popularity: int = 0
    source: str = "anilist"


@dataclass
class EpisodeData:
    anime: AnimeData
    number: int
    air_date: datetime


def anime_to_dict(data: AnimeData) -> dict:
    """Sérialisable en JSON (utilisé par le stockage FSM du panneau admin)."""
    result = asdict(data)
    result["start_date"] = data.start_date.isoformat() if data.start_date else None
    return result


def anime_from_dict(raw: dict) -> AnimeData:
    payload = dict(raw)
    start = payload.get("start_date")
    payload["start_date"] = date.fromisoformat(start) if start else None
    return AnimeData(**payload)
