import asyncio, logging, tempfile
from pathlib import Path
import aiohttp
from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton as B, InlineKeyboardMarkup as K, Message
from sqlalchemy import delete, select
from app import config, media
from app.db import Anime, Publication, Session, claim
from app.utils import allowed_url, render, safe_name

public, admin = Router(), Router()
admin.message.filter(F.from_user.id.in_(config.ADMINS), F.chat.type == "private")
admin.callback_query.filter(F.from_user.id.in_(config.ADMINS))
lock = asyncio.Lock()  # un seul traitement à la fois

class Form(StatesGroup):
    add = State(); thumb = State(); chats = State(); template = State(); caption = State(); episode = State(); file = State(); edit = State(); plan = State()

PROMPTS = {"edit": "Format : Nom | saison | VF ou VOSTFR", "plan": "Jour, heure officielle, épisode (ex. lundi 18:30 5)",
           "thumb": "Envoyez la miniature (photo).", "chats": "Identifiants des canaux/groupes, séparés par des virgules (ex. -1001234567890).",
           "template": "Modèle : {anime} {season} {episode} {language} {resolution} {extension}",
           "caption": "Légende : {anime} {season} {episode} {language}", "episode": "Numéro de l'épisode ?"}

def kb(rows):
    return K(inline_keyboard=[[B(text=t, callback_data=d)] for t, d in rows])

@public.message(CommandStart())
@public.message(Command("help"))
async def start(m: Message):
    extra = "\n/admin : administration\n/rss : flux autorisés\n/cancel : annuler" if m.from_user.id in config.ADMINS else ""
    await m.answer("Anime Auto Publisher\n/list : animes\n/historique : dernières publications\n/planning\n/profile" + extra)

@public.message(Command("list"))
async def listing(m: Message):
    async with Session() as s:
        items = (await s.scalars(select(Anime).order_by(Anime.name))).all()
    await m.answer("\n".join(f"• {a.name} S{a.season} {a.language}" for a in items)[:4000] or "Aucun anime.")

@public.message(Command("historique"))
async def history(m: Message):
    async with Session() as s:
        q = select(Publication, Anime).join(Anime).where(Publication.status == "done")
        rows = (await s.execute(q.order_by(Publication.created.desc()).limit(15))).all()
    await m.answer("\n".join(f"{p.created:%d/%m} {a.name} EP{p.episode} {a.language}" for p, a in rows) or "Rien pour l'instant.")

@admin.message(Command("cancel"))
async def cancel(m: Message, state: FSMContext):
    await state.clear(); await m.answer("Annulé. /admin")

@admin.message(Command("admin"))
async def panel(m: Message):
    await m.answer("Administration", reply_markup=kb([("Ajouter un anime", "add"), ("Liste des animes", "list"), ("Planning hebdomadaire", "planning"), ("Statistiques", "stats")]))

@admin.callback_query(F.data == "add")
async def add(c: CallbackQuery, state: FSMContext):
    await state.set_state(Form.add); await c.message.answer("Format : Nom | saison | VF ou VOSTFR"); await c.answer()

@admin.message(Form.add, F.text, ~F.text.startswith("/"))
async def save_anime(m: Message, state: FSMContext):
    try:
        name, season, lang = [x.strip() for x in m.text.split("|")]
        assert name and len(name) <= 100 and int(season) > 0 and lang.upper() in ("VF", "VOSTFR")
        async with Session.begin() as s:
            s.add(Anime(name=name, season=int(season), language=lang.upper()))
    except Exception:
        return await m.answer("Format invalide ou anime déjà présent. /cancel pour sortir.")
    await state.clear(); await m.answer("Anime ajouté. /admin")

@admin.callback_query(F.data == "list")
async def choose(c: CallbackQuery):
    async with Session() as s:
        items = (await s.scalars(select(Anime).order_by(Anime.name))).all()
    await c.message.answer("Choisissez :" if items else "Aucun anime.", reply_markup=kb([(f"{a.name} S{a.season} {a.language}", f"a:{a.id}:show") for a in items[:50]]))
    await c.answer()

@admin.callback_query(F.data.startswith("a:"))
async def action(c: CallbackQuery, state: FSMContext):
    _, aid, act = c.data.split(":")
    await c.answer()
    async with Session.begin() as s:
        a = await s.get(Anime, int(aid))
        if not a:
            return await c.message.answer("Anime introuvable.")
        if act in PROMPTS:
            await state.set_state(getattr(Form, act)); await state.update_data(aid=a.id)
            return await c.message.answer(PROMPTS[act])
        if act == "delete":
            return await c.message.answer("Confirmer la suppression ?", reply_markup=kb([("Oui, supprimer", f"a:{a.id}:confirm")]))
        if act == "confirm":
            await s.execute(delete(Publication).where(Publication.anime_id == a.id))
            await s.delete(a)
            return await c.message.answer("Supprimé.")
        if act == "mode":
            a.mode = {"video": "document", "document": "both", "both": "video"}[a.mode]
        if act == "crf":
            a.crf = {0: 23, 23: 28, 28: 0}[a.crf]
        info = (f"{a.name} S{a.season} {a.language}\nFormat : {a.mode}\nCompression : {a.crf or 'aucune si H.264'}\n"
                f"Destinations : {a.chats or 'aucune'}\nMiniature : {'oui' if a.thumb else 'non'}\nNom : {a.template}")
        rows = [("Publier", "episode"), ("Modifier", "edit"), ("Programmer", "plan"), ("Miniature", "thumb"), ("Destinations", "chats"), ("Changer le format", "mode"),
                ("Changer la compression", "crf"), ("Renommage", "template"), ("Légende", "caption"), ("Supprimer", "delete")]
        await c.message.answer(info, reply_markup=kb([(t, f"a:{a.id}:{d}") for t, d in rows]))

