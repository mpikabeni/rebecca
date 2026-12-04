"""Boutons interactifs des utilisateurs (abonnements, fiches, notifications)."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, LinkPreviewOptions
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.formatter import build_info_card
from app.config import Settings
from app.database import repositories as repo
from app.database.models import Anime

logger = logging.getLogger(__name__)

router = Router(name="callbacks")
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def _anime_id(data: str | None) -> int | None:
    try:
        return int((data or "").split(":", 1)[1])
    except (IndexError, ValueError):
        return None


@router.callback_query(F.data.startswith("sub:"))
async def toggle_sub(cb: CallbackQuery, session: AsyncSession) -> None:
    anime_id = _anime_id(cb.data)
    user = await repo.get_user_by_tg(session, cb.from_user.id)
    anime = await session.get(Anime, anime_id) if anime_id else None
    if anime is None or user is None:
        await cb.answer("Anime introuvable.", show_alert=True)
        return
    subscribed = await repo.toggle_subscription(session, user.id, anime.id)
    await cb.answer("🔔 Abonnement activé" if subscribed else "🔕 Abonnement supprimé")
    if cb.message is not None:
        try:
            await cb.message.edit_reply_markup(reply_markup=kb.info_keyboard(anime, subscribed))
        except TelegramBadRequest:
            pass


@router.callback_query(F.data.startswith("info:"))
async def show_info(cb: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    anime_id = _anime_id(cb.data)
    user = await repo.get_user_by_tg(session, cb.from_user.id)
    anime = await session.get(Anime, anime_id) if anime_id else None
    if anime is None or user is None or cb.message is None:
        await cb.answer("Anime introuvable.", show_alert=True)
        return
    await cb.answer()
    subscribed = await repo.is_subscribed(session, user.id, anime.id)
    await cb.message.answer(
        build_info_card(anime, settings.tz),
        reply_markup=kb.info_keyboard(anime, subscribed),
        link_preview_options=NO_PREVIEW,
    )


@router.callback_query(F.data.startswith("unsub:"))
async def unsubscribe(cb: CallbackQuery, session: AsyncSession) -> None:
    anime_id = _anime_id(cb.data)
    user = await repo.get_user_by_tg(session, cb.from_user.id)
    if anime_id is None or user is None or cb.message is None:
        await cb.answer()
        return
    await repo.unsubscribe(session, user.id, anime_id)
    await cb.answer("🔕 Abonnement supprimé")
    subs = await repo.list_subscriptions(session, user.id)
    try:
        if subs:
            await cb.message.edit_reply_markup(reply_markup=kb.subscriptions_keyboard(subs))
        else:
            await cb.message.edit_text("Tu n'as plus aucun abonnement.")
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "notif:toggle")
async def toggle_notifications(cb: CallbackQuery, session: AsyncSession) -> None:
    user = await repo.get_user_by_tg(session, cb.from_user.id)
    if user is None or cb.message is None:
        await cb.answer()
        return
    enabled = not user.notifications_enabled
    await repo.set_notifications(session, user.id, enabled)
    await cb.answer("🔔 Annonces activées" if enabled else "🔕 Annonces désactivées")
    state = "activées ✅" if enabled else "désactivées ❌"
    try:
        await cb.message.edit_text(
            f"Annonces des <b>nouveaux animes</b> : {state}\n"
            "(Les abonnements par anime restent gérés via /mysubs.)",
            reply_markup=kb.notifications_keyboard(enabled),
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.in_({"stop:yes", "stop:no"}))
async def stop_all(cb: CallbackQuery, session: AsyncSession) -> None:
    if cb.message is None:
        await cb.answer()
        return
    if cb.data == "stop:no":
        await cb.answer("Annulé")
        text = "↩️ Rien n'a changé."
    else:
        user = await repo.get_user_by_tg(session, cb.from_user.id)
        if user is None:
            await cb.answer()
            return
        removed = await repo.unsubscribe_all(session, user.id)
        await repo.set_notifications(session, user.id, False)
        await cb.answer("🔕 Notifications arrêtées")
        text = (f"🔕 Terminé : annonces désactivées et {removed} abonnement(s) supprimé(s).\n"
                "Tu peux les réactiver avec /notifications.")
    try:
        await cb.message.edit_text(text)
    except TelegramBadRequest:
        pass
