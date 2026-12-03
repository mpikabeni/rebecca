"""Mise en forme des publications (HTML Telegram)."""
from __future__ import annotations

import html
from typing import Any
from zoneinfo import ZoneInfo

from app.constants import GENRES_FR, STATUS_FR

CAPTION_LIMIT = 1000  # marge de sécurité sous la limite Telegram (1024) pour une légende


def esc(text: str | None) -> str:
    return html.escape(text or "", quote=False)


def _genres_fr(genres: list[str], limit: int = 4) -> str:
    return ", ".join(GENRES_FR.get(g, g) for g in (genres or [])[:limit])


def _fit(text: str, limit: int) -> str:
    """Tronque proprement `text` pour que sa version échappée tienne dans `limit` caractères."""
    escaped = esc(text)
    if len(escaped) <= limit:
        return escaped
    cut = max(limit - 1, 0)
    while cut > 0:
        candidate = text[:cut]
        if " " in candidate:
            candidate = candidate.rsplit(" ", 1)[0]
        candidate = candidate.rstrip(" ,;:.-–—") + "…"
        escaped = esc(candidate)
        if len(escaped) <= limit:
            return escaped
        cut -= max(5, len(escaped) - limit)
    return "…"


def _synopsis(anime: Any) -> str | None:
    text = getattr(anime, "synopsis_fr", None) or getattr(anime, "synopsis", None)
    return " ".join(text.split()) if text else None


def _details(anime: Any, episode: Any | None, tz: ZoneInfo) -> list[str]:
    lines: list[str] = []
    if episode is not None:
        line = f"🎞 <b>Épisode :</b> {episode.number}"
        if anime.total_episodes:
            line += f" / {anime.total_episodes}"
        lines.append(line)
    elif anime.total_episodes:
        lines.append(f"🎞 <b>Épisodes :</b> {anime.total_episodes}")
    if anime.language in ("VF", "VOSTFR"):  # affiché uniquement si vérifié par un admin
        lines.append(f"🌍 <b>Langue :</b> {anime.language}")
    if anime.score:
        lines.append(f"⭐ <b>Note :</b> {anime.score:.1f}/10")
    if episode is not None:
        lines.append(f"📅 <b>Date de sortie :</b> {episode.air_date.astimezone(tz):%d/%m/%Y à %H:%M}")
    elif anime.start_date:
        lines.append(f"📅 <b>Date de sortie :</b> {anime.start_date:%d/%m/%Y}")
    if anime.status in STATUS_FR:
        lines.append(f"📡 <b>Statut :</b> {STATUS_FR[anime.status]}")
    genres = _genres_fr(anime.genres)
    if genres:
        lines.append(f"🏷 <b>Genres :</b> {esc(genres)}")
    return lines


def _title_block(anime: Any, headline: str | None = None) -> str:
    if headline:  # modèle de nom personnalisé de la chaîne
        return f"🎬 <b>{esc(headline)}</b>"
    block = f"🎬 <b>{esc(anime.title.upper())}</b>"
    english = getattr(anime, "title_english", None)
    if english and english.strip().lower() != anime.title.strip().lower():
        block += f"\n<i>{esc(english)}</i>"
    return block


def build_post(
    anime: Any, episode: Any | None, kind: str, tz: ZoneInfo, limit: int = CAPTION_LIMIT,
    headline: str | None = None,
) -> str:
    """Légende d'une publication de canal (≤ 1024 caractères, compatible photo)."""
    if kind == "new_anime":
        tag = "🆕 <i>Nouvel anime</i>"
    elif episode is not None:
        tag = "🔥 <i>Nouvel épisode</i>"
    else:
        tag = "📢 <i>À découvrir</i>"
    header = f"{tag}\n{_title_block(anime, headline)}"
    details = "\n".join(_details(anime, episode, tz))
    synopsis = _synopsis(anime)
    prefix = "\n\n📖 <b>Synopsis :</b> "
    if synopsis:
        budget = limit - len(header) - len(prefix) - len(details) - 2
        if budget >= 60:
            return f"{header}{prefix}{_fit(synopsis, budget)}\n\n{details}".rstrip()
    return f"{header}\n\n{details}".rstrip()


def build_info_card(anime: Any, tz: ZoneInfo) -> str:
    """Fiche complète envoyée en message privé (bouton « Informations »)."""
    lines = [_title_block(anime), ""]
    lines.extend(_details(anime, None, tz))
    synopsis = _synopsis(anime)
    if synopsis:
        lines += ["", f"📖 <b>Synopsis :</b> {_fit(synopsis, 2800)}"]
    if not anime.watch_url:
        lines += ["", "ℹ️ <i>Aucun lien de diffusion officiel connu pour le moment.</i>"]
    return "\n".join(lines)


def build_notification(anime: Any, episode: Any | None, kind: str, tz: ZoneInfo) -> str:
    title = esc(anime.title)
    if episode is not None:
        return f"🔔 <b>Nouvel épisode disponible !</b>\n🎬 {title} — épisode {episode.number}"
    if kind == "new_anime":
        return f"🔔 <b>Nouvel anime !</b>\n🎬 {title}"
    return f"🔔 <b>À découvrir :</b> 🎬 {title}"
