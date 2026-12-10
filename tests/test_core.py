import asyncio, shutil
import pytest
from app import db, media
from app.utils import allowed_url, render, safe_name

def test_names():
    assert safe_name(render("{anime}_EP{episode}.mp4", anime="Mon Anime: A/B", episode="01")) == "Mon_Anime_AB_EP01.mp4"
    assert len(safe_name("é" * 500 + ".mp4").encode()) <= 124

def test_urls():
    d = {"cdn.example.com"}
    assert allowed_url("https://cdn.example.com/a.mp4", d)
    for bad in ("http://cdn.example.com/a.mp4", "https://evil.com/a.mp4", "magnet:?xt=1", "https://cdn.example.com/a.torrent"):
        assert not allowed_url(bad, d)

def test_duplicates(tmp_path, monkeypatch):
    async def scenario():
        engine = db.engine_for(f"sqlite+aiosqlite:///{tmp_path}/t.db")
        monkeypatch.setattr(db, "engine", engine)
        monkeypatch.setattr(db, "Session", db.async_sessionmaker(engine))
        await db.init()
        assert await db.claim(1, 1, -1, "video")
        assert await db.claim(1, 1, -1, "video") is None
        await db.init()  # simule un redémarrage
        assert await db.claim(1, 1, -1, "video")
        await engine.dispose()
    asyncio.run(scenario())

@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg absent")
def test_ffmpeg(tmp_path):
    async def scenario():
        src, out = tmp_path / "a.mkv", tmp_path / "b.mp4"
        await media.run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:duration=2", src)
        await media.convert(src, out, 23)
        assert (await media.probe(out))["height"] == 360
        await media.thumbnail(out, tmp_path / "t.jpg")
        assert (tmp_path / "t.jpg").stat().st_size < 200_000
    asyncio.run(scenario())
