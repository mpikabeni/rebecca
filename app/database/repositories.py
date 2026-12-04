"""Accès aux données : toutes les requêtes SQL du bot."""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Sequence

from sqlalchemy import and_, delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import DEFAULT_SETTINGS
from app.database.models import (
    Admin, Anime, ApiSource, Channel, Episode, Publication, Setting, Subscription, User,
)
from app.services.schemas import AnimeData

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------------
# Initialisation
# ----------------------------------------------------------------------------
async def seed_defaults(session: AsyncSession, super_admin_ids: Sequence[int]) -> None:
    for name, kind, url in (
        ("AniList", "anilist", "https://graphql.anilist.co"),
        ("Jikan", "jikan", "https://api.jikan.moe/v4"),
    ):
        found = (await session.execute(select(ApiSource.id).where(ApiSource.name == name))).first()
        if not found:
            session.add(ApiSource(name=name, kind=kind, base_url=url, enabled=True, priority=10))
    for telegram_id in super_admin_ids:
        await session.execute(
            pg_insert(Admin).values(telegram_id=telegram_id, role="super")
            .on_conflict_do_nothing(index_elements=["telegram_id"])
        )
    for key, value in DEFAULT_SETTINGS.items():
        await session.execute(
            pg_insert(Setting).values(key=key, value=value).on_conflict_do_nothing(index_elements=["key"])
        )


# ----------------------------------------------------------------------------
# Paramètres
# ----------------------------------------------------------------------------
async def get_setting(session: AsyncSession, key: str) -> str:
    row = await session.get(Setting, key)
    return row.value if row is not None else DEFAULT_SETTINGS.get(key, "")


async def get_all_settings(session: AsyncSession) -> dict[str, str]:
    rows = (await session.execute(select(Setting))).scalars().all()
    data = dict(DEFAULT_SETTINGS)
    data.update({row.key: row.value for row in rows})
    return data


async def set_setting(session: AsyncSession, key: str, value: str) -> None:
    await session.execute(
        pg_insert(Setting).values(key=key, value=value)
        .on_conflict_do_update(index_elements=["key"], set_={"value": value})
    )


# ----------------------------------------------------------------------------
# Utilisateurs & abonnements
# ----------------------------------------------------------------------------
async def touch_user(session: AsyncSession, tg_user: Any) -> None:
    now = datetime.now().astimezone()
    values = dict(
        telegram_id=tg_user.id,
        username=tg_user.username,
        first_name=tg_user.first_name,
        language_code=tg_user.language_code,
        last_seen=now,
    )
    await session.execute(
        pg_insert(User).values(**values).on_conflict_do_update(
            index_elements=["telegram_id"],
            set_={
                "username": tg_user.username,
                "first_name": tg_user.first_name,
                "language_code": tg_user.language_code,
                "last_seen": now,
                "is_blocked": False,
            },
        )
    )


async def get_user_by_tg(session: AsyncSession, telegram_id: int) -> User | None:
    return (await session.execute(select(User).where(User.telegram_id == telegram_id))).scalar_one_or_none()


async def set_notifications(session: AsyncSession, user_id: int, enabled: bool) -> None:
    await session.execute(update(User).where(User.id == user_id).values(notifications_enabled=enabled))


async def get_access(session: AsyncSession, telegram_id: int) -> str:
    user = await get_user_by_tg(session, telegram_id)
    return user.access_status if user else "none"


async def set_access(session: AsyncSession, telegram_id: int, status: str) -> User | None:
    """Change le statut d'accès. Retourne l'utilisateur, ou None s'il est inconnu."""
    user = await get_user_by_tg(session, telegram_id)
    if user is None:
        return None
    user.access_status = status
    user.access_updated_at = datetime.now().astimezone()
    return user


async def grant_access_by_id(session: AsyncSession, telegram_id: int) -> None:
    """Pré-approuve un utilisateur (même s'il n'a jamais écrit au bot)."""
    now = datetime.now().astimezone()
    await session.execute(
        pg_insert(User).values(telegram_id=telegram_id, access_status="approved", access_updated_at=now)
        .on_conflict_do_update(
            index_elements=["telegram_id"], set_={"access_status": "approved", "access_updated_at": now}
        )
    )


async def count_users_by_access(session: AsyncSession, status: str) -> int:
    return (await session.execute(select(func.count(User.id)).where(User.access_status == status))).scalar_one()


