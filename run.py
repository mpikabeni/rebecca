import asyncio, logging, os
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from app import config, db
from app.bot import admin, public
from app.extra import watch

async def main():
    logging.basicConfig(level=logging.INFO)
    if not config.TOKEN or not config.ADMINS:
        raise SystemExit("BOT_TOKEN et ADMIN_IDS sont obligatoires")
    await db.init()
    session = AiohttpSession(api=TelegramAPIServer.from_base(config.API_URL, is_local=True)) if config.API_URL else None
    bot = Bot(config.TOKEN, session=session)
    dp = Dispatcher()
    dp.include_routers(admin, public)
    app = web.Application()  # contrôle de santé Render
    app.router.add_get("/", lambda _: asyncio.sleep(0, web.Response(text="ok")))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000"))).start()
    watcher = asyncio.create_task(watch(bot))
    try:
        await dp.start_polling(bot)
    finally:
        watcher.cancel()
        await runner.cleanup()

if __name__ == "__main__":
    asyncio.run(main())
