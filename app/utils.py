import re
from urllib.parse import urlsplit

def render(template: str, **values) -> str:
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template

def safe_name(name: str, limit: int = 120) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", "_", name).strip("._")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, "mp4"
    ext = ext[:8]
    return f"{stem.encode()[:limit].decode(errors='ignore') or 'video'}.{ext}"

def allowed_url(url: str, domains: set[str]) -> bool:
    try:
        p = urlsplit(url)
        host = p.hostname or ""
        if "nyaa" in host or "tsundere" in host:
            return False
        return (p.scheme == "https" and (p.hostname or "") in domains
                and not p.path.lower().endswith(".torrent"))
    except ValueError:
        return False

DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]

def parse_slot(text: str) -> tuple[int, str, int]:
    day, hour, episode = text.lower().split()
    h, m = map(int, hour.split(":"))
    if not (0 <= h < 24 and 0 <= m < 60 and 0 < int(episode) < 100000):
        raise ValueError("créneau invalide")
    return DAYS.index(day), f"{h:02}:{m:02}", int(episode)

def parse_release(title: str) -> dict:
    found = re.search(r"\bS(\d{1,2})\s*E(\d{1,4})\b", title, re.I)
    lang = re.search(r"\b(VOSTFR|VF)\b", title, re.I)
    return {"season": int(found[1]) if found else "?", "episode": int(found[2]) if found else "?",
            "language": lang[1].upper() if lang else "?"}