async def list_users_by_access(session: AsyncSession, status: str, limit: int, offset: int) -> list[User]:
    stmt = (
        select(User).where(User.access_status == status)
        .order_by(User.access_updated_at.desc().nullslast(), User.id.desc()).limit(limit).offset(offset)
    )
    return list((await session.execute(stmt)).scalars().all())


async def deactivate_user_channels(session: AsyncSession, owner_id: int) -> None:
    await session.execute(update(Channel).where(Channel.owner_id == owner_id).values(active=False))


async def all_admin_ids(session: AsyncSession, super_ids: Sequence[int]) -> list[int]:
    ids = set(super_ids)
    ids.update(a.telegram_id for a in await list_admins(session))
    return sorted(ids)


async def mark_user_blocked(session: AsyncSession, user_id: int) -> None:
    await session.execute(update(User).where(User.id == user_id).values(is_blocked=True))


async def is_subscribed(session: AsyncSession, user_id: int, anime_id: int) -> bool:
    stmt = select(Subscription.id).where(Subscription.user_id == user_id, Subscription.anime_id == anime_id)
    return (await session.execute(stmt)).first() is not None


async def subscribe(session: AsyncSession, user_id: int, anime_id: int) -> bool:
    """Retourne True si l'abonnement vient d'être créé."""
    result = await session.execute(
        pg_insert(Subscription).values(user_id=user_id, anime_id=anime_id)
        .on_conflict_do_nothing(constraint="uq_subscription_user_anime")
        .returning(Subscription.id)
    )
    return result.scalar_one_or_none() is not None


async def unsubscribe(session: AsyncSession, user_id: int, anime_id: int) -> None:
    await session.execute(
        delete(Subscription).where(Subscription.user_id == user_id, Subscription.anime_id == anime_id)
    )


async def toggle_subscription(session: AsyncSession, user_id: int, anime_id: int) -> bool:
    """Bascule l'abonnement. Retourne l'état final (True = abonné)."""
    if await is_subscribed(session, user_id, anime_id):
        await unsubscribe(session, user_id, anime_id)
        return False
    await subscribe(session, user_id, anime_id)
    return True


async def list_subscriptions(session: AsyncSession, user_id: int) -> list[Subscription]:
    stmt = select(Subscription).where(Subscription.user_id == user_id).order_by(Subscription.created_at.desc())
    return list((await session.execute(stmt)).scalars().all())


async def count_subscriptions(session: AsyncSession, user_id: int) -> int:
    stmt = select(func.count(Subscription.id)).where(Subscription.user_id == user_id)
    return (await session.execute(stmt)).scalar_one()


async def unsubscribe_all(session: AsyncSession, user_id: int) -> int:
    result = await session.execute(delete(Subscription).where(Subscription.user_id == user_id))
    return result.rowcount or 0


async def search_animes(session: AsyncSession, text: str, limit: int = 8) -> list[Anime]:
    """Recherche par titre (romaji ou anglais) dans la base locale, les plus populaires d'abord."""
    pattern = "%" + text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    stmt = (
        select(Anime)
        .where(Anime.title.ilike(pattern, escape="\\") | Anime.title_english.ilike(pattern, escape="\\"))
        .order_by(Anime.popularity.desc(), Anime.id.desc()).limit(limit)
    )
    return list((await session.execute(stmt)).scalars().all())


async def latest_animes(session: AsyncSession, limit: int = 10) -> list[Anime]:
    """Animes des dernières publications (un seul résultat par anime)."""
    last = func.max(Publication.published_at)
    ids = (
        await session.execute(
            select(Publication.anime_id).where(Publication.status == "sent")
            .group_by(Publication.anime_id).order_by(last.desc()).limit(limit)
        )
    ).scalars().all()
    if not ids:
        return []
    found = {a.id: a for a in (await session.execute(select(Anime).where(Anime.id.in_(ids)))).scalars().all()}
    return [found[i] for i in ids if i in found]


async def subscribers_of_anime(session: AsyncSession, anime_id: int, approved_only: bool = False) -> list[User]:
    stmt = (
        select(User).join(Subscription, Subscription.user_id == User.id)
        .where(Subscription.anime_id == anime_id, User.is_blocked.is_(False))
    )
    if approved_only:
        stmt = stmt.where(User.access_status == "approved")
    return list((await session.execute(stmt)).scalars().all())


async def global_subscribers(session: AsyncSession, approved_only: bool = False) -> list[User]:
    stmt = select(User).where(User.notifications_enabled.is_(True), User.is_blocked.is_(False))
    if approved_only:
        stmt = stmt.where(User.access_status == "approved")
    return list((await session.execute(stmt)).scalars().all())


