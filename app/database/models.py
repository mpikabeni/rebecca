"""Modèles SQLAlchemy (PostgreSQL)."""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text,
    UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Admin(Base):
    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16), default="admin")  # super | admin
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64))
    first_name: Mapped[str | None] = mapped_column(String(128))
    language_code: Mapped[str | None] = mapped_column(String(16))
    notifications_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)  # a bloqué le bot sur Telegram
    access_status: Mapped[str] = mapped_column(
        String(12), default="none", server_default="none", index=True
    )  # none | pending | approved | rejected | blocked
    access_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Anime(Base):
    __tablename__ = "animes"

    id: Mapped[int] = mapped_column(primary_key=True)
    anilist_id: Mapped[int | None] = mapped_column(Integer, unique=True, index=True)
    mal_id: Mapped[int | None] = mapped_column(Integer, unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255))
    title_english: Mapped[str | None] = mapped_column(String(255))
    cover_url: Mapped[str | None] = mapped_column(Text)
    synopsis: Mapped[str | None] = mapped_column(Text)
    synopsis_fr: Mapped[str | None] = mapped_column(Text)
    start_date: Mapped[date | None] = mapped_column(Date, index=True)
    status: Mapped[str | None] = mapped_column(String(24))
    genres: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    score: Mapped[float | None] = mapped_column(Float)  # sur 10
    total_episodes: Mapped[int | None] = mapped_column(Integer)
    site_url: Mapped[str | None] = mapped_column(Text)
    watch_url: Mapped[str | None] = mapped_column(Text)  # lien OFFICIEL uniquement
    language: Mapped[str | None] = mapped_column(String(8))  # VF | VOSTFR, défini/vérifié par un admin
    popularity: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(16), default="anilist")  # anilist | jikan | manual
    locked: Mapped[bool] = mapped_column(Boolean, default=False)  # True = non écrasé par les API
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Episode(Base):
    __tablename__ = "episodes"
    __table_args__ = (UniqueConstraint("anime_id", "number", name="uq_episode_anime_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    anime_id: Mapped[int] = mapped_column(ForeignKey("animes.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    air_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    anime: Mapped[Anime] = relationship(lazy="joined")


class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    title: Mapped[str] = mapped_column(String(255))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    genres: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)  # vide = catégories globales
    owner_id: Mapped[int | None] = mapped_column(BigInteger, index=True)  # None = chaîne des admins
    tag: Mapped[str | None] = mapped_column(String(64))  # ex : @AnimeGalleryFR
    name_template: Mapped[str | None] = mapped_column(Text)  # ex : [{tag}] {title} EP{ep2} S{season} {lang}
    send_mode: Mapped[str] = mapped_column(String(12), default="video", server_default="video")  # video | document | both
    thumbnail: Mapped[bytes | None] = mapped_column(LargeBinary)  # JPEG ≤ 200 Ko, ≤ 320 px
    default_lang: Mapped[str | None] = mapped_column(String(8))  # VF | VOSTFR | None
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Publication(Base):
    __tablename__ = "publications"
    __table_args__ = (
        # Anti-doublon : un épisode ne peut être publié qu'une fois par canal
        Index(
            "uq_pub_channel_episode", "channel_id", "episode_id", unique=True,
            postgresql_where=text("episode_id IS NOT NULL"),
        ),
        # Anti-doublon : une annonce « nouvel anime » par canal et par anime
        Index(
            "uq_pub_channel_new_anime", "channel_id", "anime_id", unique=True,
            postgresql_where=text("kind = 'new_anime'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    anime_id: Mapped[int] = mapped_column(ForeignKey("animes.id", ondelete="CASCADE"), index=True)
    episode_id: Mapped[int | None] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"))
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))  # episode | new_anime | manual | file
    label: Mapped[str | None] = mapped_column(String(255))  # nom affiché des envois de fichiers
    status: Mapped[str] = mapped_column(String(16), default="sent")  # sent | deleted
    has_photo: Mapped[bool] = mapped_column(Boolean, default=True)
    custom_caption: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    anime: Mapped[Anime] = relationship(lazy="joined")
    episode: Mapped[Episode | None] = relationship(lazy="joined")
    channel: Mapped[Channel] = relationship(lazy="joined")


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (UniqueConstraint("user_id", "anime_id", name="uq_subscription_user_anime"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    anime_id: Mapped[int] = mapped_column(ForeignKey("animes.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    anime: Mapped[Anime] = relationship(lazy="joined")


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class ApiSource(Base):
    __tablename__ = "api_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16))  # anilist | jikan
    base_url: Mapped[str] = mapped_column(Text)
    api_key: Mapped[str | None] = mapped_column(Text)  # jamais affichée dans le bot ni dans les logs
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)  # plus petit = prioritaire
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NyaaRelease(Base):
    """Fiche RSS Nyaa déjà signalée (métadonnées seulement, sans fichier torrent)."""
    __tablename__ = "nyaa_releases"

    id: Mapped[int] = mapped_column(primary_key=True)
    guid: Mapped[str] = mapped_column(String(1024), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(500))
    page_url: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    source: Mapped[str] = mapped_column(String(32), default="unknown", index=True)
    language: Mapped[str] = mapped_column(String(12), default="UNKNOWN", index=True)  # VF | VOSTFR | UNKNOWN


class ChannelAnimePreference(Base):
    """Choix par destination : anime et langue à inclure dans le planning."""
    __tablename__ = "channel_anime_preferences"
    __table_args__ = (UniqueConstraint("channel_id", "anime_id", "language", name="uq_channel_anime_language"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    anime_id: Mapped[int] = mapped_column(ForeignKey("animes.id", ondelete="CASCADE"), index=True)
    language: Mapped[str] = mapped_column(String(12))  # VF | VOSTFR
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
