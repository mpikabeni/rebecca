"""Assemblage et démarrage du bot."""
from __future__ import annotations

import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import ErrorEvent

from app.bot.handlers import access, admin, callbacks, channels, planning, user
from app.bot.middlewares import AccessMiddleware, DbSessionMiddleware, UserTrackingMiddleware
from app.config import ConfigError, load_settings
from app.database import repositories as repo
from app.database.session import create_engine_and_factory, init_db
from app.logger import setup_logging
from app.services.publisher import Publisher
from app.services.scheduler import BotScheduler


async def main() -> None:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"❌ Configuration invalide : {exc}", file=sys.stderr)
        sys.exit(1)

    setup_logging(settings.log_level, settings.log_dir)
    log = logging.getLogger("app")

    engine, session_factory = create_engine_and_factory(settings.database_url, settings.db_echo)
    try:
        await init_db(engine)
        async with session_factory() as session:
            await repo.seed_defaults(session, settings.super_admin_ids)
            await session.commit()
    except Exception:  # noqa: BLE001
        log.exception("Connexion à PostgreSQL impossible : vérifie DB_* / DATABASE_URL dans .env")
        sys.exit(1)

    session = None
    if settings.local_bot_api_url:  # serveur Bot API local : fichiers jusqu'à 2 Go
        session = AiohttpSession(api=TelegramAPIServer.from_base(settings.local_bot_api_url, is_local=True), timeout=3600)
        log.info("Serveur Bot API local utilisé : %s", settings.local_bot_api_url)
    bot = Bot(token=settings.bot_token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        me = await bot.get_me()
    except TelegramUnauthorizedError:
        log.error("BOT_TOKEN refusé : vérifie le token. Avec un serveur Bot API local, vérifie aussi que le bot a été "
                  "déconnecté du cloud (python scripts/botapi_tool.py logout).")
        await bot.session.close()
        sys.exit(1)
    except Exception:  # noqa: BLE001
        log.exception("Connexion à Telegram impossible%s",
                      f" (serveur Bot API local : {settings.local_bot_api_url})" if settings.local_bot_api_url else "")
        await bot.session.close()
        sys.exit(1)
    log.info("Bot connecté : @%s", me.username)

    publisher = Publisher(bot, session_factory, settings)
    scheduler = BotScheduler(publisher, session_factory, settings)

    dp = Dispatcher(storage=MemoryStorage(), settings=settings, publisher=publisher, scheduler=scheduler)
    dp.update.outer_middleware(DbSessionMiddleware(session_factory))
    dp.update.outer_middleware(UserTrackingMiddleware())
    dp.update.outer_middleware(AccessMiddleware())  # 🔒 accès sur approbation d'un admin
    dp.include_router(access.user_router)
    dp.include_router(access.admin_router)
    dp.include_router(admin.router)
    dp.include_router(channels.router)
    dp.include_router(planning.router)
    dp.include_router(callbacks.router)
    dp.include_router(user.router)

    @dp.error()
    async def on_error(event: ErrorEvent) -> bool:
        logging.getLogger("app").error("Erreur non gérée", exc_info=event.exception)
        return True

    await scheduler.start()
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        log.info("Démarrage du polling — le bot fonctionne.")
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        log.info("Arrêt en cours…")
        scheduler.shutdown()
        await scheduler.close()
        await publisher.close()
        await bot.session.close()
        await engine.dispose()
