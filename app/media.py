import asyncio, json
from pathlib import Path

async def run(*cmd) -> bytes:
    proc = await asyncio.create_subprocess_exec(*map(str, cmd), stdout=-1, stderr=-1)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 7200)
    finally:
        if proc.returncode is None:
            proc.kill()
    if proc.returncode:
        raise RuntimeError(err.decode(errors="replace")[-500:])
    return out

async def probe(path: Path) -> dict:
    data = json.loads(await run("ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path))
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    duration = float(data["format"].get("duration", 0))
    if not video or duration <= 0:
        raise RuntimeError("Fichier vidéo invalide")
    return {"codec": video["codec_name"], "width": video["width"], "height": video["height"], "duration": int(duration)}

async def convert(src: Path, dst: Path, crf: int) -> bool:
    """Convertit en MP4. Renvoie False si les sous-titres ont dû être retirés."""
    info = await probe(src)
    vcodec = ["copy"] if crf == 0 and info["codec"] == "h264" else ["libx264", "-preset", "veryfast", "-crf", crf or 23, "-pix_fmt", "yuv420p"]
    base = ["ffmpeg", "-y", "-v", "error", "-i", src, "-map", "0:V:0", "-map", "0:a?", "-c:v", *vcodec, "-c:a", "aac", "-movflags", "+faststart"]
    try:
        await run(*base, "-map", "0:s?", "-c:s", "mov_text", dst)
        subs = True
    except RuntimeError:
        await run(*base, dst)
        subs = False
    await probe(dst)
    return subs

async def thumbnail(src: Path, dst: Path):
    await run("ffmpeg", "-y", "-v", "error", "-i", src, "-vf", "scale=320:320:force_original_aspect_ratio=decrease", "-frames:v", "1", "-q:v", "5", dst)
