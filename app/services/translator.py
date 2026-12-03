"""Traduction optionnelle EN -> FR via une instance LibreTranslate (auto-hébergée ou non)."""
from __future__ import annotations

import logging

import httpx

from app.services.http import ApiError, request_json

logger = logging.getLogger(__name__)


class Translator:
    def __init__(self, client: httpx.AsyncClient, url: str, api_key: str | None = None) -> None:
        self._client = client
        self._url = url
        self._api_key = api_key

    async def translate(self, text: str, source: str = "en", target: str = "fr") -> str | None:
        payload: dict[str, str] = {"q": text, "source": source, "target": target, "format": "text"}
        if self._api_key:
            payload["api_key"] = self._api_key
        try:
            data = await request_json(self._client, "POST", f"{self._url}/translate", json=payload, retries=2)
        except ApiError as exc:
            logger.warning("Traduction indisponible : %s", exc)
            return None
        translated = data.get("translatedText") if isinstance(data, dict) else None
        return translated.strip() if translated else None
