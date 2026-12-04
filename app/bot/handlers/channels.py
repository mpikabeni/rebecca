"""Espace « Mes chaînes » : chaque utilisateur gère SA chaîne (tag, modèle de nom, miniature, mode d'envoi).

Sécurité : seul le propriétaire (celui qui a ajouté la chaîne et qui en est administrateur sur Telegram)
peut la modifier. Le bot doit être administrateur de la chaîne.
"""
from __future__ import annotations

import html
import io
import logging
from dataclasses import asdict

from aiogram import Bot, F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.config import Settings
from app.constants import DEFAULT_NAME_TEMPLATE, GENRES, GENRES_FR
from app.database import repositories as repo
from app.database.models import Channel
from app.bot.states import SendFile, SetTag, SetTemplate, SetThumbnail, UserAddChannel
from app.services import transcode
from app.services.filesender import FileInfo, SendError, can_customize, send_file
from app.services.linkfetch import LinkError, filename_from_url, validate_url
from app.services.naming import (
    VARS_HELP, build_context, guess_season, parse_release_name, render_template, safe_filename, validate_template,
)
from app.utils import as_bool

logger = logging.getLogger(__name__)

router = Router(name="channels")
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)

TEXT = F.text & ~F.text.startswith("/")
esc = html.escape
THUMB_MAX_BYTES = 200 * 1024


# ============================================================================
# Utilitaires
# ============================================================================
def _id(data: str | None, index: int = 2) -> int | None:
    try:
        return int((data or "").split(":")[index])
    except (IndexError, ValueError):
        return None


async def _allowed(session: AsyncSession, user_id: int, settings: Settings) -> bool:
    if await repo.is_admin(session, user_id, settings.super_admin_ids):
        return True
    return as_bool(await repo.get_setting(session, "allow_user_channels"))


async def _owned(session: AsyncSession, channel_id: int | None, user_id: int) -> Channel | None:
    if channel_id is None:
        return None
    channel = await repo.get_channel(session, channel_id)
    return channel if channel is not None and channel.owner_id == user_id else None


def preview_name(ch: Channel) -> str:
    ctx = build_context(tag=ch.tag, title="Nom de l'anime", ep=1, season=1, lang=ch.default_lang or "VF")
    return render_template(ch.name_template or DEFAULT_NAME_TEMPLATE, ctx)


def channel_text(ch: Channel) -> str:
    genres = ", ".join(GENRES_FR.get(g, g) for g in ch.genres) if ch.genres else "tous"
    return (
        f"📢 <b>{esc(ch.title)}</b>  {esc(ch.tag or '')}\n"
        f"• Statut : {'✅ actif' if ch.active else '⏸ en pause'}\n"
        f"• Envoi des fichiers : {'🎬 vidéo' if ch.send_mode == 'video' else '📄 fichier'}\n"
        f"• Miniature : {'🖼 définie' if ch.thumbnail else 'aucune'}\n"
        f"• Conversion MP4 : {'✅ activée' if ch.convert_mp4 else '❌ désactivée'}\n"
        f"• Langue par défaut : {ch.default_lang or 'auto (omise si inconnue)'}\n"
        f"• Genres des annonces auto : {esc(genres)}\n"
        f"• Modèle : <code>{esc(ch.name_template or DEFAULT_NAME_TEMPLATE)}</code>\n\n"
        f"👁 Aperçu : <code>{esc(preview_name(ch))}</code>"
    )


async def _edit(cb: CallbackQuery, text: str, markup) -> None:
    try:
        await cb.message.edit_text(text, reply_markup=markup)  # type: ignore[union-attr]
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            raise


async def _render(target: CallbackQuery | Message, ch: Channel) -> None:
    text, markup = channel_text(ch), kb.user_channel_menu(ch)
    if isinstance(target, CallbackQuery):
        await _edit(target, text, markup)
    else:
        await target.answer(text, reply_markup=markup)


async def _render_list(target: CallbackQuery | Message, session: AsyncSession, user_id: int) -> None:
    channels = await repo.list_user_channels(session, user_id)
    text = "📢 <b>Mes chaînes</b>\n\n" + (
        "Choisis une chaîne pour la personnaliser." if channels else
        "Tu n'as pas encore de chaîne. Ajoute la tienne : le bot doit en être <b>administrateur</b>."
    )
    markup = kb.user_channels_menu(channels)
    if isinstance(target, CallbackQuery):
        await _edit(target, text, markup)
    else:
        await target.answer(text, reply_markup=markup)


