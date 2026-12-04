"""Moteur SQLAlchemy asynchrone et fabrique de sessions."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.database.models import Base


# Ajouts de colonnes pour les bases créées par une version précédente (idempotent)
_MIGRATIONS = (
    "ALTER TABLE channels ADD COLUMN IF NOT EXISTS owner_id BIGINT",
    "ALTER TABLE channels ADD COLUMN IF NOT EXISTS tag VARCHAR(64)",
    "ALTER TABLE channels ADD COLUMN IF NOT EXISTS name_template TEXT",
    "ALTER TABLE channels ADD COLUMN IF NOT EXISTS send_mode VARCHAR(12) NOT NULL DEFAULT 'video'",
    "ALTER TABLE channels ADD COLUMN IF NOT EXISTS thumbnail BYTEA",
    "ALTER TABLE channels ADD COLUMN IF NOT EXISTS default_lang VARCHAR(8)",
    "ALTER TABLE publications ADD COLUMN IF NOT EXISTS label VARCHAR(255)",
    "CREATE INDEX IF NOT EXISTS ix_channels_owner_id ON channels (owner_id)",
    # Utilisateurs déjà présents avant la mise en place de l'approbation : conservés (approved) ; les nouveaux démarrent à « none »
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS access_status VARCHAR(12) NOT NULL DEFAULT 'approved'",
    "ALTER TABLE users ALTER COLUMN access_status SET DEFAULT 'none'",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS access_updated_at TIMESTAMPTZ",
    "CREATE INDEX IF NOT EXISTS ix_users_access_status ON users (access_status)",
    "ALTER TABLE nyaa_releases ADD COLUMN IF NOT EXISTS source VARCHAR(32) NOT NULL DEFAULT 'unknown'",
    "ALTER TABLE nyaa_releases ADD COLUMN IF NOT EXISTS language VARCHAR(12) NOT NULL DEFAULT 'UNKNOWN'",
    "CREATE INDEX IF NOT EXISTS ix_nyaa_releases_source ON nyaa_releases (source)",
    "CREATE INDEX IF NOT EXISTS ix_nyaa_releases_language ON nyaa_releases (language)",
)


def create_engine_and_factory(
    database_url: str, echo: bool = False
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        database_url, echo=echo, pool_pre_ping=True, pool_size=5, max_overflow=5
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, factory


async def init_db(engine: AsyncEngine) -> None:
    """Crée les tables si elles n'existent pas encore."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for statement in _MIGRATIONS:
            await conn.execute(text(statement))
