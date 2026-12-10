"""Planning, modification, statistiques, profil et suivi RSS autorisé."""
import asyncio, html, logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import aiohttp, feedparser
from aiogram import Bot, F
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import delete, func, select
from app import config
from app.bot import Form, admin, public
from app.db import Anime, Publication, Release, Schedule, Session, Source
from app.utils import DAYS, allowed_url, parse_release, parse_slot

TZ = ZoneInfo("Africa/Brazzaville")

@admin.message(Form.edit, F.text, ~F.text.startswith("/"))
async def edit(m: Message, state: FSMContext):
    try:
        name, season, lang = [x.strip() for x in m.text.split("|")]
        assert name and len(name) <= 100 and int(season) > 0 and lang.upper() in ("VF", "VOSTFR")
        async with Session.begin() as s:
            a = await s.get(Anime, (await state.get_data())["aid"])
            a.name, a.season, a.language = name, int(season), lang.upper()
    except Exception:
        return await m.answer("Format invalide ou doublon. /cancel pour sortir.")
    await state.clear(); await m.answer("Modifié. /admin")

@admin.message(Form.plan, F.text, ~F.text.startswith("/"))
async def plan(m: Message, state: FSMContext):
    try:
        day, hour, episode = parse_slot(m.text)
    except ValueError:
        return await m.answer("Exemple : lundi 18:30 5")
    async with Session.begin() as s:
        await s.merge(Schedule(anime_id=(await state.get_data())["aid"], day=day, hour=hour, episode=episode))
    await state.clear(); await m.answer("Programmé. /planning")

async def planning_text() -> str:
    async with Session() as s:
        rows = (await s.execute(select(Schedule, Anime).join(Anime).order_by(Schedule.hour))).all()
        done = {}
        for p in await s.scalars(select(Publication).where(Publication.status == "done")):
            done[(p.anime_id, p.episode)] = p.created.replace(tzinfo=timezone.utc).astimezone(TZ)
    today, lines = datetime.now(TZ), ["Planning (heure de Brazzaville)"]
    for offset in range(7):
        date = today + timedelta(days=offset)
        lines.append(f"\n{DAYS[date.weekday()].title()} {date:%d/%m}")
        for p, a in rows:
            if p.day == date.weekday():
                at = done.get((a.id, p.episode))
                status = f"publié le {at:%d/%m à %H:%M}" if at else "en attente"
                lines.append(f"• {p.hour} (officiel) {a.name} S{a.season} EP{p.episode} {a.language} : {status}")
    return "\n".join(lines)[:4000]

@public.message(Command("planning"))
async def planning(m: Message):
    await m.answer(await planning_text())

@public.message(Command("profile"))
async def profile(m: Message):
    role = "administrateur" if m.from_user.id in config.ADMINS else "utilisateur"
    await m.answer(f"Identifiant : {m.from_user.id}\nRôle : {role}")

@admin.callback_query(F.data == "planning")
async def planning_button(c: CallbackQuery):
    await c.message.answer(await planning_text()); await c.answer()

@admin.callback_query(F.data == "stats")
async def stats(c: CallbackQuery):
    async with Session() as s:
        animes = await s.scalar(select(func.count(Anime.id)))
        rows = (await s.execute(select(Publication.status, func.count()).group_by(Publication.status))).all()
    counts = dict(rows)
    await c.message.answer(f"Animes : {animes}\nEnvois réussis : {counts.get('done', 0)}\nÉchecs : {counts.get('failed', 0)}")
    await c.answer()

@admin.message(Command("rss"))
async def rss(m: Message, command: CommandObject):
    action, _, value = (command.args or "").partition(" ")
    async with Session.begin() as s:
        if action == "add":
            if not allowed_url(value, config.DOMAINS):
                return await m.answer("Refusé : flux HTTPS d'un domaine autorisé uniquement.")
            if not await s.scalar(select(Source).filter_by(url=value)):
                s.add(Source(url=value))
        elif action == "del" and value.isdecimal():
            await s.execute(delete(Source).where(Source.id == int(value)))
        sources = (await s.scalars(select(Source))).all()
    await m.answer("\n".join(f"{x.id}. {x.url}" for x in sources) or "Aucun flux. /rss add URL | /rss del N")

async def check_feed(bot: Bot, url: str):
    if not allowed_url(url, config.DOMAINS):
        return
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as http:
        async with http.get(url, allow_redirects=False) as r:
            r.raise_for_status()
            body = await r.content.read(2_000_000)
    for e in feedparser.parse(body).entries[:20]:
        links = [e.get("link", "")] + [x.get("href", "") for x in e.get("enclosures", [])]
        if any(x.startswith("magnet:") or x.split("?")[0].endswith(".torrent") for x in links):
            continue
        guid = (e.get("id") or links[0] or e.get("title", ""))[:500]
        async with Session.begin() as s:
            if not guid or await s.get(Release, guid):
                continue
            title = e.get("title", "Sans titre")[:300]
            s.add(Release(guid=guid, title=title, link=links[0][:500]))
        info = parse_release(title)
        text = f"🔔 {html.unescape(title)}\nSaison {info['season']} · Épisode {info['episode']} · {info['language']}\n{links[0]}"
        for uid in config.ADMINS:
            try:
                await bot.send_message(uid, text[:4000])
            except Exception:
                logging.warning("Notification impossible pour %s", uid)

async def watch(bot: Bot):
    while True:
        try:
            async with Session() as s:
                urls = (await s.scalars(select(Source.url))).all()
            for url in urls:
                try:
                    await check_feed(bot, url)
                except Exception:
                    logging.exception("Flux en erreur : %s", url)
        except Exception:
            logging.exception("Surveillance RSS")
        await asyncio.sleep(900)

@public.message(Command("admin", "rss"), F.chat.type == "private")
async def denied(m: Message):
    await m.answer(f"Réservé à l'administrateur. Votre identifiant : {m.from_user.id} (variable ADMIN_IDS).")

@public.message(F.text.startswith("/"), F.chat.type == "private")
async def unknown(m: Message):
    await m.answer("Commande inconnue. /help")