# ============================================================================
# Liste / ajout
# ============================================================================
@router.message(Command("mychannels"))
async def cmd_mychannels(message: Message, session: AsyncSession, state: FSMContext, settings: Settings) -> None:
    await state.clear()
    if not await _allowed(session, message.from_user.id, settings):
        await message.answer("⛔ L'ajout de chaînes personnelles est désactivé pour le moment.")
        return
    await _render_list(message, session, message.from_user.id)


@router.message(Command("send"))
async def cmd_send(message: Message, session: AsyncSession, state: FSMContext, settings: Settings) -> None:
    """Raccourci : choisir la chaîne puis envoyer un fichier / une vidéo."""
    await state.clear()
    if not await _allowed(session, message.from_user.id, settings):
        await message.answer("⛔ L'ajout de chaînes personnelles est désactivé pour le moment.")
        return
    channels = await repo.list_user_channels(session, message.from_user.id)
    if not channels:
        await message.answer("Tu n'as pas encore de chaîne. Utilise /mychannels pour en ajouter une.")
        return
    await message.answer(
        "📁 Dans quelle chaîne veux-tu envoyer ton fichier ?",
        reply_markup=kb.markup([[kb.btn(f"📢 {c.title[:32]}", f"ch:send:{c.id}")] for c in channels]),
    )


