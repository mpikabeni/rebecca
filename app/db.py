from datetime import datetime, timezone
from sqlalchemy import BigInteger, ForeignKey, LargeBinary, UniqueConstraint, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from app import config

def engine_for(raw: str):
    url = make_url(raw)
    if url.drivername.startswith("postgres"):  # format Neon
        url = url.set(drivername="postgresql+asyncpg", query={})
        return create_async_engine(url, pool_pre_ping=True, connect_args={"ssl": True})
    return create_async_engine(url)

engine = engine_for(config.DB_URL)
Session = async_sessionmaker(engine, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

class Anime(Base):
    __tablename__ = "animes"
    __table_args__ = (UniqueConstraint("name", "season", "language"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    season: Mapped[int]
    language: Mapped[str]
    mode: Mapped[str] = mapped_column(default="video")
    crf: Mapped[int] = mapped_column(default=0)
    template: Mapped[str] = mapped_column(default="{anime}_S{season}_EP{episode}_{language}.{extension}")
    caption: Mapped[str] = mapped_column(default="🎬 {anime}\n📺 Saison {season} — Épisode {episode}\n🌍 Langue : {language}")
    thumb: Mapped[bytes | None] = mapped_column(LargeBinary)
    chats: Mapped[str] = mapped_column(default="")  # identifiants séparés par des virgules

class Publication(Base):
    __tablename__ = "publications"
    __table_args__ = (UniqueConstraint("anime_id", "episode", "chat_id", "kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    anime_id: Mapped[int] = mapped_column(ForeignKey("animes.id", ondelete="CASCADE"), index=True)
    episode: Mapped[int]
    chat_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(default="running")
    created: Mapped[datetime] = mapped_column(default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

async def init():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with Session.begin() as s:  # tâches interrompues : à vérifier puis relancer
        await s.execute(update(Publication).where(Publication.status == "running").values(status="failed"))

async def claim(anime_id: int, episode: int, chat_id: int, kind: str) -> int | None:
    """Réserve un envoi ; None s'il est déjà fait ou en cours."""
    async with Session.begin() as s:
        row = await s.scalar(select(Publication).filter_by(
            anime_id=anime_id, episode=episode, chat_id=chat_id, kind=kind))
        if row and row.status != "failed":
            return None
        if not row:
            row = Publication(anime_id=anime_id, episode=episode, chat_id=chat_id, kind=kind)
            s.add(row)
        row.status = "running"
        await s.flush()
        return row.id

class Schedule(Base):
    __tablename__ = "schedules"
    anime_id: Mapped[int] = mapped_column(ForeignKey("animes.id", ondelete="CASCADE"), primary_key=True)
    day: Mapped[int]
    hour: Mapped[str]
    episode: Mapped[int]

class Source(Base):
    __tablename__ = "sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(unique=True)

class Release(Base):
    __tablename__ = "releases"
    guid: Mapped[str] = mapped_column(primary_key=True)
    title: Mapped[str]
    link: Mapped[str]
