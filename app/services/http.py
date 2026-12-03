"""Requêtes HTTP robustes : retries, backoff, gestion du 429 et limitation de débit."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, message: str, *, permanent: bool = False) -> None:
        super().__init__(message)
        self.permanent = permanent


class RateLimiter:
    """Espace les requêtes d'au moins `min_interval` secondes (Jikan : 3 req/s max)."""

    def __init__(self, min_interval: float) -> None:
        self._min = min_interval
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def wait(self) -> None:
        async with self._lock:
            delta = time.monotonic() - self._last
            if delta < self._min:
                await asyncio.sleep(self._min - delta)
            self._last = time.monotonic()


async def request_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    retries: int = 3,
    backoff: float = 2.0,
    limiter: RateLimiter | None = None,
    **kwargs: Any,
) -> Any:
    last_error = "inconnue"
    for attempt in range(1, retries + 1):
        delay = backoff ** attempt
        try:
            if limiter:
                await limiter.wait()
            response = await client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            last_error = f"{type(exc).__name__}"
        else:
            status = response.status_code
            if status == 429:
                try:
                    delay = min(float(response.headers.get("Retry-After", delay)), 60.0)
                except ValueError:
                    pass
                last_error = "HTTP 429 (limite de débit)"
            elif status >= 500:
                last_error = f"HTTP {status}"
            elif status >= 400:
                raise ApiError(f"HTTP {status} sur {url} : {response.text[:200]}", permanent=True)
            else:
                try:
                    return response.json()
                except ValueError:
                    last_error = "réponse JSON invalide"
        if attempt < retries:
            logger.warning("API %s : %s (tentative %d/%d), nouvel essai dans %.0fs", url, last_error, attempt, retries, delay)
            await asyncio.sleep(delay)
    raise ApiError(f"Échec de {url} après {retries} tentatives : {last_error}")