@router.callback_query(F.data == "ch:list")
async def cb_list(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await _render_list(cb, session, cb.from_user.id)


@router.callback_query(F.data == "ch:add")
async def cb_add(cb: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings) -> None:
    if not await _allowed(session, cb.from_user.id, settings):
        await cb.answer("Fonction désactivée.", show_alert=True)
        return
    if await repo.count_user_channels(session, cb.from_user.id) >= settings.max_channels_per_user:
        await cb.answer(f"Maximum : {settings.max_channels_per_user} chaîne(s) par utilisateur.", show_alert=True)
        return
    await cb.answer()
    await state.set_state(UserAddChannel.chat)
    await cb.message.answer(
        "➕ <b>Ajouter ta chaîne</b>\n\n1. Ajoute ce bot comme <b>administrateur</b> de ta chaîne "
        "(droit « Publier des messages »).\n2. Envoie ici <code>@nom_de_ta_chaine</code>, son ID "
        "<code>-100…</code> ou <b>transfère-moi un message</b> de la chaîne.\n\n/cancel pour annuler."
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("↩️ Action annulée.\n/mychannels : mes chaînes · /admin : panneau administrateur")


@router.message(UserAddChannel.chat)
async def add_chat(message: Message, state: FSMContext, session: AsyncSession, bot: Bot, settings: Settings) -> None:
    if message.text and message.text.startswith("/"):
        raise SkipHandler  # laisse les autres commandes (/help, /mysubs…) fonctionner
    user_id = message.from_user.id
    ident: int | str | None = None
    origin = message.forward_origin
    if origin is not None and getattr(origin, "chat", None) is not None:
        ident = origin.chat.id  # type: ignore[union-attr]
    elif message.text and not message.text.startswith("/"):
        raw = message.text.strip()
        ident = int(raw) if raw.lstrip("-").isdigit() else (raw if raw.startswith("@") else f"@{raw}")
    if ident is None:
        await message.answer("❌ Envoie un @nom, un ID numérique ou un message transféré de ta chaîne.")
        return
    if await repo.count_user_channels(session, user_id) >= settings.max_channels_per_user:
        await state.clear()
        await message.answer(f"❌ Maximum : {settings.max_channels_per_user} chaîne(s) par utilisateur.")
        return
    try:
        chat = await bot.get_chat(ident)
    except TelegramAPIError as exc:
        await message.answer(f"❌ Chaîne inaccessible : {esc(str(exc))}\nAjoute d'abord le bot comme administrateur.")
        return
    if chat.type not in ("channel", "supergroup", "group"):
        await message.answer("❌ Ce n'est pas une chaîne ou un groupe.")
        return
    # 1) l'utilisateur doit être administrateur de cette chaîne
    try:
        user_member = await bot.get_chat_member(chat.id, user_id)
    except TelegramAPIError:
        await message.answer("❌ Impossible de vérifier tes droits sur cette chaîne.")
        return
    if user_member.status not in ("creator", "administrator"):
        logger.warning("Tentative d'ajout d'une chaîne non administrée : user=%s chat=%s", user_id, chat.id)
        await message.answer("⛔ Tu dois être administrateur de cette chaîne pour l'ajouter.")
        return
    # 2) le bot doit pouvoir y publier
    try:
        bot_member = await bot.get_chat_member(chat.id, bot.id)
    except TelegramAPIError:
        await message.answer("❌ Le bot n'a pas accès à cette chaîne. Ajoute-le comme administrateur.")
        return
    if chat.type == "channel":
        bot_ok = bot_member.status in ("creator", "administrator") and getattr(bot_member, "can_post_messages", None) is not False
    else:  # groupe / supergroupe : être membre suffit (sauf restriction d'envoi)
        bot_ok = bot_member.status in ("creator", "administrator", "member") or (
            bot_member.status == "restricted" and getattr(bot_member, "can_send_messages", False)
        )
    if not bot_ok:
        await message.answer("❌ Le bot doit être administrateur (droit « Publier des messages ») d'une chaîne, "
                             "ou membre autorisé à écrire dans un groupe.")
        return
    existing = await repo.get_channel_by_chat(session, chat.id)
    if existing is not None:
        await state.clear()
        await message.answer("ℹ️ Cette chaîne est déjà enregistrée." if existing.owner_id == user_id
                             else "⛔ Cette chaîne est déjà enregistrée par un autre utilisateur.")
        return
    tag = f"@{chat.username}" if chat.username else (chat.title or str(chat.id))
    channel = await repo.add_user_channel(
        session, user_id, chat.id, chat.title or str(chat.id), tag, DEFAULT_NAME_TEMPLATE
    )
    await state.clear()
    logger.info("Chaîne utilisateur ajoutée : %s (%s) par %s", channel.title, channel.chat_id, user_id)
    await message.answer("✅ Chaîne ajoutée ! Personnalise-la ci-dessous.")
    await _render(message, channel)


# ============================================================================
# Menu d'une chaîne
# ============================================================================
@router.callback_query(F.data.startswith("ch:open:"))
async def cb_open(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await _render_list(cb, session, cb.from_user.id)
        return
    await _render(cb, ch)


@router.callback_query(F.data.startswith("ch:tog:"))
async def cb_toggle(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer("Chaîne introuvable.", show_alert=True)
        return
    ch.active = not ch.active
    await cb.answer("Activée" if ch.active else "Mise en pause")
    await _render(cb, ch)


@router.callback_query(F.data.startswith("ch:mode:"))
async def cb_mode(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    mode = (cb.data or "").split(":")[-1]
    if ch is None or mode not in ("video", "document"):
        await cb.answer()
        return
    ch.send_mode = mode
    await cb.answer("Mode : vidéo" if mode == "video" else "Mode : fichier")
    await _render(cb, ch)


@router.callback_query(F.data.startswith("ch:lang:"))
async def cb_lang(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    code = (cb.data or "").split(":")[-1]
    if ch is None:
        await cb.answer()
        return
    ch.default_lang = code if code in ("VF", "VOSTFR") else None
    await cb.answer(f"Langue : {ch.default_lang or 'auto'}")
    await _render(cb, ch)


@router.callback_query(F.data.startswith("ch:cv:"))
async def cb_convert(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    if not ch.convert_mp4 and not transcode.available():
        await cb.answer("FFmpeg n'est pas installé sur le serveur (voir README).", show_alert=True)
        return
    ch.convert_mp4 = not ch.convert_mp4
    await cb.answer("Conversion MP4 activée" if ch.convert_mp4 else "Conversion MP4 désactivée")
    await _render(cb, ch)


@router.callback_query(F.data.startswith("ch:prev:"))
async def cb_preview(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    name = preview_name(ch)
    await cb.answer()
    await cb.message.answer(f"👁 <b>Aperçu</b>\nLégende : <b>{esc(name)}</b>\nNom du fichier : "
                            f"<code>{esc(safe_filename(name))}.mp4</code>")


# --- suppression de la chaîne
@router.callback_query(F.data.startswith("ch:del:"))
async def cb_delete_ask(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    await cb.answer()
    await _edit(cb, f"🗑 Retirer <b>{esc(ch.title)}</b> du bot ? (Les messages déjà publiés restent dans ta chaîne.)",
                kb.markup([[kb.btn("✅ Oui, retirer", f"ch:delc:{ch.id}"), kb.btn("↩️ Annuler", f"ch:open:{ch.id}")]]))


@router.callback_query(F.data.startswith("ch:delc:"))
async def cb_delete(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is not None:
        await repo.delete_channel(session, ch.id)
        logger.info("Chaîne utilisateur retirée : %s par %s", ch.chat_id, cb.from_user.id)
    await cb.answer("Chaîne retirée")
    await _render_list(cb, session, cb.from_user.id)


# ============================================================================
# Tag / modèle / miniature
# ============================================================================
@router.callback_query(F.data.startswith("ch:tag:"))
async def cb_tag(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    await cb.answer()
    await state.set_state(SetTag.tag)
    await state.update_data(channel_id=ch.id)
    await cb.message.answer("🏷 Envoie le <b>tag</b> à afficher (ex : <code>@AnimeGalleryFR</code>), "
                            "ou <code>-</code> pour ne pas en mettre.\n/cancel pour annuler.")


@router.message(SetTag.tag, TEXT)
async def tag_save(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    ch = await _owned(session, data.get("channel_id"), message.from_user.id)
    await state.clear()
    if ch is None:
        await message.answer("❌ Chaîne introuvable.")
        return
    raw = message.text.strip()
    ch.tag = None if raw == "-" else raw[:64]
    await message.answer("✅ Tag enregistré.")
    await _render(message, ch)


@router.callback_query(F.data.startswith("ch:tplreset:"))
async def cb_template_reset(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    ch.name_template = DEFAULT_NAME_TEMPLATE
    await cb.answer("Modèle par défaut rétabli")
    await _render(cb, ch)


@router.callback_query(F.data.startswith("ch:tpl:"))
async def cb_template(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    await cb.answer()
    await state.set_state(SetTemplate.template)
    await state.update_data(channel_id=ch.id)
    await cb.message.answer(
        "✏️ <b>Modèle de nom</b>\nEnvoie ton modèle. Variables :\n" + VARS_HELP +
        f"\n\nPar défaut : <code>{esc(DEFAULT_NAME_TEMPLATE)}</code>\n"
        "→ <code>[@AnimeGalleryFR] Frieren EP01 S1 VF</code>\n"
        "Si la langue ou l'épisode est inconnu, la partie correspondante est simplement omise.\n/cancel pour annuler."
    )


@router.message(SetTemplate.template, TEXT)
async def template_save(message: Message, state: FSMContext, session: AsyncSession) -> None:
    error = validate_template(message.text)
    if error:
        await message.answer(f"❌ {esc(error)}\nRéessaie, ou /cancel.")
        return
    data = await state.get_data()
    ch = await _owned(session, data.get("channel_id"), message.from_user.id)
    await state.clear()
    if ch is None:
        await message.answer("❌ Chaîne introuvable.")
        return
    ch.name_template = message.text.strip()
    await message.answer("✅ Modèle enregistré.")
    await _render(message, ch)


@router.callback_query(F.data.startswith("ch:thumbdel:"))
async def cb_thumb_delete(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    ch.thumbnail = None
    await cb.answer("Miniature retirée")
    await _render(cb, ch)


@router.callback_query(F.data.startswith("ch:thumb:"))
async def cb_thumb(cb: CallbackQuery, session: AsyncSession, state: FSMContext) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    await cb.answer()
    await state.set_state(SetThumbnail.photo)
    await state.update_data(channel_id=ch.id)
    await cb.message.answer("🖼 Envoie ta <b>miniature</b> comme <b>photo</b> (pas en fichier). "
                            "Elle sera réduite à 320 px max, au format JPEG.\n/cancel pour annuler.")


@router.message(SetThumbnail.photo, F.photo)
async def thumb_save(message: Message, state: FSMContext, session: AsyncSession, bot: Bot) -> None:
    data = await state.get_data()
    ch = await _owned(session, data.get("channel_id"), message.from_user.id)
    if ch is None:
        await state.clear()
        await message.answer("❌ Chaîne introuvable.")
        return
    # Telegram n'accepte que des miniatures JPEG ≤ 200 Ko et ≤ 320 px : on prend la taille adaptée
    fitting = [p for p in message.photo if max(p.width, p.height) <= 320]
    photo = fitting[-1] if fitting else message.photo[0]
    buffer = io.BytesIO()
    await bot.download(photo, destination=buffer)
    content = buffer.getvalue()
    if not content or len(content) > THUMB_MAX_BYTES:
        await message.answer("❌ Miniature trop lourde (200 Ko max). Envoie une image plus simple.")
        return
    ch.thumbnail = content
    await state.clear()
    await message.answer("✅ Miniature enregistrée.")
    await _render(message, ch)


@router.message(SetThumbnail.photo)
async def thumb_invalid(message: Message) -> None:
    if message.text and message.text.startswith("/"):
        raise SkipHandler
    await message.answer("❌ Envoie une <b>photo</b> (pas un fichier). /cancel pour annuler.")


# ============================================================================
# Catégories des annonces automatiques
# ============================================================================
@router.callback_query(F.data.startswith("ch:gen:"))
async def cb_genres(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    await cb.answer()
    await _edit(cb, "🏷 <b>Genres des annonces automatiques</b>\nSans sélection : tous les genres.",
                kb.user_channel_genres_menu(ch))


@router.callback_query(F.data.startswith("ch:gt:"))
async def cb_genre_toggle(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    idx = _id(cb.data, 3)
    if ch is None or idx is None or not 0 <= idx < len(GENRES):
        await cb.answer()
        return
    genres = list(ch.genres or [])
    genre = GENRES[idx]
    genres.remove(genre) if genre in genres else genres.append(genre)
    ch.genres = genres
    await cb.answer()
    await _edit(cb, "🏷 <b>Genres des annonces automatiques</b>\nSans sélection : tous les genres.",
                kb.user_channel_genres_menu(ch))


@router.callback_query(F.data.startswith("ch:gc:"))
async def cb_genres_clear(cb: CallbackQuery, session: AsyncSession) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    ch.genres = []
    await cb.answer("Tous les genres")
    await _render(cb, ch)


# ============================================================================
# 📁 Envoi d'un fichier / d'une vidéo / d'un lien direct (fournis par l'utilisateur)
# ============================================================================
LINK_DISABLED = "⛔ L'envoi depuis un lien est désactivé par l'administrateur."


async def _link_enabled(session: AsyncSession) -> bool:
    return as_bool(await repo.get_setting(session, "allow_link_download"))


async def _reply(target: CallbackQuery | Message, text: str, markup=None) -> None:
    if isinstance(target, CallbackQuery):
        await target.message.answer(text, reply_markup=markup)  # type: ignore[union-attr]
    else:
        await target.answer(text, reply_markup=markup)


async def _prefill(state: FSMContext, info: FileInfo) -> str | None:
    """Pré-remplit titre / saison / épisode / langue depuis le nom du fichier (uniquement si l'épisode est reconnu)."""
    guess = parse_release_name(info.name)
    if guess.episode is None or not guess.title:
        return None
    data = await state.get_data()
    batch = bool(data.get("batch"))
    title = data.get("title") if batch and data.get("title") else guess.title[:120]
    season = guess.season or (data.get("season") if batch else None) or guess_season(title)
    update: dict = {"title": title, "season": season, "episode": guess.episode}
    if guess.lang:
        update.update(lang=guess.lang, lang_done=True)
    await state.update_data(**update)
    lang = f" {guess.lang}" if guess.lang else ""
    return f"🔎 Détecté : <b>{esc(title)}</b> — S{season} EP{guess.episode:02d}{lang}\n(tu pourras corriger au récapitulatif)"


async def _advance(target: CallbackQuery | Message, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    """Pose la prochaine question manquante, ou affiche le récapitulatif."""
    data = await state.get_data()
    if not data.get("title"):
        await state.set_state(SendFile.title)
        await _reply(target, "📝 Envoie le <b>nom de l'anime</b> (ex : <code>Sousou no Frieren</code>).")
        return
    if data.get("season") is None:
        await state.set_state(SendFile.season)
        await _reply(target, "Numéro de <b>saison</b> (ex : <code>1</code>), ou <code>-</code> pour 1.")
        return
    if data.get("episode") is None:
        await state.set_state(SendFile.episode)
        await _reply(target, "Numéro d'<b>épisode</b> (ex : <code>1</code>).")
        return
    ch = await _owned(session, data.get("channel_id"), target.from_user.id)
    if ch is None:
        await state.clear()
        await _reply(target, "❌ Chaîne introuvable. Recommence avec /send.")
        return
    if not data.get("lang_done"):
        await state.set_state(SendFile.lang)
        await _reply(target, "<b>Langue</b> de ce fichier :", kb.send_lang_menu(ch.default_lang))
        return
    await state.set_state(SendFile.confirm)
    text = await _confirmation_text(ch, data, settings)
    if isinstance(target, CallbackQuery):
        await _edit(target, text, kb.send_confirm_menu())
    else:
        await target.answer(text, reply_markup=kb.send_confirm_menu())


async def _start_send(message_or_cb: CallbackQuery | Message, state: FSMContext, ch: Channel, settings: Settings,
                      session: AsyncSession) -> None:
    await state.set_state(SendFile.file)
    await state.update_data(channel_id=ch.id)
    limit_note = "" if settings.local_bot_api_url else (
        "\n⚠️ Au-delà de <b>20 Mo</b>, Telegram ne permet pas au bot de renommer le fichier ni de changer sa miniature "
        "(la légende personnalisée reste appliquée). Un serveur Bot API local lève cette limite (voir README)."
    )
    link_note = ("\n🔗 Tu peux aussi coller un <b>lien direct https</b> d'un site autorisé (contenus libres de droits)."
                 if await _link_enabled(session) else "")
    await _reply(
        message_or_cb,
        f"📁 Envoie la <b>vidéo</b> ou le <b>fichier</b> à publier dans <b>{esc(ch.title)}</b>.\n"
        "Le bot republie uniquement ce que tu lui envoies, et tu dois avoir le droit de le diffuser."
        + link_note + limit_note + "\n/cancel pour annuler.",
    )


@router.callback_query(F.data.startswith("ch:send:"))
async def cb_send(cb: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None:
        await cb.answer()
        return
    await cb.answer()
    await state.clear()
    await _start_send(cb, state, ch, settings, session)


async def _after_file(
    target: CallbackQuery | Message, state: FSMContext, session: AsyncSession, settings: Settings, info: FileInfo
) -> None:
    await state.update_data(file=asdict(info))
    note = await _prefill(state, info)
    if note:
        await _reply(target, note)
    await _advance(target, state, session, settings)


@router.message(SendFile.file, F.video | F.document)
async def send_receive(message: Message, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    if message.video:
        v = message.video
        info = FileInfo(v.file_id, "video", v.file_size, v.file_name, v.mime_type, v.duration, v.width, v.height)
    else:
        d = message.document
        info = FileInfo(d.file_id, "document", d.file_size, d.file_name, d.mime_type)
    await _after_file(message, state, session, settings, info)


@router.message(SendFile.file, F.text.regexp(r"^https?://\S+$"))
async def send_receive_link(message: Message, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    if not await _link_enabled(session):
        await message.answer(LINK_DISABLED)
        return
    try:
        url = validate_url(message.text.strip(), settings.free_content_domains)
    except LinkError as exc:
        await message.answer(f"❌ {esc(str(exc))}")
        return
    info = FileInfo(file_id="", kind="video", name=filename_from_url(url), url=url)
    await _after_file(message, state, session, settings, info)


@router.message(SendFile.file)
async def send_receive_invalid(message: Message) -> None:
    if message.text and message.text.startswith("/"):
        raise SkipHandler
    lowered = (message.text or "").lower()
    if lowered.startswith("magnet:"):
        await message.answer("❌ Les liens torrent / magnet ne sont pas pris en charge. Envoie directement ta vidéo.")
        return
    await message.answer("❌ Envoie une vidéo, un fichier (document) ou un lien direct https. /cancel pour annuler.")


@router.message(Command("fetch"))
async def cmd_fetch(message: Message, command: CommandObject, session: AsyncSession, state: FSMContext,
                    settings: Settings) -> None:
    """/fetch <lien direct> : envoie une vidéo depuis un site autorisé (contenus libres de droits)."""
    await state.clear()
    if not await _allowed(session, message.from_user.id, settings):
        await message.answer("⛔ L'ajout de chaînes personnelles est désactivé pour le moment.")
        return
    if not await _link_enabled(session):
        await message.answer(LINK_DISABLED)
        return
    raw = (command.args or "").strip()
    if not raw:
        await message.answer(
            "Usage : <code>/fetch https://…/video.mp4</code>\nSites autorisés (contenus libres de droits) : "
            + (", ".join(settings.free_content_domains) or "aucun")
        )
        return
    try:
        url = validate_url(raw, settings.free_content_domains)
    except LinkError as exc:
        await message.answer(f"❌ {esc(str(exc))}")
        return
    channels = await repo.list_user_channels(session, message.from_user.id)
    if not channels:
        await message.answer("Tu n'as pas encore de chaîne. Utilise /mychannels pour en ajouter une.")
        return
    await state.update_data(pending_url=url)
    await message.answer(
        "🔗 Dans quelle chaîne / quel groupe publier cette vidéo ?",
        reply_markup=kb.markup([[kb.btn(f"📢 {c.title[:32]}", f"ch:fl:{c.id}")] for c in channels]),
    )


@router.callback_query(F.data.startswith("ch:fl:"))
async def cb_fetch_channel(cb: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings) -> None:
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    url = (await state.get_data()).get("pending_url")
    if ch is None or not url:
        await cb.answer("Session expirée : relance /fetch.", show_alert=True)
        return
    await cb.answer()
    info = FileInfo(file_id="", kind="video", name=filename_from_url(url), url=url)
    await state.set_data({"channel_id": ch.id})
    await state.set_state(SendFile.file)
    await _after_file(cb, state, session, settings, info)


@router.message(SendFile.title, TEXT)
async def send_title(message: Message, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    await state.update_data(title=message.text.strip()[:120])
    await _advance(message, state, session, settings)


@router.message(SendFile.season, TEXT)
async def send_season(message: Message, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    raw = message.text.strip()
    if raw == "-":
        raw = "1"
    if not raw.isdigit() or not 0 < int(raw) < 100:
        await message.answer("❌ Envoie un nombre entre 1 et 99.")
        return
    await state.update_data(season=int(raw))
    await _advance(message, state, session, settings)


@router.message(SendFile.episode, TEXT)
async def send_episode(message: Message, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    raw = message.text.strip()
    if not raw.isdigit() or not 0 < int(raw) < 10_000:
        await message.answer("❌ Envoie un nombre entier positif.")
        return
    await state.update_data(episode=int(raw))
    await _advance(message, state, session, settings)


async def _confirmation_text(ch: Channel, data: dict, settings: Settings) -> str:
    info = FileInfo(**data["file"])
    ctx = build_context(tag=ch.tag, title=data["title"], ep=data["episode"], season=data["season"], lang=data.get("lang"))
    label = render_template(ch.name_template or DEFAULT_NAME_TEMPLATE, ctx)
    ext = ".mp4" if (ch.convert_mp4 and transcode.available()) else info.ext
    lines = [
        "📋 <b>Récapitulatif</b>",
        f"Destination : {esc(ch.title)}",
        f"Légende : <b>{esc(label)}</b>",
        f"Fichier : <code>{esc(safe_filename(label) + ext)}</code>",
        f"Envoi : {'🎬 vidéo' if ch.send_mode == 'video' else '📄 fichier'} · miniature : {'oui' if ch.thumbnail else 'non'}"
        f" · conversion MP4 : {'oui' if ch.convert_mp4 else 'non'}",
    ]
    if info.url:
        host = info.url.split("/")[2] if "//" in info.url else info.url
        lines.append(f"🔗 Source : <code>{esc(host)}</code>")
    elif not can_customize(info, bool(settings.local_bot_api_url)):
        lines.append("\n⚠️ Fichier > 20 Mo : envoyé tel quel (nom, miniature et conversion impossibles), "
                     "seule la légende est personnalisée.")
    if ch.send_mode == "video" and info.kind == "document" and not ch.convert_mp4:
        lines.append("ℹ️ Le mode vidéo fonctionne surtout avec des fichiers MP4 (ou active la conversion MP4).")
    if info.url:
        lines.append("\n⚖️ En confirmant, tu certifies que ce contenu est <b>libre de droits</b> ou que tu détiens "
                     "les droits de le diffuser.")
    else:
        lines.append("\n⚖️ En confirmant, tu certifies avoir le droit de diffuser ce contenu.")
    return "\n".join(lines)


@router.callback_query(SendFile.lang, F.data.startswith("ch:sl:"))
async def send_lang(cb: CallbackQuery, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    await cb.answer()
    code = (cb.data or "").split(":")[-1]
    await state.update_data(lang=code if code in ("VF", "VOSTFR") else None, lang_done=True)
    await _advance(cb, state, session, settings)


@router.callback_query(SendFile.confirm, F.data == "ch:sedit")
async def send_edit(cb: CallbackQuery, state: FSMContext, session: AsyncSession, settings: Settings) -> None:
    await cb.answer()
    await state.update_data(title=None, season=None, episode=None, lang=None, lang_done=False, batch=False)
    await _advance(cb, state, session, settings)


@router.callback_query(F.data == "ch:scancel")
async def send_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer("Annulé")
    await state.clear()
    await _edit(cb, "↩️ Envoi annulé. /mychannels pour revenir à tes chaînes.", None)


@router.callback_query(SendFile.confirm, F.data == "ch:sgo")
async def send_go(cb: CallbackQuery, state: FSMContext, session: AsyncSession, bot: Bot, settings: Settings) -> None:
    await cb.answer("⏳ Envoi…")
    data = await state.get_data()
    await state.clear()
    ch = await _owned(session, data.get("channel_id"), cb.from_user.id)
    if ch is None or "file" not in data:
        await _edit(cb, "❌ Session expirée ou chaîne introuvable. Recommence avec /send.", None)
        return
    await session.commit()  # libère la transaction avant un envoi potentiellement long
    wait = "⏳ Envoi en cours… (les gros fichiers peuvent prendre un moment)"
    if ch.convert_mp4:
        wait += "\n🔄 Conversion MP4 activée : cela peut être long."
    await _edit(cb, wait, None)
    info = FileInfo(**data["file"])
    ctx = build_context(tag=ch.tag, title=data["title"], ep=data["episode"], season=data["season"], lang=data.get("lang"))
    try:
        result = await send_file(
            bot, ch, info, ctx, local_api=bool(settings.local_bot_api_url),
            convert_timeout=settings.ffmpeg_timeout_minutes * 60, domains=settings.free_content_domains,
        )
    except SendError as exc:
        await _edit(cb, f"❌ {esc(str(exc))}", None)
        return
    except TelegramForbiddenError:
        await _edit(cb, "❌ Le bot n'a plus le droit de publier ici. Vérifie ses droits dans la chaîne / le groupe.", None)
        return
    except TelegramAPIError as exc:
        logger.error("Envoi de fichier échoué (chaîne %s) : %s", ch.chat_id, exc)
        await _edit(cb, f"❌ Telegram a refusé l'envoi : {esc(str(exc))}", None)
        return
    except Exception:  # noqa: BLE001
        logger.exception("Erreur inattendue pendant l'envoi de fichier")
        await _edit(cb, "❌ Erreur inattendue pendant l'envoi. Consulte les logs.", None)
        return
    anime = await repo.find_or_create_manual_anime(session, data["title"])
    await repo.add_file_publication(session, anime.id, ch.id, result.message.message_id, result.filename)
    logger.info("Fichier publié : %s -> %s (user %s, source=%s, converti=%s)", result.filename, ch.chat_id,
                cb.from_user.id, "lien " + info.url if info.url else "telegram", result.converted)
    notes = list(result.notes)
    if not result.customized:
        notes.append("Envoyé tel quel (re-téléversement impossible : fichier trop gros pour le mode actuel ou "
                     "disque plein) : nom, miniature et conversion d'origine.")
    note = ("\n" + "\n".join("ℹ️ " + esc(n) for n in notes)) if notes else ""
    next_ep = data["episode"] + 1
    # Mémorise l'anime pour enchaîner le fichier suivant sans tout ressaisir
    await state.set_data({"batch": {
        "channel_id": ch.id, "title": data["title"], "season": data["season"], "lang": data.get("lang"),
        "lang_done": True, "episode": next_ep,
    }})
    await _edit(
        cb, f"✅ Publié dans <b>{esc(ch.title)}</b> : <code>{esc(result.filename)}</code>{note}",
        kb.markup([[kb.btn(f"➕ Fichier suivant (EP{next_ep:02d})", f"ch:snext:{ch.id}")],
                   [kb.btn("⬅️ Mes chaînes", "ch:list")]]),
    )


@router.callback_query(F.data.startswith("ch:snext:"))
async def cb_next_file(cb: CallbackQuery, session: AsyncSession, state: FSMContext, settings: Settings) -> None:
    batch = (await state.get_data()).get("batch")
    ch = await _owned(session, _id(cb.data), cb.from_user.id)
    if ch is None or not isinstance(batch, dict) or batch.get("channel_id") != ch.id:
        await cb.answer("Session expirée : relance /send.", show_alert=True)
        return
    await cb.answer()
    await state.set_data({**batch, "batch": True})
    await state.set_state(SendFile.file)
    await cb.message.answer(  # type: ignore[union-attr]
        f"📁 Envoie le fichier suivant : <b>{esc(batch['title'])}</b> S{batch['season']} EP{batch['episode']:02d}\n"
        "(le numéro d'épisode est repris du nom du fichier s'il y figure). /cancel pour arrêter."
    )
