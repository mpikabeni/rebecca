"""Sélection des liens de diffusion : uniquement des plateformes officielles."""
from __future__ import annotations

from typing import Iterable
from urllib.parse import urlparse

from app.constants import OFFICIAL_STREAMING_DOMAINS


def _rank(url: str, domains: tuple[str, ...]) -> int | None:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    for rank, domain in enumerate(domains):
        if host == domain or host.endswith("." + domain):
            return rank
    # Amazon : uniquement les pages vidéo (Prime Video), pas la boutique
    if ".amazon." in f".{host}" and "/video" in parsed.path.lower():
        return len(domains)
    return None


def pick_official_watch_url(
    candidates: Iterable[tuple[str | None, str | None]], extra_domains: Iterable[str] = ()
) -> str | None:
    """Retourne le meilleur lien officiel parmi (nom_du_site, url), ou None."""
    domains = OFFICIAL_STREAMING_DOMAINS + tuple(d.lower() for d in extra_domains)
    best_url: str | None = None
    best_rank = 10_000
    for _site, url in candidates:
        if not url:
            continue
        rank = _rank(url, domains)
        if rank is not None and rank < best_rank:
            best_rank, best_url = rank, url.strip()
    return best_url
