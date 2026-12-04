"""Planning hebdomadaire et préférences anime/langue par destination Telegram."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html import escape

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.config import Settings
from app.database import repositories as repo
from app.database.models import Channel, Episode
from app.services.publisher import Publisher

router = Router(name="planning")
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)


def _day_label(value: datetime, tz) -> str:
    local = value.astimezone(tz)
    days = ("Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche")
    return f"{days[local.weekday()]} {local:%d/%m}"


async def _owned_channels(session: AsyncSession, telegram_id: int) -> list[Channel]:
    return await repo.list_user_channels(session, telegram_id)


async def _show_channels(target: Message | CallbackQuery, session: AsyncSession, telegram_id: int) -> None:
    channels = await _owned_channels(session, telegram_id)
    text = (
        "📅 <b>Planning des 7 prochains jours</b>\n\nChoisis le canal ou groupe à configurer."
        if channels else
        "📅 <b>Planning hebdomadaire</b>\n\nTu dois d'abord ajouter un canal ou un groupe avec /mychannels."
    )
    markup = kb.planning_channels_menu(channels)
    if isinstance(target, CallbackQuery):
        await target.message.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


async def _show_schedule(
    target: Message | CallbackQuery, session: AsyncSession, telegram_id: int,
    channel_id: int, settings: Settings,
) -> None:
    channel = await repo.get_channel(session, channel_id)
    if channel is None or channel.owner_id != telegram_id:
        if isinstance(target, CallbackQuery):
            await target.answer("Cette destination ne t'appartient pas.", show_alert=True)
        else:
            await target.answer("Destination introuvable.")
        return

    now = datetime.now(timezone.utc)
    until = now + timedelta(days=7)
    result = await session.execute(
        select(Episode).where(Episode.air_date >= now, Episode.air_date <= until)
        .order_by(Episode.air_date.asc()).limit(40)
    )
    episodes = list(result.scalars().all())
    preferences = await repo.list_channel_preferences(session, channel.id)

    if not episodes:
        text = (
            f"📅 <b>Planning de {escape(channel.title)}</b>\n\n"
            "Aucun horaire d'épisode n'est actuellement disponible pour les 7 prochains jours.\n"
            "Le planning est actualisé automatiquement toutes les 6 heures depuis AniList."
        )
        markup = kb.planning_back_menu()
    else:
        grouped: dict[str, list[Episode]] = defaultdict(list)
        for episode in episodes:
            grouped[_day_label(episode.air_date, settings.tz)].append(episode)
        lines = [f"📅 <b>Planning de {escape(channel.title)}</b>", "", "Choisis VF et/ou VOSTFR pour chaque anime."]
        local_today = now.astimezone(settings.tz).date()
        day_names = ("Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche")
        for offset in range(7):
            day_date = local_today + timedelta(days=offset)
            day = f"{day_names[day_date.weekday()]} {day_date:%d/%m}"
            lines.append(f"\n<b>— {escape(day)} —</b>")
            items = grouped.get(day, [])
            if not items:
                lines.append("• Aucune sortie annoncée")
            for ep in items:
                local_time = ep.air_date.astimezone(settings.tz).strftime("%H:%M")
                lines.append(f"• {escape(ep.anime.title)} — EP{ep.number:02d} à {local_time}")
        lines.append("\nHoraires officiels de diffusion annoncés ; l'heure de disponibilité des releases VF/VOSTFR peut être différente.")
        text = "\n".join(lines)[:3900]
        markup = kb.planning_schedule_menu(episodes, preferences, channel.id)

    if isinstance(target, CallbackQuery):
        await target.message.edit_text(text, reply_markup=markup)
    else:
        await target.answer(text, reply_markup=markup)


@router.message(Command("planning"))
async def planning_command(message: Message, session: AsyncSession, publisher: Publisher, settings: Settings) -> None:
    # Déclenche un rafraîchissement immédiat afin que le premier affichage ne soit pas vide.
    try:
        await publisher.refresh_weekly_schedule()
    except Exception:
        pass
    await _show_channels(message, session, message.from_user.id)


@router.callback_query(F.data == "pl:list")
async def planning_list(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer()
    await _show_channels(cb, session, cb.from_user.id)


@router.callback_query(F.data.startswith("pl:channel:"))
async def planning_channel(cb: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    await cb.answer()
    try:
        channel_id = int(cb.data.split(":")[2])
    except (ValueError, IndexError):
        return
    await _show_schedule(cb, session, cb.from_user.id, channel_id, settings)


@router.callback_query(F.data.startswith("pl:anime:"))
async def planning_anime_label(cb: CallbackQuery) -> None:
    await cb.answer("Choisis VF, VOSTFR ou les deux sur les boutons juste en dessous.")


@router.callback_query(F.data.startswith("pl:toggle:"))
async def planning_toggle(cb: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    try:
        _, _, channel_raw, anime_raw, language = cb.data.split(":", 4)
        channel_id, anime_id = int(channel_raw), int(anime_raw)
    except (ValueError, IndexError):
        await cb.answer("Choix invalide.", show_alert=True)
        return
    if language not in {"VF", "VOSTFR"}:
        await cb.answer("Langue invalide.", show_alert=True)
        return
    channel = await repo.get_channel(session, channel_id)
    if channel is None or channel.owner_id != cb.from_user.id:
        await cb.answer("Cette destination ne t'appartient pas.", show_alert=True)
        return
    enabled = await repo.toggle_channel_preference(session, channel_id, anime_id, language)
    await session.commit()
    await cb.answer(f"{language} {'activée' if enabled else 'désactivée'} pour {channel.title}.")
    await _show_schedule(cb, session, cb.from_user.id, channel_id, settings)
