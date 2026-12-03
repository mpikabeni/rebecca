"""Point d'entrée : python run.py"""
import asyncio
import os

from aiohttp import web

from app.main import main[cite: 2]


async def _healthcheck(request: web.Request) -> web.Response:
    return web.Response(text="OK")


async def _start_http_server() -> web.AppRunner:
    app = web.Application()
    app.router.add_get("/", _healthcheck)
    app.router.add_get("/health", _healthcheck)

    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    return runner


async def _runner() -> None:
    http_runner = await _start_http_server()
    try:
        await main()[cite: 2]
    finally:
        await http_runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(_runner())
    except (KeyboardInterrupt, SystemExit):
        pass