# ----------------------------------------------------------------------------
# Administrateurs
# ----------------------------------------------------------------------------
async def is_admin(session: AsyncSession, telegram_id: int, super_ids: Sequence[int]) -> bool:
    if telegram_id in super_ids:
        return True
    stmt = select(Admin.id).where(Admin.telegram_id == telegram_id)
    return (await session.execute(stmt)).first() is not None


async def list_admins(session: AsyncSession) -> list[Admin]:
    return list((await session.execute(select(Admin).order_by(Admin.created_at))).scalars().all())


async def add_admin(session: AsyncSession, telegram_id: int) -> bool:
    result = await session.execute(
        pg_insert(Admin).values(telegram_id=telegram_id, role="admin")
        .on_conflict_do_nothing(index_elements=["telegram_id"]).returning(Admin.id)
    )
    return result.scalar_one_or_none() is not None


async def remove_admin(session: AsyncSession, telegram_id: int) -> None:
    await session.execute(delete(Admin).where(Admin.telegram_id == telegram_id, Admin.role != "super"))


# ----------------------------------------------------------------------------
# Sources API
# ----------------------------------------------------------------------------
async def list_api_sources(session: AsyncSession, enabled_only: bool = False) -> list[ApiSource]:
    stmt = select(ApiSource).order_by(ApiSource.priority, ApiSource.id)
    if enabled_only:
        stmt = stmt.where(ApiSource.enabled.is_(True))
    return list((await session.execute(stmt)).scalars().all())


async def add_api_source(
    session: AsyncSession, name: str, kind: str, base_url: str, api_key: str | None
) -> ApiSource | None:
    if (await session.execute(select(ApiSource.id).where(ApiSource.name == name))).first():
        return None
    source = ApiSource(name=name, kind=kind, base_url=base_url.rstrip("/"), api_key=api_key, priority=50)
    session.add(source)
    await session.flush()
    return source


async def toggle_api_source(session: AsyncSession, source_id: int) -> None:
    source = await session.get(ApiSource, source_id)
    if source:
        source.enabled = not source.enabled


async def delete_api_source(session: AsyncSession, source_id: int) -> None:
    await session.execute(delete(ApiSource).where(ApiSource.id == source_id))


# ----------------------------------------------------------------------------
# Canaux
# ----------------------------------------------------------------------------
async def add_channel(session: AsyncSession, chat_id: int, title: str) -> tuple[Channel, bool]:
    existing = (await session.execute(select(Channel).where(Channel.chat_id == chat_id))).scalar_one_or_none()
    if existing:
        existing.title = title
        return existing, False
    channel = Channel(chat_id=chat_id, title=title, active=True, genres=[])
    session.add(channel)
    await session.flush()
    return channel, True


async def count_user_channels(session: AsyncSession, owner_id: int) -> int:
    return (await session.execute(select(func.count(Channel.id)).where(Channel.owner_id == owner_id))).scalar_one()


async def list_user_channels(session: AsyncSession, owner_id: int) -> list[Channel]:
    stmt = select(Channel).where(Channel.owner_id == owner_id).order_by(Channel.id)
    return list((await session.execute(stmt)).scalars().all())


async def get_channel_by_chat(session: AsyncSession, chat_id: int) -> Channel | None:
    return (await session.execute(select(Channel).where(Channel.chat_id == chat_id))).scalar_one_or_none()


async def add_user_channel(
    session: AsyncSession, owner_id: int, chat_id: int, title: str, tag: str, template: str
) -> Channel:
    channel = Channel(
        chat_id=chat_id, title=title, active=True, genres=[], owner_id=owner_id,
        tag=tag, name_template=template, send_mode="video",
    )
    session.add(channel)
    await session.flush()
    return channel


async def get_channel(session: AsyncSession, channel_id: int) -> Channel | None:
    return await session.get(Channel, channel_id)


async def list_channels(session: AsyncSession, active_only: bool = False) -> list[Channel]:
    stmt = select(Channel).order_by(Channel.id)
    if active_only:
        stmt = stmt.where(Channel.active.is_(True))
    return list((await session.execute(stmt)).scalars().all())


async def toggle_channel(session: AsyncSession, channel_id: int) -> None:
    channel = await session.get(Channel, channel_id)
    if channel:
        channel.active = not channel.active


async def set_channel_active(session: AsyncSession, channel_id: int, active: bool) -> None:
    await session.execute(update(Channel).where(Channel.id == channel_id).values(active=active))


