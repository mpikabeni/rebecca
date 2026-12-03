"""Demandes d'accès au bot : l'utilisateur demande, les administrateurs acceptent ou refusent."""
from __future__ import annotations

import html
import logging

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.middlewares import AdminMiddleware
from app.bot.texts import access_prompt
from app.config import Settings
from app.database import repositories as repo

logger = logging.getLogger(__name__)
esc = html.escape

# --- côté utilisateur : « 📨 Demander l'accès » (autorisé même sans accès par AccessMiddleware)
user_router = Router(name="access_user")
user_router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)

# --- côté administrateur : boutons Accepter / Refuser / Bloquer reçus en notification
admin_router = Router(name="access_admin")
admin_router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
admin_router.callback_query.middleware(AdminMiddleware())

_TARGETS = {"ok": "approved", "no": "rejected", "ban": "blocked"}
_USER_MESSAGES = {
    "approved": "✅ <b>Ta demande a été acceptée !</b>\nEnvoie /start pour commencer.",
    "rejected": "❌ Ta demande d'accès a été refusée.",
}


async def apply_decision(bot: Bot, session: AsyncSession, telegram_id: int, target: str) -> bool:
    """Applique une décision d'accès et prévient l'utilisateur. False si l'utilisateur est inconnu."""
    user = await repo.set_access(session, telegram_id, target)
    if user is None:
        return False
    if target != "approved":  # accès retiré : ses chaînes personnelles sont mises en pause
        await repo.deactivate_user_channels(session, telegram_id)
    logger.info("Accès de %s -> %s", telegram_id, target)
    message = _USER_MESSAGES.get(target)
    if message:
        try:
            await bot.send_message(telegram_id, message)
        except TelegramAPIError as exc:
            logger.warning("Impossible de prévenir l'utilisateur %s : %s", telegram_id, exc)
    return True


@user_router.callback_query(F.data == "acc:request")
async def request_access(cb: CallbackQuery, session: AsyncSession, bot: Bot, settings: Settings) -> None:
    status = await repo.get_access(session, cb.from_user.id)
    if status == "approved":
        await cb.answer("Tu as déjà accès au bot. Envoie /start.", show_alert=True)
        return
    if status != "none":
        text, _ = access_prompt(status)
        await cb.answer("Demande déjà traitée ou en cours." if status == "pending" else "Accès refusé.", show_alert=True)
        return
    await repo.set_access(session, cb.from_user.id, "pending")
    await session.commit()
    await cb.answer("📨 Demande envoyée !")
    text, _ = access_prompt("pending")
    try:
        await cb.message.edit_text(text)  # type: ignore[union-attr]
    except TelegramAPIError:
        pass

    user = cb.from_user
    identity = esc(user.full_name) + (f" (@{esc(user.username)})" if user.username else "")
    notification = (
        "🔔 <b>Nouvelle demande d'accès</b>\n\n"
        f"👤 {identity}\n🆔 <code>{user.id}</code>\n\nAccepter cet utilisateur ?"
    )
    for admin_id in await repo.all_admin_ids(session, settings.super_admin_ids):
        try:
            await bot.send_message(admin_id, notification, reply_markup=kb.access_request_keyboard(user.id))
        except TelegramAPIError as exc:
            logger.warning("Impossible de prévenir l'admin %s : %s", admin_id, exc)


@admin_router.callback_query(F.data.regexp(r"^acc:(ok|no|ban):\d+$"))
async def decide(cb: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    _, action, raw_id = (cb.data or "").split(":")
    telegram_id, target = int(raw_id), _TARGETS[action]
    current = await repo.get_access(session, telegram_id)
    if current == target:
        await cb.answer("Déjà traité.", show_alert=True)
        return
    if not await apply_decision(bot, session, telegram_id, target):
        await cb.answer("Utilisateur introuvable.", show_alert=True)
        return
    await cb.answer("Enregistré")
    labels = {"approved": "✅ Accepté", "rejected": "❌ Refusé", "blocked": "🚫 Bloqué"}
    try:
        await cb.message.edit_text(  # type: ignore[union-attr]
            f"{cb.message.html_text}\n\n<b>{labels[target]}</b> par {esc(cb.from_user.full_name)}",  # type: ignore[union-attr]
            reply_markup=None,
        )
    except TelegramAPIError:
        pass
