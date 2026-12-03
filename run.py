"""Point d'entrée : python run.py"""
import asyncio
import contextlib
import logging
import os

from aiohttp import ClientSession, web

from app.main import main

logger = logging.getLogger("keepalive")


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


async def _keepalive_loop(base_url: str, interval_seconds: int = 600) -> None:
    health_url = f"{base_url.rstrip('/')}/health"
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            async with ClientSession() as session:
                async with session.get(health_url, timeout=15) as resp:
                    logger.info("Keep-alive %s -> %s", health_url, resp.status)
        except Exception as exc:
            logger.warning("Keep-alive échoué sur %s : %s", health_url, exc)


async def _runner() -> None:
    http_runner = await _start_http_server()
    keepalive_url = (
        os.environ.get("KEEPALIVE_URL")
        or os.environ.get("RENDER_EXTERNAL_URL")
        or "https://rebecca-s72b.onrender.com"
    )
    keepalive_task = asyncio.create_task(_keepalive_loop(keepalive_url, interval_seconds=600))

    try:
        await main()
    finally:
        keepalive_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await keepalive_task
        await http_runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(_runner())
    except (KeyboardInterrupt, SystemExit):
        pass