async def delete_channel(session: AsyncSession, channel_id: int) -> None:
    await session.execute(delete(Channel).where(Channel.id == channel_id))


async def set_channel_genres(session: AsyncSession, channel_id: int, genres: list[str]) -> None:
    await session.execute(update(Channel).where(Channel.id == channel_id).values(genres=genres))


# ----------------------------------------------------------------------------
# Animes
# ----------------------------------------------------------------------------
async def find_anime(session: AsyncSession, anilist_id: int | None, mal_id: int | None) -> Anime | None:
    if anilist_id:
        found = (await session.execute(select(Anime).where(Anime.anilist_id == anilist_id))).scalar_one_or_none()
        if found:
            return found
    if mal_id:
        return (await session.execute(select(Anime).where(Anime.mal_id == mal_id))).scalar_one_or_none()
    return None


_UPDATABLE_FIELDS = (
    "title", "title_english", "cover_url", "synopsis", "start_date", "genres",
    "total_episodes", "site_url", "watch_url",
)


async def upsert_anime(session: AsyncSession, data: AnimeData) -> tuple[Anime, bool]:
    """Crée ou met à jour un anime. Retourne (anime, créé?)."""
    anime = await find_anime(session, data.anilist_id, data.mal_id)
    if anime is None:
        anime = Anime(
            anilist_id=data.anilist_id, mal_id=data.mal_id, title=data.title,
            title_english=data.title_english, cover_url=data.cover_url, synopsis=data.synopsis,
            start_date=data.start_date, status=data.status, genres=list(data.genres),
            score=data.score, total_episodes=data.total_episodes, site_url=data.site_url,
            watch_url=data.watch_url, popularity=data.popularity, source=data.source,
        )
        session.add(anime)
        await session.flush()
        return anime, True

    # Champs « vivants » : toujours rafraîchis
    if data.status:
        anime.status = data.status
    if data.score is not None:
        anime.score = data.score
    if data.popularity:
        anime.popularity = data.popularity
    # Identifiants croisés (sans casser les contraintes d'unicité)
    if data.anilist_id and not anime.anilist_id:
        if not (await session.execute(select(Anime.id).where(Anime.anilist_id == data.anilist_id))).first():
            anime.anilist_id = data.anilist_id
    if data.mal_id and not anime.mal_id:
        if not (await session.execute(select(Anime.id).where(Anime.mal_id == data.mal_id))).first():
            anime.mal_id = data.mal_id
    # Champs descriptifs : seulement si l'admin n'a pas verrouillé la fiche
    if not anime.locked:
        for name in _UPDATABLE_FIELDS:
            value = getattr(data, name)
            if value not in (None, "", []):
                setattr(anime, name, list(value) if name == "genres" else value)
    return anime, False


async def create_manual_anime(
    session: AsyncSession, *, title: str, synopsis: str | None, cover_url: str | None,
    start_date: date | None, genres: list[str], watch_url: str | None,
) -> Anime:
    status = "NOT_YET_RELEASED" if (start_date and start_date > date.today()) else "RELEASING"
    anime = Anime(
        title=title, synopsis=synopsis, cover_url=cover_url, start_date=start_date,
        genres=genres, watch_url=watch_url, status=status, source="manual", locked=True,
    )
    session.add(anime)
    await session.flush()
    return anime


async def find_or_create_manual_anime(session: AsyncSession, title: str) -> Anime:
    """Retrouve un anime par titre (insensible à la casse) ou crée une fiche manuelle minimale."""
    found = (
        await session.execute(select(Anime).where(func.lower(Anime.title) == title.lower()).limit(1))
    ).scalars().first()
    if found:
        return found
    return await create_manual_anime(
        session, title=title, synopsis=None, cover_url=None, start_date=None, genres=[], watch_url=None
    )


async def add_file_publication(
    session: AsyncSession, anime_id: int, channel_id: int, message_id: int, label: str
) -> Publication:
    pub = Publication(
        anime_id=anime_id, episode_id=None, channel_id=channel_id, message_id=message_id,
        kind="file", has_photo=True, label=label[:255],
    )
    session.add(pub)
    await session.flush()
    return pub


async def set_anime_language(session: AsyncSession, anime_id: int, language: str | None) -> None:
    await session.execute(update(Anime).where(Anime.id == anime_id).values(language=language))


