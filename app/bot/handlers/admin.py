"""Panneau administrateur Telegram.

Sécurité :
  * accessible uniquement en conversation privée ;
  * chaque message / bouton passe par AdminMiddleware (liste ADMIN_IDS + table admins) ;
  * les clés API ne sont jamais affichées (le message qui les contient est supprimé).
"""
from __future__ import annotations

import html
import logging
from datetime import date, datetime, timedelta, timezone

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, LinkPreviewOptions, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.bot.handlers.access import apply_decision
from app.bot.middlewares import AdminMiddleware
from app.bot.states import (
    AddAdmin, AddApi, AddChannel, EditPublication, GrantAccess, ImportAnime, ManualAnime, PublishEpisode, SetHours,
)
from app.config import Settings
from app.constants import DEFAULT_SETTINGS, GENRES, GENRES_FR, STATUS_FR
from app.database import repositories as repo
from app.database.models import Anime
from app.services.publisher import Publisher
from app.services.scheduler import BotScheduler
from app.services.schemas import anime_from_dict, anime_to_dict
from app.utils import as_bool, parse_hours, split_csv

logger = logging.getLogger(__name__)

router = Router(name="admin")
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
router.message.middleware(AdminMiddleware())
router.callback_query.middleware(AdminMiddleware())

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
TEXT = F.text & ~F.text.startswith("/")  # texte libre, hors commandes
PAGE_SIZE = 6
HOME_TEXT = "🛠 <b>Panneau administrateur — Anime Auto Publisher</b>\n\nChoisis une section :"
NUMERIC_LIMITS = {
    "min_popularity": (0, 10_000_000),
    "lookback_hours": (1, 168),
    "max_per_run": (1, 100),
    "new_anime_days": (1, 60),
}

esc = html.escape


# ============================================================================
# Utilitaires
# ============================================================================
async def show(cb: CallbackQuery, text: str, markup) -> None:
    """Édite le message du panneau (ignore l'erreur « message identique »)."""
    try:
        await cb.message.edit_text(text, reply_markup=markup, link_preview_options=NO_PREVIEW)  # type: ignore[union-attr]
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            raise


def _tail_int(data: str | None, index: int = -1) -> int | None:
    try:
        return int((data or "").split(":")[index])
    except (IndexError, ValueError):
        return None


def parse_date(text: str) -> date | None:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    return None


def normalize_genres(text: str) -> list[str]:
    lookup = {g.lower(): g for g in GENRES}
    lookup.update({fr.lower(): en for en, fr in GENRES_FR.items()})
    result: list[str] = []
    for part in split_csv(text):
        genre = lookup.get(part.lower(), part.strip().title())
        if genre not in result:
            result.append(genre)
    return result


def anime_card(anime: Anime) -> str:
    return (
        f"✅ <b>{esc(anime.title)}</b> (ID {anime.id})\n"
        f"Source : {anime.source} · Statut : {STATUS_FR.get(anime.status or '', '—')}\n"
        f"Lien officiel : {'oui' if anime.watch_url else 'non'} · Langue : {anime.language or 'non définie'}\n\n"
        "Que veux-tu faire ?"
    )


async def _safe_delete(message: Message) -> None:
    try:
        await message.delete()
    except TelegramAPIError:
        pass


# ============================================================================
# Commandes
# ============================================================================
@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, is_super: bool, session: AsyncSession) -> None:
    await state.clear()
    pending = await repo.count_users_by_access(session, "pending")
    await message.answer(HOME_TEXT, reply_markup=kb.admin_home(is_super, pending))


@router.message(Command("stats"))
async def cmd_stats(message: Message, session: AsyncSession) -> None:
    await message.answer(await _stats_text(session), reply_markup=kb.back_home())


@router.message(Command("settings"))
async def cmd_settings(message: Message, session: AsyncSession) -> None:
    s = await repo.get_all_settings(session)
    lines = ["⚙️ <b>Paramètres numériques</b>"]
    for key in NUMERIC_LIMITS:
        lo, hi = NUMERIC_LIMITS[key]
        lines.append(f"• <code>{key}</code> = <b>{esc(s.get(key, ''))}</b> (min {lo}, max {hi})")
    lines.append("\nModifier : <code>/set min_popularity 5000</code>")
    await message.answer("\n".join(lines))


@router.message(Command("set"))
async def cmd_set(message: Message, session: AsyncSession) -> None:
    parts = (message.text or "").split()
    if len(parts) != 3 or parts[1] not in NUMERIC_LIMITS or not parts[2].lstrip("-").isdigit():
        await message.answer("Usage : <code>/set clé valeur</code>\nClés : " + ", ".join(NUMERIC_LIMITS))
        return
    lo, hi = NUMERIC_LIMITS[parts[1]]
    value = int(parts[2])
    if not lo <= value <= hi:
        await message.answer(f"❌ La valeur doit être comprise entre {lo} et {hi}.")
        return
    await repo.set_setting(session, parts[1], str(value))
    logger.info("Paramètre %s = %s (admin %s)", parts[1], value, message.from_user.id)
    await message.answer(f"✅ <code>{parts[1]}</code> = <b>{value}</b>")


# ============================================================================
# Accueil
# ============================================================================
@router.callback_query(F.data == "adm:home")
async def cb_home(cb: CallbackQuery, state: FSMContext, is_super: bool, session: AsyncSession) -> None:
    await cb.answer()
    await state.clear()
    pending = await repo.count_users_by_access(session, "pending")
    await show(cb, HOME_TEXT, kb.admin_home(is_super, pending))


