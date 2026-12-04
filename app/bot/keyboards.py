"""Claviers inline : publications, fiches utilisateur et panneau administrateur."""
from __future__ import annotations

from typing import Any, Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.constants import GENRES, GENRES_FR


def btn(text: str, callback: str | None = None, url: str | None = None) -> InlineKeyboardButton:
    if url:
        return InlineKeyboardButton(text=text, url=url)
    return InlineKeyboardButton(text=text, callback_data=callback)


def markup(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def deep_link(username: str, payload: str) -> str:
    return f"https://t.me/{username}?start={payload}"


# ----------------------------------------------------------------------------
# Publications de canal
# ----------------------------------------------------------------------------
def post_keyboard(anime: Any, bot_username: str) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if anime.watch_url:
        rows.append([btn("▶️ Regarder", url=anime.watch_url)])
    rows.append([btn("📚 Informations", url=deep_link(bot_username, f"info_{anime.id}"))])
    rows.append([btn("🔔 S'abonner aux nouveautés", url=deep_link(bot_username, f"sub_{anime.id}"))])
    return markup(rows)


# ----------------------------------------------------------------------------
# Messages privés (utilisateurs)
# ----------------------------------------------------------------------------
def info_keyboard(anime: Any, subscribed: bool, with_info_button: bool = False) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if anime.watch_url:
        rows.append([btn("▶️ Regarder", url=anime.watch_url)])
    if with_info_button:
        rows.append([btn("📚 Informations", f"info:{anime.id}")])
    if anime.site_url:
        rows.append([btn("🔗 Fiche détaillée", url=anime.site_url)])
    label = "🔕 Se désabonner de cet anime" if subscribed else "🔔 S'abonner aux nouveautés"
    rows.append([btn(label, f"sub:{anime.id}")])
    return markup(rows)


def notifications_keyboard(enabled: bool) -> InlineKeyboardMarkup:
    label = "🔕 Désactiver les annonces de nouveaux animes" if enabled else "🔔 Activer les annonces de nouveaux animes"
    return markup([[btn(label, "notif:toggle")]])


def subscriptions_keyboard(subs: Sequence[Any]) -> InlineKeyboardMarkup:
    return markup([[btn(f"❌ {s.anime.title[:40]}", f"unsub:{s.anime_id}")] for s in subs])


# ----------------------------------------------------------------------------
# Panneau administrateur
# ----------------------------------------------------------------------------
def admin_home(is_super: bool, pending: int = 0) -> InlineKeyboardMarkup:
    rows = [
        [btn("📡 APIs", "adm:apis"), btn("📢 Canaux", "adm:chs")],
        [btn("⚙️ Auto-publication", "adm:auto"), btn("🏷 Catégories", "adm:cats")],
        [btn("⏰ Horaires", "adm:hours"), btn("📊 Statistiques", "adm:stats")],
        [btn("📝 Publications", "adm:pubs:0"), btn("➕ Ajouter un anime", "adm:aa")],
        [btn(f"🔐 Accès{f' ({pending} en attente)' if pending else ''}", "adm:acc"), btn("🚀 Publier maintenant", "adm:run")],
    ]
    if is_super:
        rows.append([btn("👥 Administrateurs", "adm:admins")])
    return markup(rows)


def back_home() -> InlineKeyboardMarkup:
    return markup([[btn("🏠 Menu admin", "adm:home")]])


def apis_menu(sources: Sequence[Any]) -> InlineKeyboardMarkup:
    rows = []
    for s in sources:
        rows.append([
            btn(f"{'⏸ Désactiver' if s.enabled else '▶️ Activer'} {s.name[:18]}", f"adm:api_t:{s.id}"),
            btn("🗑", f"adm:api_d:{s.id}"),
        ])
    rows.append([btn("➕ Ajouter une API", "adm:api_add")])
    rows.append([btn("🏠 Menu admin", "adm:home")])
    return markup(rows)


def api_kinds() -> InlineKeyboardMarkup:
    return markup([
        [btn("AniList (GraphQL)", "adm:api_k:anilist"), btn("Jikan (REST)", "adm:api_k:jikan")],
    ])


def channels_menu(channels: Sequence[Any]) -> InlineKeyboardMarkup:
    rows = []
    for c in channels:
        rows.append([
            btn(f"{'⏸' if c.active else '▶️'} {c.title[:20]}", f"adm:ch_t:{c.id}"),
            btn("🏷", f"adm:ch_g:{c.id}"),
            btn("🗑", f"adm:ch_d:{c.id}"),
        ])
    rows.append([btn("➕ Ajouter un canal", "adm:ch_add")])
    rows.append([btn("🏠 Menu admin", "adm:home")])
    return markup(rows)


def _genre_rows(selected: set[str], prefix: str) -> list[list[InlineKeyboardButton]]:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for idx, genre in enumerate(GENRES):
        mark = "✅ " if genre in selected else ""
        row.append(btn(f"{mark}{GENRES_FR.get(genre, genre)}", f"{prefix}{idx}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def channel_genres_menu(channel: Any) -> InlineKeyboardMarkup:
    rows = _genre_rows(set(channel.genres or []), f"adm:ch_gt:{channel.id}:")
    rows.append([btn("♻️ Aucun filtre (catégories globales)", f"adm:ch_gc:{channel.id}")])
    rows.append([btn("⬅️ Canaux", "adm:chs")])
    return markup(rows)


def categories_menu(selected: set[str]) -> InlineKeyboardMarkup:
    rows = _genre_rows(selected, "adm:cat_t:")
    rows.append([btn("♻️ Tout publier (aucun filtre)", "adm:cat_c")])
    rows.append([btn("🏠 Menu admin", "adm:home")])
    return markup(rows)


def auto_menu(settings: dict[str, str]) -> InlineKeyboardMarkup:
    def onoff(key: str) -> str:
        return "✅" if settings.get(key) == "1" else "❌"

    mode = "⚡ Instantané" if settings.get("publish_mode") == "instant" else "⏰ Programmé"
    return markup([
        [btn(f"{onoff('auto_publish')} Publication automatique", "adm:tg:auto_publish")],
        [btn(f"{onoff('publish_episodes')} Nouveaux épisodes", "adm:tg:publish_episodes")],
        [btn(f"{onoff('publish_new_anime')} Nouveaux animes", "adm:tg:publish_new_anime")],
        [btn(f"{onoff('allow_user_channels')} Chaînes des utilisateurs", "adm:tg:allow_user_channels")],
        [btn(f"Mode : {mode} (changer)", "adm:mode")],
        [btn("⏰ Horaires", "adm:hours")],
        [btn("🏠 Menu admin", "adm:home")],
    ])


def hours_menu() -> InlineKeyboardMarkup:
    return markup([
        [btn("✏️ Modifier les horaires", "adm:hours_e")],
        [btn("⚙️ Auto-publication", "adm:auto"), btn("🏠 Menu", "adm:home")],
    ])


def pubs_menu(pubs: Sequence[Any], page: int, total: int, page_size: int) -> InlineKeyboardMarkup:
    rows = []
    for p in pubs:
        ep = f" ép.{p.episode.number}" if p.episode else ""
        rows.append([btn(f"#{p.id} {p.anime.title[:24]}{ep}", f"adm:pub:{p.id}")])
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:pubs:{page - 1}"))
    if (page + 1) * page_size < total:
        nav.append(btn("➡️", f"adm:pubs:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("🏠 Menu admin", "adm:home")])
    return markup(rows)


def pub_detail_menu(pub_id: int) -> InlineKeyboardMarkup:
    return markup([
        [btn("✏️ Modifier le texte", f"adm:pub_e:{pub_id}"), btn("🗑 Supprimer", f"adm:pub_d:{pub_id}")],
        [btn("⬅️ Publications", "adm:pubs:0")],
    ])


def confirm_delete_pub(pub_id: int) -> InlineKeyboardMarkup:
    return markup([[btn("✅ Oui, supprimer", f"adm:pub_dc:{pub_id}"), btn("↩️ Annuler", f"adm:pub:{pub_id}")]])


def admins_menu(admins: Sequence[Any]) -> InlineKeyboardMarkup:
    rows = [
        [btn(f"🗑 Retirer {a.telegram_id}", f"adm:ad_d:{a.telegram_id}")] for a in admins if a.role != "super"
    ]
    rows.append([btn("➕ Ajouter un admin", "adm:ad_add")])
    rows.append([btn("🏠 Menu admin", "adm:home")])
    return markup(rows)


def add_anime_menu() -> InlineKeyboardMarkup:
    return markup([
        [btn("🔎 Importer depuis AniList / MAL", "adm:aa_imp")],
        [btn("✍️ Saisie manuelle", "adm:aa_man")],
        [btn("🏠 Menu admin", "adm:home")],
    ])


def anime_actions(anime_id: int, language: str | None) -> InlineKeyboardMarkup:
    def mark(code: str | None, label: str) -> str:
        return f"{'✅ ' if language == code else ''}{label}"

    return markup([
        [btn("📢 Publier maintenant", f"adm:aa_pub:{anime_id}")],
        [btn("🎞 Publier avec un n° d'épisode", f"adm:aa_ep:{anime_id}")],
        [
            btn(mark("VF", "VF"), f"adm:aa_l:{anime_id}:VF"),
            btn(mark("VOSTFR", "VOSTFR"), f"adm:aa_l:{anime_id}:VOSTFR"),
            btn(mark(None, "Sans langue"), f"adm:aa_l:{anime_id}:none"),
        ],
        [btn("🏠 Menu admin", "adm:home")],
    ])


def search_results_menu(results: Sequence[Any]) -> InlineKeyboardMarkup:
    rows = []
    for i, r in enumerate(results):
        year = f" ({r.start_date.year})" if r.start_date else ""
        rows.append([btn(f"{r.title[:40]}{year}", f"adm:aa_pick:{i}")])
    rows.append([btn("🏠 Menu admin", "adm:home")])
    return markup(rows)


# ----------------------------------------------------------------------------
# Espace « Mes chaînes » (utilisateurs)
# ----------------------------------------------------------------------------
def user_channels_menu(channels: Sequence[Any]) -> InlineKeyboardMarkup:
    rows = [[btn(f"{'✅' if c.active else '⏸'} {c.title[:32]}", f"ch:open:{c.id}")] for c in channels]
    rows.append([btn("➕ Ajouter un canal / groupe", "ch:add")])
    return markup(rows)


def user_channel_menu(ch: Any) -> InlineKeyboardMarkup:
    def mark(cond: bool, label: str) -> str:
        return f"✅ {label}" if cond else label

    rows = [
        [btn("📁 Envoyer un fichier / une vidéo", f"ch:send:{ch.id}")],
        [btn("🏷 Tag", f"ch:tag:{ch.id}"), btn("✏️ Modèle de nom", f"ch:tpl:{ch.id}")],
        [btn("🖼 Miniature", f"ch:thumb:{ch.id}")]
        + ([btn("🗑 Retirer la miniature", f"ch:thumbdel:{ch.id}")] if ch.thumbnail else []),
        [btn(mark(ch.send_mode == "video", "🎬 Vidéo"), f"ch:mode:{ch.id}:video"),
         btn(mark(ch.send_mode == "document", "📄 Fichier"), f"ch:mode:{ch.id}:document"),
         btn(mark(ch.send_mode == "both", "🎬+📄 Les deux"), f"ch:mode:{ch.id}:both")],
        [btn(mark(ch.default_lang == "VF", "VF"), f"ch:lang:{ch.id}:VF"),
         btn(mark(ch.default_lang == "VOSTFR", "VOSTFR"), f"ch:lang:{ch.id}:VOSTFR"),
         btn(mark(ch.default_lang is None, "Auto"), f"ch:lang:{ch.id}:none")],
        [btn("🏷 Catégories", f"ch:gen:{ch.id}"), btn("👁 Aperçu", f"ch:prev:{ch.id}")],
        [btn("📅 Planning hebdomadaire", "pl:list")],
        [btn("↩️ Modèle par défaut", f"ch:tplreset:{ch.id}")],
        [btn("⏸ Mettre en pause" if ch.active else "▶️ Réactiver", f"ch:tog:{ch.id}"),
         btn("🗑 Retirer la chaîne", f"ch:del:{ch.id}")],
        [btn("⬅️ Mes chaînes", "ch:list")],
    ]
    return markup(rows)


def user_channel_genres_menu(ch: Any) -> InlineKeyboardMarkup:
    rows = _genre_rows(set(ch.genres or []), f"ch:gt:{ch.id}:")
    rows.append([btn("♻️ Tous les genres", f"ch:gc:{ch.id}")])
    rows.append([btn("⬅️ Retour", f"ch:open:{ch.id}")])
    return markup(rows)


def send_lang_menu(default: str | None) -> InlineKeyboardMarkup:
    def mark(code: str | None, label: str) -> str:
        return f"✅ {label}" if default == code else label

    return markup([[
        btn(mark("VF", "VF"), "ch:sl:VF"), btn(mark("VOSTFR", "VOSTFR"), "ch:sl:VOSTFR"),
        btn("Sans langue", "ch:sl:none"),
    ]])


def send_confirm_menu() -> InlineKeyboardMarkup:
    return markup([[btn("✅ Je confirme et j'envoie", "ch:sgo")], [btn("↩️ Annuler", "ch:scancel")]])


# ----------------------------------------------------------------------------
# Contrôle d'accès
# ----------------------------------------------------------------------------
ACCESS_LABELS = {"pending": "⏳ En attente", "approved": "✅ Approuvés", "rejected": "❌ Refusés", "blocked": "🚫 Bloqués"}


def access_request_keyboard(telegram_id: int) -> InlineKeyboardMarkup:
    return markup([
        [btn("✅ Accepter", f"acc:ok:{telegram_id}"), btn("❌ Refuser", f"acc:no:{telegram_id}")],
        [btn("🚫 Bloquer", f"acc:ban:{telegram_id}")],
    ])


def access_menu(required: bool, counts: dict[str, int]) -> InlineKeyboardMarkup:
    rows = [[btn(f"{'✅' if required else '❌'} Accès sur approbation", "adm:acc_req")]]
    for status, label in ACCESS_LABELS.items():
        rows.append([btn(f"{label} ({counts.get(status, 0)})", f"adm:acc_l:{status}:0")])
    rows.append([btn("➕ Accorder l'accès par ID", "adm:acc_add")])
    rows.append([btn("🏠 Menu admin", "adm:home")])
    return markup(rows)


def access_list_menu(users: Sequence[Any], status: str, page: int, total: int, page_size: int) -> InlineKeyboardMarkup:
    rows = []
    for u in users:
        name = (u.first_name or u.username or str(u.telegram_id))[:16]
        suffix = f":{status}:{page}"
        if status == "pending":
            rows.append([btn(f"✅ {name}", f"adm:acc_ok:{u.telegram_id}{suffix}"), btn(f"❌ {name}", f"adm:acc_no:{u.telegram_id}{suffix}")])
        elif status == "approved":
            rows.append([btn(f"🚫 Révoquer {name}", f"adm:acc_rv:{u.telegram_id}{suffix}")])
        else:
            rows.append([btn(f"✅ Accepter {name}", f"adm:acc_ok:{u.telegram_id}{suffix}")])
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"adm:acc_l:{status}:{page - 1}"))
    if (page + 1) * page_size < total:
        nav.append(btn("➡️", f"adm:acc_l:{status}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ Accès", "adm:acc")])
    return markup(rows)


# ----------------------------------------------------------------------------
# Planning hebdomadaire utilisateur
# ----------------------------------------------------------------------------
def planning_channels_menu(channels: Sequence[Any]) -> InlineKeyboardMarkup:
    rows = [[btn(f"📢 {c.title[:30]}", f"pl:channel:{c.id}")] for c in channels]
    rows.append([btn("➕ Ajouter une destination", "ch:add")])
    return markup(rows)

def planning_schedule_menu(episodes: Sequence[Any], selected: set[tuple[int, str]], channel_id: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    seen: set[int] = set()
    for ep in episodes:
        if ep.anime_id in seen:
            continue
        seen.add(ep.anime_id)
        rows.append([btn(f"🎬 {ep.anime.title[:34]}", f"pl:anime:{ep.anime_id}")])
        rows.append([
            btn(("✅ " if (ep.anime_id, "VF") in selected else "") + "VF", f"pl:toggle:{channel_id}:{ep.anime_id}:VF"),
            btn(("✅ " if (ep.anime_id, "VOSTFR") in selected else "") + "VOSTFR", f"pl:toggle:{channel_id}:{ep.anime_id}:VOSTFR"),
        ])
    rows.append([btn("⬅️ Mes destinations", "pl:list")])
    return markup(rows)

def planning_back_menu() -> InlineKeyboardMarkup:
    return markup([[btn("⬅️ Mes destinations", "pl:list")]])
