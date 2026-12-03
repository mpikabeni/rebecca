"""Middlewares : session DB par update, suivi des utilisateurs, protection admin."""
from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, Update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.texts import access_prompt
from app.database import repositories as repo
from app.utils import as_bool

logger = logging.getLogger(__name__)


class DbSessionMiddleware(BaseMiddleware):
    """Ouvre une session SQLAlchemy par update ; commit si tout s'est bien passé."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = session_factory

    async def __call__(
        self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject, data: dict[str, Any],
    ) -> Any:
        async with self._factory() as session:
            data["session"] = session
            try:
                result = await handler(event, data)
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise


class UserTrackingMiddleware(BaseMiddleware):
    """Enregistre / met à jour chaque utilisateur qui interagit avec le bot."""

    async def __call__(
        self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject, data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        session: AsyncSession | None = data.get("session")
        if user is not None and not user.is_bot and session is not None:
            try:
                await repo.touch_user(session, user)
            except Exception:  # noqa: BLE001 — ne jamais bloquer une update pour ça
                logger.exception("Impossible d'enregistrer l'utilisateur %s", user.id)
        return await handler(event, data)


class AdminMiddleware(BaseMiddleware):
    """Laisse passer uniquement les administrateurs ; journalise les tentatives non autorisées."""

    async def __call__(
        self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject, data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        session: AsyncSession = data["session"]
        settings = data["settings"]
        if user is not None and await repo.is_admin(session, user.id, settings.super_admin_ids):
            data["is_super"] = user.id in settings.super_admin_ids
            return await handler(event, data)

        logger.warning("Accès admin refusé : user_id=%s", user.id if user else None)
        if isinstance(event, CallbackQuery):
            await event.answer("⛔ Accès refusé", show_alert=True)
        elif isinstance(event, Message):
            await event.answer("⛔ Accès refusé.")
        return None


class AccessMiddleware(BaseMiddleware):
    """Porte d'accès : seuls les administrateurs et les utilisateurs approuvés peuvent utiliser le bot.

    Les autres reçoivent un message les invitant à demander l'accès (seul le bouton « Demander l'accès »
    est autorisé). Désactivable depuis le panneau admin (🔐 Accès).
    """

    async def __call__(
        self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject, data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None or user.is_bot or not isinstance(event, Update):
            return await handler(event, data)
        message, callback = event.message, event.callback_query
        if message is None and callback is None:
            return await handler(event, data)
        chat = message.chat if message else (callback.message.chat if callback and callback.message else None)
        if chat is not None and chat.type != "private":
            return await handler(event, data)

        session: AsyncSession = data["session"]
        settings = data["settings"]
        row = await repo.get_user_by_tg(session, user.id)
        status = row.access_status if row else "none"

        if await repo.is_admin(session, user.id, settings.super_admin_ids):
            if row is not None and status != "approved":
                await repo.set_access(session, user.id, "approved")
            return await handler(event, data)
        if status == "approved" or not as_bool(await repo.get_setting(session, "require_access")):
            return await handler(event, data)
        if callback is not None and callback.data == "acc:request":
            return await handler(event, data)

        text, markup = access_prompt(status)
        try:
            if callback is not None:
                await callback.answer("🔒 Accès réservé")
                if callback.message is not None and status == "none":
                    await callback.message.answer(text, reply_markup=markup)
            elif message is not None:
                await message.answer(text, reply_markup=markup)
        except Exception:  # noqa: BLE001
            logger.exception("Impossible d'envoyer le message d'accès à %s", user.id)
        return None
