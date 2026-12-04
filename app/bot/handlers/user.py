"""Commandes et liens profonds destinés aux utilisateurs (messages privés)."""
from __future__ import annotations

import logging
import re

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import LinkPreviewOptions, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.formatter import build_info_card, esc
from app.config import Settings
from app.database import repositories as repo
from app.database.models import Anime

logger = logging.getLogger(__name__)

router = Router(name="user")
router.message.filter(F.chat.type == ChatType.PRIVATE)

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

WELCOME = (
    "👋 <b>Bienvenue sur Anime Auto Publisher !</b>\n\n"
    "Je publie automatiquement les nouveaux animes et épisodes dans le canal.\n\n"
    "• Appuie sur <b>🔔 S'abonner aux nouveautés</b> sous une publication pour être prévenu ici "
    "à chaque nouvel épisode de cet anime.\n"
    "• Appuie sur <b>📚 Informations</b> pour afficher la fiche complète.\n\n"
    "<b>Commandes</b>\n"
    "/search <i>titre</i> — chercher un anime\n"
    "/latest — dernières publications\n"
    "/mysubs — mes abonnements\n"
    "/notifications — annonces des nouveaux animes (on/off)\n"
    "/stop — arrêter toutes mes notifications\n"
    "/status — mon compte\n"
    "/mychannels — gérer MA chaîne (tag, modèle de nom, miniature, vidéo/fichier)\n"
    "/send — envoyer un fichier / une vidéo dans ma chaîne (ou mon groupe)\n"
    "/fetch <i>lien</i> — envoyer une vidéo depuis un lien direct d'un site autorisé (si activé)\n"
    "/cancel — annuler l'action en cours\n"
    "/help — aide"
)

ADMIN_HELP = (
    "\n\n<b>Administrateur</b>\n"
    "/admin — panneau · /stats — statistiques · /settings — réglages · /set <i>clé valeur</i>"
)


@router.message(CommandStart(deep_link=True))
async def start_deeplink(
    message: Message, command: CommandObject, session: AsyncSession, settings: Settings, state: FSMContext
) -> None:
    await state.clear()
    match = re.fullmatch(r"(sub|info)_(\d+)", (command.args or "").strip())
    if not match:
        await message.answer(WELCOME)
        return
    action, anime_id = match.group(1), int(match.group(2))
    anime = await session.get(Anime, anime_id)
    user = await repo.get_user_by_tg(session, message.from_user.id)
    if anime is None or user is None:
        await message.answer("❌ Cet anime n'existe plus dans ma base.")
        return
    if action == "sub":
        created = await repo.subscribe(session, user.id, anime.id)
        prefix = "🔔 Abonnement activé" if created else "🔔 Tu es déjà abonné"
        await message.answer(
            f"{prefix} à <b>{esc(anime.title)}</b>.\nTu recevras un message ici à chaque nouvel épisode publié."
        )
    subscribed = await repo.is_subscribed(session, user.id, anime.id)
    await message.answer(
        build_info_card(anime, settings.tz),
        reply_markup=kb.info_keyboard(anime, subscribed),
        link_preview_options=NO_PREVIEW,
    )


@router.message(CommandStart())
async def start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(WELCOME)


@router.message(Command("help"))
async def help_cmd(message: Message, session: AsyncSession, settings: Settings, state: FSMContext) -> None:
    await state.clear()
    text = WELCOME
    if await repo.is_admin(session, message.from_user.id, settings.super_admin_ids):
        text += ADMIN_HELP
    await message.answer(text)


@router.message(Command("search"))
async def search(message: Message, command: CommandObject, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    query = (command.args or "").strip()
    if len(query) < 2:
        await message.answer("Usage : <code>/search Frieren</code>")
        return
    animes = await repo.search_animes(session, query[:100])
    if not animes:
        await message.answer(
            f"😕 Aucun anime « {esc(query[:100])} » dans ma base.\n"
            "Les animes y sont ajoutés automatiquement dès qu'un épisode ou une nouveauté est détecté."
        )
        return
    await message.answer("🔎 <b>Résultats</b> — appuie pour ouvrir la fiche :", reply_markup=kb.anime_list_keyboard(animes))


@router.message(Command("latest"))
async def latest(message: Message, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    animes = await repo.latest_animes(session, 10)
    if not animes:
        await message.answer("Aucune publication pour le moment.")
        return
    await message.answer("🆕 <b>Dernières publications</b> :", reply_markup=kb.anime_list_keyboard(animes))


@router.message(Command("status"))
async def status(message: Message, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    user = await repo.get_user_by_tg(session, message.from_user.id)
    if user is None:
        return
    subs = await repo.count_subscriptions(session, user.id)
    chans = await repo.count_user_channels(session, message.from_user.id)
    await message.answer(
        "👤 <b>Mon compte</b>\n"
        f"• Abonnements par anime : <b>{subs}</b>\n"
        f"• Annonces des nouveaux animes : {'activées ✅' if user.notifications_enabled else 'désactivées ❌'}\n"
        f"• Mes chaînes : <b>{chans}</b>"
    )


@router.message(Command("stop"))
async def stop(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "🔕 Arrêter <b>toutes</b> tes notifications ? (annonces des nouveaux animes et abonnements par anime)",
        reply_markup=kb.stop_confirm_keyboard(),
    )


@router.message(Command("notifications"))
async def notifications(message: Message, session: AsyncSession) -> None:
    user = await repo.get_user_by_tg(session, message.from_user.id)
    if user is None:
        return
    state = "activées ✅" if user.notifications_enabled else "désactivées ❌"
    await message.answer(
        f"Annonces des <b>nouveaux animes</b> : {state}\n"
        "(Les abonnements par anime restent gérés via /mysubs.)",
        reply_markup=kb.notifications_keyboard(user.notifications_enabled),
    )


@router.message(Command("mysubs"))
async def mysubs(message: Message, session: AsyncSession) -> None:
    user = await repo.get_user_by_tg(session, message.from_user.id)
    if user is None:
        return
    subs = await repo.list_subscriptions(session, user.id)
    if not subs:
        await message.answer("Tu n'as aucun abonnement. Appuie sur 🔔 sous une publication du canal.")
        return
    await message.answer(
        "🔔 <b>Tes abonnements</b> (appuie pour te désabonner) :",
        reply_markup=kb.subscriptions_keyboard(subs),
    )