# ============================================================================
# 📡 APIs
# ============================================================================
async def _render_apis(cb: CallbackQuery, session: AsyncSession) -> None:
    sources = await repo.list_api_sources(session)
    lines = ["📡 <b>Sources API</b>\n"]
    for s in sources:
        key = "🔑 clé enregistrée" if s.api_key else "sans clé"
        lines.append(f"{'✅' if s.enabled else '⏸'} <b>{esc(s.name)}</b> — {s.kind}\n<code>{esc(s.base_url)}</code> ({key})")
    if not sources:
        lines.append("Aucune source configurée.")
    await show(cb, "\n".join(lines), kb.apis_menu(sources))


@router.callback_query(F.data == "adm:apis")
async def cb_apis(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await _render_apis(cb, session)


@router.callback_query(F.data.startswith("adm:api_t:"))
async def cb_api_toggle(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer()
    source_id = _tail_int(cb.data)
    if source_id is not None:
        await repo.toggle_api_source(session, source_id)
        await session.commit()
    await _render_apis(cb, session)


@router.callback_query(F.data.startswith("adm:api_d:"))
async def cb_api_delete(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer("Source supprimée")
    source_id = _tail_int(cb.data)
    if source_id is not None:
        await repo.delete_api_source(session, source_id)
        await session.commit()
    await _render_apis(cb, session)


@router.callback_query(F.data == "adm:api_add")
async def cb_api_add(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(AddApi.name)
    await cb.message.answer("➕ Envoie le <b>nom</b> de la nouvelle source (ex : <i>Jikan miroir</i>).\n/cancel pour annuler.")


@router.message(AddApi.name, TEXT)
async def api_name(message: Message, state: FSMContext) -> None:
    await state.update_data(name=message.text.strip()[:64])
    await state.set_state(AddApi.kind)
    await message.answer("Quel est le <b>type</b> de cette API ?", reply_markup=kb.api_kinds())


@router.callback_query(AddApi.kind, F.data.startswith("adm:api_k:"))
async def api_kind(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    kind = (cb.data or "").split(":")[-1]
    await state.update_data(kind=kind)
    await state.set_state(AddApi.url)
    example = "https://graphql.anilist.co" if kind == "anilist" else "https://api.jikan.moe/v4"
    await cb.message.answer(f"Envoie l'<b>URL de base</b> (HTTPS), par exemple :\n<code>{example}</code>")


@router.message(AddApi.url, TEXT)
async def api_url(message: Message, state: FSMContext) -> None:
    url = message.text.strip()
    if not url.startswith("https://"):
        await message.answer("❌ L'URL doit commencer par <code>https://</code>. Réessaie.")
        return
    await state.update_data(url=url.rstrip("/"))
    await state.set_state(AddApi.key)
    await message.answer("Envoie la <b>clé API</b> si la source en exige une, sinon envoie <code>-</code>.\n"
                         "🔒 Ton message sera supprimé aussitôt pour protéger la clé.")


@router.message(AddApi.key, TEXT)
async def api_key(message: Message, state: FSMContext, session: AsyncSession, is_super: bool) -> None:
    raw = message.text.strip()
    await _safe_delete(message)
    data = await state.get_data()
    await state.clear()
    source = await repo.add_api_source(session, data["name"], data["kind"], data["url"], None if raw == "-" else raw)
    if source is None:
        await message.answer("❌ Une source portant ce nom existe déjà.", reply_markup=kb.admin_home(is_super))
        return
    logger.info("Source API ajoutée : %s (%s) par %s", source.name, source.kind, message.from_user.id)
    await message.answer(f"✅ Source <b>{esc(source.name)}</b> ajoutée.", reply_markup=kb.admin_home(is_super))


# ============================================================================
# 📢 Canaux
# ============================================================================
async def _render_channels(cb: CallbackQuery, session: AsyncSession) -> None:
    channels = await repo.list_channels(session)
    lines = ["📢 <b>Canaux de publication</b>\n"]
    for c in channels:
        genres = ", ".join(GENRES_FR.get(g, g) for g in c.genres) if c.genres else "catégories globales"
        owner = f" · 👤 <code>{c.owner_id}</code>" if c.owner_id else ""
        lines.append(f"{'✅' if c.active else '⏸'} <b>{esc(c.title)}</b> — <code>{c.chat_id}</code>{owner}\n   🏷 {esc(genres)}")
    if not channels:
        lines.append("Aucun canal. Ajoute-en un (le bot doit être administrateur du canal).")
    lines.append("\n▶️/⏸ activer/désactiver · 🏷 catégories du canal · 🗑 retirer")
    await show(cb, "\n".join(lines), kb.channels_menu(channels))


@router.callback_query(F.data == "adm:chs")
async def cb_channels(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await _render_channels(cb, session)


@router.callback_query(F.data.startswith("adm:ch_t:"))
async def cb_channel_toggle(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer()
    channel_id = _tail_int(cb.data)
    if channel_id is not None:
        await repo.toggle_channel(session, channel_id)
        await session.commit()
    await _render_channels(cb, session)


@router.callback_query(F.data.startswith("adm:ch_d:"))
async def cb_channel_delete_ask(cb: CallbackQuery) -> None:
    await cb.answer()
    channel_id = _tail_int(cb.data)
    await show(cb, "🗑 Retirer ce canal ? L'historique de ses publications sera supprimé de la base "
                   "(les messages déjà envoyés restent sur Telegram).",
               kb.markup([[kb.btn("✅ Oui, retirer", f"adm:ch_dc:{channel_id}"), kb.btn("↩️ Annuler", "adm:chs")]]))


@router.callback_query(F.data.startswith("adm:ch_dc:"))
async def cb_channel_delete(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer("Canal retiré")
    channel_id = _tail_int(cb.data)
    if channel_id is not None:
        await repo.delete_channel(session, channel_id)
        await session.commit()
    await _render_channels(cb, session)


@router.callback_query(F.data.startswith("adm:ch_g:"))
async def cb_channel_genres(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer()
    channel = await repo.get_channel(session, _tail_int(cb.data) or 0)
    if channel is None:
        await _render_channels(cb, session)
        return
    await show(cb, f"🏷 <b>Catégories de {esc(channel.title)}</b>\nSans sélection, les catégories globales s'appliquent.",
               kb.channel_genres_menu(channel))


@router.callback_query(F.data.startswith("adm:ch_gt:"))
async def cb_channel_genre_toggle(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer()
    parts = (cb.data or "").split(":")
    try:
        channel_id, idx = int(parts[2]), int(parts[3])
        genre = GENRES[idx]
    except (IndexError, ValueError):
        return
    channel = await repo.get_channel(session, channel_id)
    if channel is None:
        return
    genres = list(channel.genres or [])
    genres.remove(genre) if genre in genres else genres.append(genre)
    await repo.set_channel_genres(session, channel_id, genres)
    await session.commit()
    channel = await repo.get_channel(session, channel_id)
    await session.refresh(channel)
    await show(cb, f"🏷 <b>Catégories de {esc(channel.title)}</b>\nSans sélection, les catégories globales s'appliquent.",
               kb.channel_genres_menu(channel))


@router.callback_query(F.data.startswith("adm:ch_gc:"))
async def cb_channel_genres_clear(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer("Filtre retiré")
    channel_id = _tail_int(cb.data)
    if channel_id is not None:
        await repo.set_channel_genres(session, channel_id, [])
        await session.commit()
    await _render_channels(cb, session)


@router.callback_query(F.data == "adm:ch_add")
async def cb_channel_add(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(AddChannel.chat)
    await cb.message.answer(
        "➕ <b>Ajouter un canal</b>\n\n1. Ajoute ce bot comme <b>administrateur</b> du canal "
        "(droit « Publier des messages »).\n2. Envoie ici <code>@nom_du_canal</code>, l'ID numérique "
        "(<code>-100…</code>) ou <b>transfère-moi un message</b> du canal.\n\n/cancel pour annuler."
    )


@router.message(AddChannel.chat)
async def channel_add_chat(message: Message, state: FSMContext, session: AsyncSession, bot: Bot, is_super: bool) -> None:
    if message.text and message.text.startswith("/"):
        raise SkipHandler  # /cancel, /help… doivent rester utilisables
    ident: int | str | None = None
    origin = message.forward_origin
    if origin is not None and getattr(origin, "chat", None) is not None:
        ident = origin.chat.id  # type: ignore[union-attr]
    elif message.text and not message.text.startswith("/"):
        raw = message.text.strip()
        ident = int(raw) if raw.lstrip("-").isdigit() else (raw if raw.startswith("@") else f"@{raw}")
    if ident is None:
        await message.answer("❌ Envoie un @nom, un ID numérique ou un message transféré du canal.")
        return
    try:
        chat = await bot.get_chat(ident)
    except TelegramAPIError as exc:
        await message.answer(f"❌ Canal inaccessible : {esc(str(exc))}\nVérifie que le bot est bien administrateur.")
        return
    warning = ""
    try:
        member = await bot.get_chat_member(chat.id, bot.id)
        if member.status not in ("administrator", "creator"):
            warning = "\n⚠️ Le bot n'est pas administrateur de ce canal : les publications échoueront."
        elif getattr(member, "can_post_messages", None) is False:
            warning = "\n⚠️ Le bot n'a pas le droit de publier des messages dans ce canal."
    except TelegramAPIError:
        warning = "\n⚠️ Impossible de vérifier les droits du bot."
    channel, created = await repo.add_channel(session, chat.id, chat.title or str(chat.id))
    await state.clear()
    logger.info("Canal %s (%s) %s par %s", channel.title, channel.chat_id, "ajouté" if created else "mis à jour", message.from_user.id)
    await message.answer(
        f"✅ Canal <b>{esc(channel.title)}</b> {'ajouté' if created else 'déjà présent (mis à jour)'}.{warning}",
        reply_markup=kb.admin_home(is_super),
    )


# ============================================================================
# ⚙️ Auto-publication
# ============================================================================
async def _render_auto(cb: CallbackQuery, session: AsyncSession) -> None:
    s = await repo.get_all_settings(session)
    mode = "⚡ Instantané (dès qu'une nouveauté est détectée)" if s["publish_mode"] == "instant" \
        else f"⏰ Programmé (créneaux : {esc(s['publish_hours'])})"
    text = (
        "⚙️ <b>Publication automatique</b>\n\n"
        f"• Publication automatique : {'✅ activée' if as_bool(s['auto_publish']) else '❌ désactivée'}\n"
        f"• Nouveaux épisodes : {'✅' if as_bool(s['publish_episodes']) else '❌'}\n"
        f"• Nouveaux animes : {'✅' if as_bool(s['publish_new_anime']) else '❌'}\n"
        f"• Chaînes des utilisateurs (/mychannels) : {'✅' if as_bool(s['allow_user_channels']) else '❌'}\n"
        f"• Envoi depuis un lien (/fetch, domaines libres de droits) : {'✅' if as_bool(s['allow_link_download']) else '❌'}\n"
        f"• Mode : {mode}\n\n"
        "Réglages avancés : /settings"
    )
    await show(cb, text, kb.auto_menu(s))


@router.callback_query(F.data == "adm:auto")
async def cb_auto(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await _render_auto(cb, session)


@router.callback_query(F.data.startswith("adm:tg:"))
async def cb_auto_toggle(cb: CallbackQuery, session: AsyncSession) -> None:
    key = (cb.data or "").split(":")[-1]
    if key not in {"auto_publish", "publish_episodes", "publish_new_anime", "allow_user_channels", "allow_link_download"}:
        await cb.answer()
        return
    new_value = "0" if as_bool(await repo.get_setting(session, key)) else "1"
    await repo.set_setting(session, key, new_value)
    await session.commit()
    logger.info("Paramètre %s = %s (admin %s)", key, new_value, cb.from_user.id)
    await cb.answer("Activé" if new_value == "1" else "Désactivé")
    await _render_auto(cb, session)


@router.callback_query(F.data == "adm:mode")
async def cb_mode(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer()
    current = await repo.get_setting(session, "publish_mode")
    await repo.set_setting(session, "publish_mode", "scheduled" if current == "instant" else "instant")
    await session.commit()
    await _render_auto(cb, session)


# ============================================================================
# 🏷 Catégories globales
# ============================================================================
async def _render_cats(cb: CallbackQuery, session: AsyncSession) -> None:
    selected = set(split_csv(await repo.get_setting(session, "categories")))
    info = ", ".join(GENRES_FR.get(g, g) for g in GENRES if g in selected) or "toutes"
    await show(cb, f"🏷 <b>Catégories publiées</b> (globales)\nActuellement : <b>{esc(info)}</b>\n\n"
                   "Un anime est publié s'il a au moins un des genres choisis.", kb.categories_menu(selected))


@router.callback_query(F.data == "adm:cats")
async def cb_cats(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await _render_cats(cb, session)


@router.callback_query(F.data.startswith("adm:cat_t:"))
async def cb_cat_toggle(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer()
    idx = _tail_int(cb.data)
    if idx is None or not 0 <= idx < len(GENRES):
        return
    selected = split_csv(await repo.get_setting(session, "categories"))
    genre = GENRES[idx]
    selected.remove(genre) if genre in selected else selected.append(genre)
    await repo.set_setting(session, "categories", ",".join(selected))
    await session.commit()
    await _render_cats(cb, session)


@router.callback_query(F.data == "adm:cat_c")
async def cb_cat_clear(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer("Filtre retiré")
    await repo.set_setting(session, "categories", DEFAULT_SETTINGS["categories"])
    await session.commit()
    await _render_cats(cb, session)


# ============================================================================
# ⏰ Horaires
# ============================================================================
@router.callback_query(F.data == "adm:hours")
async def cb_hours(cb: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings) -> None:
    await cb.answer()
    await state.clear()
    s = await repo.get_all_settings(session)
    mode = "programmé ✅" if s["publish_mode"] == "scheduled" else "instantané (les horaires ne sont pas utilisés)"
    await show(cb, f"⏰ <b>Horaires de publication</b>\nFuseau : <code>{esc(settings.timezone)}</code>\n"
                   f"Créneaux : <b>{esc(s['publish_hours'])}</b>\nMode actuel : {mode}",
               kb.hours_menu())


@router.callback_query(F.data == "adm:hours_e")
async def cb_hours_edit(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(SetHours.hours)
    await cb.message.answer("✏️ Envoie les heures au format <code>HH:MM</code>, séparées par des virgules.\n"
                            "Exemple : <code>09:00, 13:30, 20:00</code>\n/cancel pour annuler.")


@router.message(SetHours.hours, TEXT)
async def hours_save(message: Message, state: FSMContext, session: AsyncSession, scheduler: BotScheduler, is_super: bool) -> None:
    hours = parse_hours(message.text)
    if hours is None:
        await message.answer("❌ Format invalide. Exemple : <code>09:00, 13:30, 20:00</code>")
        return
    await repo.set_setting(session, "publish_hours", ",".join(hours))
    await session.commit()
    await scheduler.reload_slots()
    await state.clear()
    logger.info("Horaires = %s (admin %s)", hours, message.from_user.id)
    await message.answer(f"✅ Horaires enregistrés : <b>{', '.join(hours)}</b>\n"
                         "Pense à activer le mode « Programmé » dans ⚙️ Auto-publication.",
                         reply_markup=kb.admin_home(is_super))


# ============================================================================
# 📊 Statistiques
# ============================================================================
async def _stats_text(session: AsyncSession) -> str:
    now = datetime.now(timezone.utc)
    st = await repo.get_stats(session, now - timedelta(hours=24), now - timedelta(days=7))
    kinds = st["by_kind"]
    return (
        "📊 <b>Statistiques</b>\n\n"
        f"👥 Utilisateurs : <b>{st['users']}</b> (🔔 {st['subscribers']} aux annonces)\n"
        f"🔖 Abonnements par anime : <b>{st['subscriptions']}</b>\n"
        f"🎌 Animes en base : <b>{st['animes']}</b>\n"
        f"🎞 Épisodes en base : <b>{st['episodes']}</b>\n"
        f"📢 Canaux : <b>{st['channels_active']}</b> actif(s) / {st['channels']}\n\n"
        f"📨 Publications : <b>{st['pubs_total']}</b> au total\n"
        f"   • 24 h : {st['pubs_24h']} · 7 jours : {st['pubs_7d']} · supprimées : {st['pubs_deleted']}\n"
        f"   • épisodes : {kinds.get('episode', 0)} · nouveaux animes : {kinds.get('new_anime', 0)} "
        f"· manuelles : {kinds.get('manual', 0)} · fichiers : {kinds.get('file', 0)}"
    )


@router.callback_query(F.data == "adm:stats")
async def cb_stats(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer()
    await show(cb, await _stats_text(session), kb.back_home())


# ============================================================================
# 📝 Publications (liste, modification, suppression)
# ============================================================================
async def _render_pubs(cb: CallbackQuery, session: AsyncSession, page: int) -> None:
    total = await repo.count_publications(session)
    page = max(0, min(page, max(0, (total - 1) // PAGE_SIZE)))
    pubs = await repo.list_publications(session, PAGE_SIZE, page * PAGE_SIZE)
    text = f"📝 <b>Publications</b> ({total})\nPage {page + 1} — choisis-en une :" if pubs else "📝 Aucune publication pour le moment."
    await show(cb, text, kb.pubs_menu(pubs, page, total, PAGE_SIZE))


@router.callback_query(F.data.startswith("adm:pubs:"))
async def cb_pubs(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await _render_pubs(cb, session, _tail_int(cb.data) or 0)


@router.callback_query(F.data.regexp(r"^adm:pub:\d+$"))
async def cb_pub_detail(cb: CallbackQuery, session: AsyncSession, settings: Settings) -> None:
    await cb.answer()
    pub = await repo.get_publication(session, _tail_int(cb.data) or 0)
    if pub is None:
        await _render_pubs(cb, session, 0)
        return
    ep = f" — épisode {pub.episode.number}" if pub.episode else ""
    when = pub.published_at.astimezone(settings.tz).strftime("%d/%m/%Y %H:%M")
    await show(cb, f"📝 <b>Publication #{pub.id}</b>\n🎬 {esc(pub.anime.title)}{ep}\n"
                   f"📢 {esc(pub.channel.title)} · type : {pub.kind}\n🕒 {when}\n"
                   f"{'✏️ texte modifié' if pub.custom_caption else ''}",
               kb.pub_detail_menu(pub.id))


@router.callback_query(F.data.startswith("adm:pub_d:"))
async def cb_pub_delete_ask(cb: CallbackQuery) -> None:
    await cb.answer()
    pub_id = _tail_int(cb.data) or 0
    await show(cb, "🗑 Supprimer cette publication du canal ? (Elle ne sera jamais republiée automatiquement.)",
               kb.confirm_delete_pub(pub_id))


@router.callback_query(F.data.startswith("adm:pub_dc:"))
async def cb_pub_delete(cb: CallbackQuery, publisher: Publisher, session: AsyncSession) -> None:
    await cb.answer()
    await session.commit()
    ok, info = await publisher.delete_publication(_tail_int(cb.data) or 0)
    await show(cb, f"{'✅' if ok else '❌'} {esc(info)}", kb.markup([[kb.btn("⬅️ Publications", "adm:pubs:0")]]))


@router.callback_query(F.data.startswith("adm:pub_e:"))
async def cb_pub_edit(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(EditPublication.caption)
    await state.update_data(pub_id=_tail_int(cb.data))
    await cb.message.answer(
        "✏️ Envoie le <b>nouveau texte</b> complet de la publication (la mise en forme Telegram est conservée).\n"
        "Limite : 1024 caractères si la publication contient une image.\n/cancel pour annuler."
    )


@router.message(EditPublication.caption, TEXT)
async def pub_edit_save(message: Message, state: FSMContext, publisher: Publisher, session: AsyncSession, is_super: bool) -> None:
    data = await state.get_data()
    pub = await repo.get_publication(session, data.get("pub_id") or 0)
    if pub is None:
        await state.clear()
        await message.answer("❌ Publication introuvable.", reply_markup=kb.admin_home(is_super))
        return
    if pub.has_photo and len(message.text) > 1024:
        await message.answer(f"❌ Trop long ({len(message.text)} / 1024 caractères). Raccourcis ton texte.")
        return
    await session.commit()
    ok, info = await publisher.edit_publication(pub.id, message.html_text)
    await state.clear()
    await message.answer(f"{'✅' if ok else '❌'} {esc(info)}", reply_markup=kb.admin_home(is_super))


# ============================================================================
# ➕ Ajouter un anime
# ============================================================================
@router.callback_query(F.data == "adm:aa")
async def cb_add_anime(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await show(cb, "➕ <b>Ajouter un anime</b>\nComment veux-tu procéder ?", kb.add_anime_menu())


@router.callback_query(F.data == "adm:aa_imp")
async def cb_import(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(ImportAnime.query)
    await cb.message.answer("🔎 Envoie le <b>titre</b> à rechercher (ou un ID AniList numérique).\n/cancel pour annuler.")


@router.message(ImportAnime.query, TEXT)
async def import_search(message: Message, state: FSMContext, publisher: Publisher, session: AsyncSession) -> None:
    await message.answer("⏳ Recherche en cours…")
    aggregator = await publisher.make_aggregator(session)
    results = await aggregator.search(message.text)
    if not results:
        await message.answer("😕 Aucun résultat (ou API indisponible). Essaie un autre titre, ou /cancel.")
        return
    await state.update_data(results=[anime_to_dict(r) for r in results])
    await state.set_state(ImportAnime.pick)
    await message.answer("Choisis l'anime à importer :", reply_markup=kb.search_results_menu(results))


@router.callback_query(ImportAnime.pick, F.data.startswith("adm:aa_pick:"))
async def import_pick(cb: CallbackQuery, state: FSMContext, publisher: Publisher, session: AsyncSession) -> None:
    await cb.answer("Import…")
    stored = (await state.get_data()).get("results") or []
    idx = _tail_int(cb.data)
    if idx is None or not 0 <= idx < len(stored):
        return
    data = anime_from_dict(stored[idx])
    aggregator = await publisher.make_aggregator(session)
    data = await aggregator.enrich(data)
    anime, _created = await repo.upsert_anime(session, data)
    await state.clear()
    logger.info("Anime importé manuellement : %s (id=%s) par %s", anime.title, anime.id, cb.from_user.id)
    await show(cb, anime_card(anime), kb.anime_actions(anime.id, anime.language))


@router.callback_query(F.data == "adm:aa_man")
async def cb_manual(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(ManualAnime.title)
    await cb.message.answer("✍️ <b>Saisie manuelle</b> (étape 1/6)\nEnvoie le <b>titre</b> de l'anime.\n/cancel pour annuler.")


@router.message(ManualAnime.title, TEXT)
async def manual_title(message: Message, state: FSMContext) -> None:
    await state.update_data(title=message.text.strip()[:255])
    await state.set_state(ManualAnime.synopsis)
    await message.answer("Étape 2/6 — Envoie le <b>synopsis</b> (ou <code>-</code> pour passer).")


@router.message(ManualAnime.synopsis, TEXT)
async def manual_synopsis(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    await state.update_data(synopsis=None if text == "-" else text)
    await state.set_state(ManualAnime.cover)
    await message.answer("Étape 3/6 — Envoie l'<b>image de couverture</b> : une photo, ou un lien <code>https://…</code> "
                         "(ou <code>-</code> pour passer).")


@router.message(ManualAnime.cover, F.photo)
async def manual_cover_photo(message: Message, state: FSMContext) -> None:
    await state.update_data(cover=message.photo[-1].file_id)
    await state.set_state(ManualAnime.date)
    await message.answer("Étape 4/6 — Envoie la <b>date de sortie</b> (<code>AAAA-MM-JJ</code> ou <code>JJ/MM/AAAA</code>, "
                         "ou <code>-</code>).")


@router.message(ManualAnime.cover, TEXT)
async def manual_cover_text(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    if text != "-" and not text.startswith("https://"):
        await message.answer("❌ Envoie une photo, un lien <code>https://…</code> ou <code>-</code>.")
        return
    await state.update_data(cover=None if text == "-" else text)
    await state.set_state(ManualAnime.date)
    await message.answer("Étape 4/6 — Envoie la <b>date de sortie</b> (<code>AAAA-MM-JJ</code> ou <code>JJ/MM/AAAA</code>, "
                         "ou <code>-</code>).")


@router.message(ManualAnime.date, TEXT)
async def manual_date(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    parsed = None if text == "-" else parse_date(text)
    if text != "-" and parsed is None:
        await message.answer("❌ Date invalide. Exemple : <code>2026-10-05</code> ou <code>05/10/2026</code>.")
        return
    await state.update_data(start_date=parsed.isoformat() if parsed else None)
    await state.set_state(ManualAnime.genres)
    await message.answer("Étape 5/6 — Envoie les <b>genres</b> séparés par des virgules "
                         "(ex : <code>Action, Comédie</code>) ou <code>-</code>.")


@router.message(ManualAnime.genres, TEXT)
async def manual_genres(message: Message, state: FSMContext) -> None:
    text = message.text.strip()
    await state.update_data(genres=[] if text == "-" else normalize_genres(text))
    await state.set_state(ManualAnime.watch)
    await message.answer("Étape 6/6 — Envoie le <b>lien officiel</b> de diffusion (<code>https://…</code> d'une plateforme "
                         "légale) ou <code>-</code>.")


@router.message(ManualAnime.watch, TEXT)
async def manual_watch(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text != "-" and not text.startswith("https://"):
        await message.answer("❌ Le lien doit commencer par <code>https://</code> (ou envoie <code>-</code>).")
        return
    data = await state.get_data()
    await state.clear()
    anime = await repo.create_manual_anime(
        session,
        title=data["title"], synopsis=data.get("synopsis"), cover_url=data.get("cover"),
        start_date=date.fromisoformat(data["start_date"]) if data.get("start_date") else None,
        genres=data.get("genres") or [], watch_url=None if text == "-" else text,
    )
    logger.info("Anime ajouté manuellement : %s (id=%s) par %s", anime.title, anime.id, message.from_user.id)
    await message.answer(anime_card(anime), reply_markup=kb.anime_actions(anime.id, anime.language))


@router.callback_query(F.data.startswith("adm:aa_l:"))
async def cb_anime_language(cb: CallbackQuery, session: AsyncSession) -> None:
    parts = (cb.data or "").split(":")
    try:
        anime_id, code = int(parts[2]), parts[3]
    except (IndexError, ValueError):
        await cb.answer()
        return
    language = code if code in ("VF", "VOSTFR") else None
    await repo.set_anime_language(session, anime_id, language)
    await session.commit()
    await cb.answer(f"Langue : {language or 'aucune'}")
    anime = await session.get(Anime, anime_id)
    if anime is not None:
        await session.refresh(anime)
        await show(cb, anime_card(anime), kb.anime_actions(anime.id, anime.language))


@router.callback_query(F.data.startswith("adm:aa_pub:"))
async def cb_anime_publish(cb: CallbackQuery, publisher: Publisher, session: AsyncSession) -> None:
    await cb.answer("⏳ Publication…")
    await session.commit()
    sent, errors = await publisher.publish_manual(_tail_int(cb.data) or 0)
    text = f"📢 Publié dans <b>{sent}</b> canal(aux)."
    if errors:
        text += "\n⚠️ " + "\n⚠️ ".join(esc(e) for e in errors)
    await show(cb, text, kb.back_home())


@router.callback_query(F.data.startswith("adm:aa_ep:"))
async def cb_anime_episode(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(PublishEpisode.number)
    await state.update_data(anime_id=_tail_int(cb.data))
    await cb.message.answer("🎞 Envoie le <b>numéro de l'épisode</b> à publier (ex : <code>5</code>).\n/cancel pour annuler.")


@router.message(PublishEpisode.number, TEXT)
async def episode_number(message: Message, state: FSMContext, publisher: Publisher, session: AsyncSession, is_super: bool) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or not 0 < int(raw) < 10_000:
        await message.answer("❌ Envoie un nombre entier positif.")
        return
    data = await state.get_data()
    await state.clear()
    await session.commit()
    sent, errors = await publisher.publish_manual(data.get("anime_id") or 0, int(raw))
    text = f"📢 Épisode {raw} publié dans <b>{sent}</b> canal(aux)."
    if errors:
        text += "\n⚠️ " + "\n⚠️ ".join(esc(e) for e in errors)
    await message.answer(text, reply_markup=kb.admin_home(is_super))


# ============================================================================
# 🚀 Publier maintenant
# ============================================================================
@router.callback_query(F.data == "adm:run")
async def cb_run(cb: CallbackQuery, publisher: Publisher, session: AsyncSession) -> None:
    await cb.answer("⏳ Lancement…")
    await session.commit()  # libère la transaction avant une opération longue
    await show(cb, "⏳ Détection des nouveautés et publication en cours…", None)
    try:
        new_eps, new_animes, sent = await publisher.run_now()
    except Exception:  # noqa: BLE001
        logger.exception("Échec du lancement manuel")
        await show(cb, "❌ Une erreur est survenue. Consulte les logs.", kb.back_home())
        return
    await show(cb, f"✅ Terminé.\n🎞 {new_eps} nouvel(s) épisode(s) · 🎌 {new_animes} nouvel(s) anime(s) en base\n"
                   f"📨 {sent} publication(s) envoyée(s).", kb.back_home())


# ============================================================================
# 👥 Administrateurs (super-admins uniquement)
# ============================================================================
async def _render_admins(cb: CallbackQuery, session: AsyncSession) -> None:
    admins = await repo.list_admins(session)
    lines = ["👥 <b>Administrateurs</b>\n"]
    for a in admins:
        lines.append(f"{'⭐' if a.role == 'super' else '👤'} <code>{a.telegram_id}</code> — {a.role}")
    lines.append("\n⭐ super-admin : défini dans le fichier .env (non modifiable ici).")
    await show(cb, "\n".join(lines), kb.admins_menu(admins))


@router.callback_query(F.data == "adm:admins")
async def cb_admins(cb: CallbackQuery, session: AsyncSession, is_super: bool, state: FSMContext) -> None:
    if not is_super:
        await cb.answer("Réservé au super-administrateur.", show_alert=True)
        return
    await cb.answer()
    await state.clear()
    await _render_admins(cb, session)


@router.callback_query(F.data == "adm:ad_add")
async def cb_admin_add(cb: CallbackQuery, state: FSMContext, is_super: bool) -> None:
    if not is_super:
        await cb.answer("Réservé au super-administrateur.", show_alert=True)
        return
    await cb.answer()
    await state.set_state(AddAdmin.telegram_id)
    await cb.message.answer("➕ Envoie l'<b>ID Telegram numérique</b> du nouvel administrateur "
                            "(il peut le trouver avec @userinfobot).\n/cancel pour annuler.")


@router.message(AddAdmin.telegram_id, TEXT)
async def admin_add_id(message: Message, state: FSMContext, session: AsyncSession, is_super: bool) -> None:
    raw = message.text.strip()
    if not is_super or not raw.isdigit():
        await message.answer("❌ Envoie un ID numérique valide.")
        return
    created = await repo.add_admin(session, int(raw))
    await state.clear()
    logger.warning("Administrateur %s %s par %s", raw, "ajouté" if created else "déjà présent", message.from_user.id)
    await message.answer("✅ Administrateur ajouté." if created else "ℹ️ Cet utilisateur est déjà administrateur.",
                         reply_markup=kb.admin_home(is_super))


@router.callback_query(F.data.startswith("adm:ad_d:"))
async def cb_admin_remove(cb: CallbackQuery, session: AsyncSession, is_super: bool) -> None:
    if not is_super:
        await cb.answer("Réservé au super-administrateur.", show_alert=True)
        return
    telegram_id = _tail_int(cb.data)
    if telegram_id is not None:
        await repo.remove_admin(session, telegram_id)
        await session.commit()
        logger.warning("Administrateur %s retiré par %s", telegram_id, cb.from_user.id)
    await cb.answer("Administrateur retiré")
    await _render_admins(cb, session)


# ============================================================================
# 🔐 Accès au bot (demandes, approbations, blocages)
# ============================================================================
ACC_PAGE = 8
ACC_TITLES = {"pending": "⏳ Demandes en attente", "approved": "✅ Utilisateurs approuvés",
              "rejected": "❌ Demandes refusées", "blocked": "🚫 Utilisateurs bloqués"}


async def _render_access(cb: CallbackQuery, session: AsyncSession) -> None:
    required = as_bool(await repo.get_setting(session, "require_access"))
    counts = {st: await repo.count_users_by_access(session, st) for st in kb.ACCESS_LABELS}
    mode = (
        "✅ oui — les nouveaux utilisateurs doivent demander l'accès"
        if required else "❌ non — le bot est ouvert à tous"
    )
    text = (
        "🔐 <b>Accès au bot</b>\n\n"
        f"Approbation obligatoire : {mode}\n"
        "Les administrateurs ont toujours accès. Tu reçois une notification à chaque nouvelle demande."
    )
    await show(cb, text, kb.access_menu(required, counts))


async def _render_access_list(cb: CallbackQuery, session: AsyncSession, status: str, page: int) -> None:
    total = await repo.count_users_by_access(session, status)
    page = max(0, min(page, max(0, (total - 1) // ACC_PAGE)))
    users = await repo.list_users_by_access(session, status, ACC_PAGE, page * ACC_PAGE)
    lines = [f"<b>{ACC_TITLES[status]}</b> ({total})\n"]
    for u in users:
        who = esc(u.first_name or "—") + (f" @{esc(u.username)}" if u.username else "")
        lines.append(f"• {who} — <code>{u.telegram_id}</code>")
    if not users:
        lines.append("Aucun utilisateur.")
    await show(cb, "\n".join(lines), kb.access_list_menu(users, status, page, total, ACC_PAGE))


@router.callback_query(F.data == "adm:acc")
async def cb_access(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await _render_access(cb, session)


@router.callback_query(F.data == "adm:acc_req")
async def cb_access_toggle(cb: CallbackQuery, session: AsyncSession) -> None:
    new_value = "0" if as_bool(await repo.get_setting(session, "require_access")) else "1"
    await repo.set_setting(session, "require_access", new_value)
    await session.commit()
    logger.warning("require_access = %s (admin %s)", new_value, cb.from_user.id)
    await cb.answer("Approbation activée" if new_value == "1" else "Bot ouvert à tous")
    await _render_access(cb, session)


@router.callback_query(F.data.startswith("adm:acc_l:"))
async def cb_access_list(cb: CallbackQuery, session: AsyncSession) -> None:
    await cb.answer()
    parts = (cb.data or "").split(":")
    if len(parts) != 4 or parts[2] not in ACC_TITLES or not parts[3].isdigit():
        return
    await _render_access_list(cb, session, parts[2], int(parts[3]))


@router.callback_query(F.data.regexp(r"^adm:acc_(ok|no|rv):\d+:\w+:\d+$"))
async def cb_access_decide(cb: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    _, action, raw_id, status, page = (cb.data or "").split(":")
    target = {"ok": "approved", "no": "rejected", "rv": "blocked"}[action.replace("acc_", "")]
    if not await apply_decision(bot, session, int(raw_id), target):
        await cb.answer("Utilisateur introuvable.", show_alert=True)
        return
    await cb.answer("Enregistré")
    await _render_access_list(cb, session, status if status in ACC_TITLES else "pending", int(page))


@router.callback_query(F.data == "adm:acc_add")
async def cb_access_add(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(GrantAccess.telegram_id)
    await cb.message.answer("➕ Envoie l'<b>ID Telegram numérique</b> de la personne à autoriser "
                            "(elle peut l'obtenir avec @userinfobot).\n/cancel pour annuler.")


@router.message(GrantAccess.telegram_id, TEXT)
async def access_add_id(message: Message, state: FSMContext, session: AsyncSession, bot: Bot, is_super: bool) -> None:
    raw = message.text.strip()
    if not raw.isdigit():
        await message.answer("❌ Envoie un ID numérique valide.")
        return
    await repo.grant_access_by_id(session, int(raw))
    await repo.set_access(session, int(raw), "approved")
    await state.clear()
    logger.info("Accès accordé à %s par %s", raw, message.from_user.id)
    try:
        await bot.send_message(int(raw), "✅ <b>L'administrateur t'a donné accès au bot !</b>\nEnvoie /start pour commencer.")
        note = " Elle a été prévenue."
    except TelegramAPIError:
        note = " (Elle n'a pas encore démarré le bot : elle n'a pas pu être prévenue.)"
    await message.answer(f"✅ Accès accordé à <code>{raw}</code>.{note}", reply_markup=kb.admin_home(is_super))