async def store(m: Message, state: FSMContext, field: str, value):
    async with Session.begin() as s:
        a = await s.get(Anime, (await state.get_data())["aid"])
        if a:
            setattr(a, field, value)
    await state.clear(); await m.answer("Enregistré. /admin")

@admin.message(Form.thumb, F.photo)
async def set_thumb(m: Message, state: FSMContext, bot: Bot):
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp, "in.jpg"), Path(tmp, "out.jpg")
        await bot.download(m.photo[-1], src)
        await media.thumbnail(src, dst)
        await store(m, state, "thumb", dst.read_bytes())

@admin.message(Form.chats, F.text, ~F.text.startswith("/"))
async def set_chats(m: Message, state: FSMContext, bot: Bot):
    try:
        ids = list(dict.fromkeys(int(x) for x in m.text.split(",")))
        for i in ids:
            await bot.get_chat(i)
    except Exception:
        return await m.answer("Identifiant invalide ou bot absent du canal/groupe.")
    await store(m, state, "chats", ",".join(map(str, ids)))

@admin.message(Form.template, F.text, ~F.text.startswith("/"))
async def set_template(m: Message, state: FSMContext):
    await store(m, state, "template", m.text[:150])

@admin.message(Form.caption, F.text, ~F.text.startswith("/"))
async def set_caption(m: Message, state: FSMContext):
    await store(m, state, "caption", m.text[:800])

@admin.message(Form.episode, F.text, ~F.text.startswith("/"))
async def set_episode(m: Message, state: FSMContext):
    if not (m.text.isdecimal() and 0 < int(m.text) < 100000):
        return await m.answer("Entrez un numéro valide.")
    await state.update_data(ep=int(m.text)); await state.set_state(Form.file)
    await m.answer("Envoyez la vidéo ou un lien HTTPS autorisé (contenu que vous avez le droit de distribuer).")

async def fetch(url: str, dst: Path):
    if not allowed_url(url, config.DOMAINS):
        raise ValueError("Lien refusé : HTTPS et domaine autorisé obligatoires.")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3600)) as http:
        async with http.get(url, allow_redirects=False) as r:
            if r.status != 200:
                raise ValueError(f"Téléchargement impossible (HTTP {r.status})")
            size = 0
            with dst.open("wb") as f:
                async for chunk in r.content.iter_chunked(1 << 20):
                    size += len(chunk)
                    if size > config.MAX_MB * 1024 * 1024:
                        raise ValueError("Fichier trop volumineux")
                    f.write(chunk)

@admin.message(Form.file, F.video | F.document | F.text)
async def publish(m: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    async with Session() as s:
        a = await s.get(Anime, data["aid"])
    if not a or not a.chats:
        return await m.answer("Configurez d'abord une destination.")
    status = await m.answer("⏳ En file d'attente")
    try:
        async with lock:
            with tempfile.TemporaryDirectory() as tmp:
                src, out = Path(tmp, "source"), Path(tmp, "out.mp4")
                await status.edit_text("1/3 Téléchargement")
                if m.text:
                    await fetch(m.text.strip(), src)
                else:
                    f = await bot.get_file((m.video or m.document).file_id, request_timeout=3600)
                    await bot.download_file(f.file_path, src, timeout=3600)
                    if bot.session.api.is_local:  # libère le disque du serveur local
                        Path(f.file_path).unlink(missing_ok=True)
                await status.edit_text("2/3 Conversion")
                subs = await media.convert(src, out, a.crf)
                info = await media.probe(out)
                if out.stat().st_size > config.MAX_MB * 1024 * 1024:
                    raise ValueError(f"Résultat supérieur à {config.MAX_MB} Mo")
                values = dict(anime=a.name, season=f"{a.season:02}", episode=f"{data['ep']:02}", language=a.language,
                              resolution=f"{info['height']}p", extension="mp4")
                name = safe_name(render(a.template, **values))
                thumb = Path(tmp, "thumb.jpg")
                if a.thumb:
                    thumb.write_bytes(a.thumb)
                sent, skipped, errors = 0, 0, []
                await status.edit_text("3/3 Publication")
                for chat in map(int, a.chats.split(",")):
                    for kind in ("video", "document") if a.mode == "both" else (a.mode,):
                        pid = await claim(a.id, data["ep"], chat, kind)
                        if not pid:
                            skipped += 1
                            continue
                        result = "failed"
                        try:
                            args = dict(caption=render(a.caption, **values)[:1024], request_timeout=3600,
                                        thumbnail=FSInputFile(thumb) if a.thumb else None)
                            file = FSInputFile(out, filename=name)
                            if kind == "video":
                                await bot.send_video(chat, file, supports_streaming=True, width=info["width"],
                                                     height=info["height"], duration=info["duration"], **args)
                            else:
                                await bot.send_document(chat, file, disable_content_type_detection=True, **args)
                            result, sent = "done", sent + 1
                        except Exception as e:
                            logging.exception("Envoi échoué")
                            errors.append(f"{chat}: {e}")
                        async with Session.begin() as s:
                            (await s.get(Publication, pid)).status = result
        note = "" if subs else "\n⚠️ Sous-titres incompatibles retirés."
        await status.edit_text(f"Terminé : {sent} envoi(s), {skipped} doublon(s) ignoré(s).{note}\n" + "\n".join(errors)[:2000])
    except Exception as e:
        logging.exception("Traitement échoué")
        await status.edit_text(f"❌ {str(e)[:1000]}")
