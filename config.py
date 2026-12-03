"""Configuration centralisée, lue depuis les variables d'environnement (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, quote_plus, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class ConfigError(RuntimeError):
    """Configuration absente ou invalide."""


def _parse_ids(raw: str | None) -> tuple[int, ...]:
    ids: list[int] = []
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            ids.append(int(part))
    return tuple(ids)


def _parse_list(raw: str | None) -> tuple[str, ...]:
    return tuple(p.strip().lower() for p in (raw or "").split(",") if p.strip())


def normalize_database_url(url: str) -> str:
    """Convertit une URL PostgreSQL (Neon, Render, Supabase…) en URL compatible SQLAlchemy + asyncpg.

    - postgres:// et postgresql://  ->  postgresql+asyncpg://
    - sslmode=...                   ->  ssl=...        (asyncpg ne lit pas « sslmode »)
    - channel_binding=...           ->  supprimé       (non supporté par asyncpg)
    - hôte « -pooler » (PgBouncer)  ->  cache de requêtes préparées désactivé
    """
    url = url.strip()
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+asyncpg://" + url[len(prefix):]
            break
    parts = urlsplit(url)
    params: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "channel_binding":
            continue
        params.append(("ssl" if key == "sslmode" else key, value))
    if "-pooler" in (parts.hostname or "") and not any(k == "prepared_statement_cache_size" for k, _ in params):
        params.append(("prepared_statement_cache_size", "0"))
    return urlunsplit(parts._replace(query=urlencode(params)))


def _build_database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if url:
        return normalize_database_url(url)
    host = os.getenv("DB_HOST", "127.0.0.1")
    port = os.getenv("DB_PORT", "5432")
    name = os.getenv("DB_NAME", "anime_bot")
    user = quote_plus(os.getenv("DB_USER", "anime_user"))
    password = quote_plus(os.getenv("DB_PASSWORD", ""))
    return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{name}"


@dataclass(frozen=True)
class Settings:
    bot_token: str
    database_url: str
    super_admin_ids: tuple[int, ...]
    timezone: str
    poll_interval_minutes: int
    log_level: str
    log_dir: Path
    extra_official_domains: tuple[str, ...]
    translate_url: str | None
    translate_api_key: str | None
    db_echo: bool
    local_bot_api_url: str | None
    max_channels_per_user: int

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def load_settings() -> Settings:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token or ":" not in token:
        raise ConfigError("BOT_TOKEN manquant ou invalide (voir .env.example).")

    admin_ids = _parse_ids(os.getenv("ADMIN_IDS"))
    if not admin_ids:
        raise ConfigError("ADMIN_IDS est vide : renseigne au moins ton ID Telegram numérique.")

    timezone = os.getenv("TIMEZONE", "Europe/Paris").strip() or "Europe/Paris"
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(
            f"Fuseau horaire inconnu : {timezone} (sous Windows, installe le paquet 'tzdata')."
        ) from exc

    try:
        poll = max(5, int(os.getenv("POLL_INTERVAL_MINUTES", "15")))
    except ValueError as exc:
        raise ConfigError("POLL_INTERVAL_MINUTES doit être un nombre entier.") from exc

    log_dir = BASE_DIR / "logs"
    return Settings(
        bot_token=token,
        database_url=_build_database_url(),
        super_admin_ids=admin_ids,
        timezone=timezone,
        poll_interval_minutes=poll,
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        log_dir=log_dir,
        extra_official_domains=_parse_list(os.getenv("EXTRA_OFFICIAL_DOMAINS")),
        translate_url=(os.getenv("TRANSLATE_URL", "").strip().rstrip("/") or None),
        translate_api_key=(os.getenv("TRANSLATE_API_KEY", "").strip() or None),
        db_echo=os.getenv("DB_ECHO", "false").strip().lower() == "true",
        local_bot_api_url=(os.getenv("LOCAL_BOT_API_URL", "").strip().rstrip("/") or None),
        max_channels_per_user=max(1, int(os.getenv("MAX_CHANNELS_PER_USER", "3") or 3)),
    )