# ----------------------------------------------------------------------------
# Épisodes
# ----------------------------------------------------------------------------
async def get_or_create_episode(
    session: AsyncSession, anime_id: int, number: int, air_date: datetime
) -> tuple[Episode, bool]:
    result = await session.execute(
        pg_insert(Episode).values(anime_id=anime_id, number=number, air_date=air_date)
        .on_conflict_do_nothing(index_elements=["anime_id", "number"]).returning(Episode.id)
    )
    created = result.scalar_one_or_none() is not None
    episode = (
        await session.execute(select(Episode).where(Episode.anime_id == anime_id, Episode.number == number))
    ).scalar_one()
    return episode, created


# ----------------------------------------------------------------------------
# Publications
# ----------------------------------------------------------------------------
async def pending_episodes(
    session: AsyncSession, channel_id: int, since: datetime, genres: list[str], limit: int
) -> list[Episode]:
    """Épisodes récents jamais publiés sur ce canal (les épisodes 1 déjà annoncés sont ignorés)."""
    already = exists().where(Publication.episode_id == Episode.id, Publication.channel_id == channel_id)
    announced = exists().where(
        Publication.anime_id == Episode.anime_id,
        Publication.channel_id == channel_id,
        Publication.kind == "new_anime",
    )
    stmt = (
        select(Episode).join(Anime, Anime.id == Episode.anime_id)
        .where(Episode.air_date >= since, ~already, ~and_(Episode.number == 1, announced))
    )
    if genres:
        stmt = stmt.where(Anime.genres.overlap(genres))
    stmt = stmt.order_by(Episode.air_date.asc()).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def pending_new_animes(
    session: AsyncSession, channel_id: int, since_date: date, genres: list[str], limit: int
) -> list[Anime]:
    announced = exists().where(
        Publication.anime_id == Anime.id, Publication.channel_id == channel_id, Publication.kind == "new_anime"
    )
    stmt = select(Anime).where(Anime.source != "manual", Anime.start_date >= since_date, ~announced)
    if genres:
        stmt = stmt.where(Anime.genres.overlap(genres))
    stmt = stmt.order_by(Anime.popularity.desc()).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def episode_published(session: AsyncSession, channel_id: int, episode_id: int) -> bool:
    stmt = select(Publication.id).where(Publication.channel_id == channel_id, Publication.episode_id == episode_id)
    return (await session.execute(stmt)).first() is not None


async def list_publications(session: AsyncSession, limit: int, offset: int) -> list[Publication]:
    stmt = (
        select(Publication).where(Publication.status == "sent")
        .order_by(Publication.published_at.desc()).limit(limit).offset(offset)
    )
    return list((await session.execute(stmt)).scalars().all())


async def count_publications(session: AsyncSession) -> int:
    stmt = select(func.count(Publication.id)).where(Publication.status == "sent")
    return (await session.execute(stmt)).scalar_one()


async def get_publication(session: AsyncSession, publication_id: int) -> Publication | None:
    return await session.get(Publication, publication_id)


# ----------------------------------------------------------------------------
# Statistiques
# ----------------------------------------------------------------------------
async def _count(session: AsyncSession, stmt: Any) -> int:
    return (await session.execute(stmt)).scalar_one()


async def get_stats(session: AsyncSession, since_24h: datetime, since_7d: datetime) -> dict[str, Any]:
    sent = Publication.status == "sent"
    by_kind_rows = (
        await session.execute(
            select(Publication.kind, func.count(Publication.id)).where(sent).group_by(Publication.kind)
        )
    ).all()
    return {
        "users": await _count(session, select(func.count(User.id))),
        "subscribers": await _count(
            session,
            select(func.count(User.id)).where(User.notifications_enabled.is_(True), User.is_blocked.is_(False)),
        ),
        "subscriptions": await _count(session, select(func.count(Subscription.id))),
        "animes": await _count(session, select(func.count(Anime.id))),
        "episodes": await _count(session, select(func.count(Episode.id))),
        "channels": await _count(session, select(func.count(Channel.id))),
        "channels_active": await _count(session, select(func.count(Channel.id)).where(Channel.active.is_(True))),
        "pubs_total": await _count(session, select(func.count(Publication.id)).where(sent)),
        "pubs_24h": await _count(
            session, select(func.count(Publication.id)).where(sent, Publication.published_at >= since_24h)
        ),
        "pubs_7d": await _count(
            session, select(func.count(Publication.id)).where(sent, Publication.published_at >= since_7d)
        ),
        "pubs_deleted": await _count(
            session, select(func.count(Publication.id)).where(Publication.status == "deleted")
        ),
        "by_kind": {kind: count for kind, count in by_kind_rows},
    }
