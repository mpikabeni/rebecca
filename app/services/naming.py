"""Modèles de noms : « [@AnimeGalleryFR] Nom de l'anime EP01 S1 VF ».

Variables disponibles dans un modèle :
  {tag}      tag de la chaîne (ex : @AnimeGalleryFR)
  {title}    nom de l'anime
  {ep}       numéro d'épisode (1)       {ep2}      sur 2 chiffres (01)
  {season}   numéro de saison (1)       {season2}  sur 2 chiffres (01)
  {lang}     VF / VOSTFR (vide si inconnue)
  {year}     année de sortie
Seules ces variables sont interprétées (aucune évaluation de code).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

ALLOWED_VARS = ("tag", "title", "title_en", "ep", "ep2", "season", "season2", "lang", "year")
VARS_HELP = (
    "<code>{tag}</code> tag de la chaîne · <code>{title}</code> nom de l'anime\n"
    "<code>{ep}</code> épisode (1) · <code>{ep2}</code> épisode (01)\n"
    "<code>{season}</code> saison (1) · <code>{season2}</code> saison (01)\n"
    "<code>{lang}</code> VF / VOSTFR (vide si inconnue) · <code>{year}</code> année"
)

_VAR_RE = re.compile(r"\{(\w+)\}")
_SEASON_PATTERNS = (
    re.compile(r"(\d+)\s*(?:st|nd|rd|th)\s+season", re.I),
    re.compile(r"\bseason\s*(\d+)\b", re.I),
    re.compile(r"\bsaison\s*(\d+)\b", re.I),
    re.compile(r"\bS(\d{1,2})\b"),
)


def guess_season(*titles: str | None) -> int:
    """Devine la saison depuis le titre (« 2nd Season », « Season 3 »…), 1 par défaut."""
    for title in titles:
        if not title:
            continue
        for pattern in _SEASON_PATTERNS:
            match = pattern.search(title)
            if match and 0 < int(match.group(1)) < 100:
                return int(match.group(1))
    return 1


def build_context(
    *, tag: str | None, title: str, ep: int | None = None, season: int | None = 1,
    lang: str | None = None, year: int | None = None, title_en: str | None = None,
) -> dict[str, str]:
    return {
        "tag": (tag or "").strip(),
        "title": title.strip(),
        "title_en": (title_en or "").strip(),
        "ep": str(ep) if ep is not None else "",
        "ep2": f"{ep:02d}" if ep is not None else "",
        "season": str(season) if season is not None else "",
        "season2": f"{season:02d}" if season is not None else "",
        "lang": lang if lang in ("VF", "VOSTFR") else "",
        "year": str(year) if year else "",
    }


def validate_template(template: str) -> str | None:
    """Retourne un message d'erreur, ou None si le modèle est valide."""
    if not template.strip():
        return "Le modèle est vide."
    if len(template) > 150:
        return "Le modèle est trop long (150 caractères maximum)."
    unknown = sorted({m for m in _VAR_RE.findall(template) if m not in ALLOWED_VARS})
    if unknown:
        return "Variable(s) inconnue(s) : " + ", ".join("{" + u + "}" for u in unknown)
    if "{title}" not in template:
        return "Le modèle doit contenir {title} (le nom de l'anime)."
    return None


def render_template(template: str, ctx: dict[str, str]) -> str:
    out = _VAR_RE.sub(lambda m: ctx.get(m.group(1), "") if m.group(1) in ALLOWED_VARS else m.group(0), template)
    out = re.sub(r"\b(?:EP|S)(?=\s|$)", "", out)   # « EP » / « S » orphelins si numéro inconnu
    out = re.sub(r"\[\s*\]|\(\s*\)", "", out)        # crochets / parenthèses vides (pas de tag)
    return re.sub(r"\s{2,}", " ", out).strip()


def safe_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" .")
    return cleaned[:180]


# ----------------------------------------------------------------------------
# Détection automatique depuis le nom d'un fichier (« [Groupe] Titre - 05 VOSTFR [1080p].mkv »)
# ----------------------------------------------------------------------------
@dataclass
class ReleaseGuess:
    title: str | None = None
    season: int | None = None
    episode: int | None = None
    lang: str | None = None


_VIDEO_EXT = (".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".ogv", ".ts", ".flv")
_NOISE = re.compile(
    r"\b(?:\d{3,4}p|\d{3,4}x\d{3,4}|x26[45]|h\.?26[45]|hevc|avc|web[-\s]?dl|web[-\s]?rip|bd[-\s]?rip|"
    r"blu[-\s]?ray|aac\d*|flac|dts|ac3|10[-\s]?bits?|multi|vostfr|vff?|french|raws?)\b", re.I)
_EP_PATTERNS = (
    re.compile(r"\bS(\d{1,2})\s*E(\d{1,4})\b", re.I),   # S01E05
    re.compile(r"\b(\d{1,2})x(\d{1,3})\b"),              # 1x05
    re.compile(r"\b(?:ep(?:isode)?|e)\.?\s*(\d{1,4})\b", re.I),  # EP05, E05, Episode 5
    re.compile(r"\s-\s(\d{1,4})(?:v\d)?\b"),             # « Titre - 05 »
)
_SEASON_TOKEN = re.compile(r"\bS(\d{1,2})\b")


def parse_release_name(filename: str | None) -> ReleaseGuess:
    """Devine titre / saison / épisode / langue depuis un nom de fichier. Rien n'est inventé : champs absents = None."""
    if not filename:
        return ReleaseGuess()
    name = os.path.basename(filename)
    base, ext = os.path.splitext(name)
    if ext.lower() not in _VIDEO_EXT:
        base = name
    lang = None
    if re.search(r"(?<![A-Za-z])VOSTFR(?![A-Za-z])", base, re.I):
        lang = "VOSTFR"
    elif re.search(r"(?<![A-Za-z])VFF?(?![A-Za-z])", base, re.I):
        lang = "VF"
    text = base.replace("_", " ")
    if " " not in text:
        text = text.replace(".", " ")
    text = re.sub(r"[\[\(][^\]\)]*[\]\)]", " ", text)
    text = re.sub(r"\s{2,}", " ", text).strip()

    season = episode = None
    cut = len(text)
    for pattern in _EP_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        if len(match.groups()) == 2:
            season, episode = int(match.group(1)), int(match.group(2))
        else:
            episode = int(match.group(1))
        cut = match.start()
        break
    title_part = text[:cut]
    token = _SEASON_TOKEN.search(title_part)
    if token and season is None:
        season = int(token.group(1))
        title_part = _SEASON_TOKEN.sub(" ", title_part)
    title = _NOISE.sub(" ", title_part)
    title = re.sub(r"\s{2,}", " ", title).strip(" -–_.,")
    if episode is not None and not 0 < episode < 10_000:
        episode = None
    if season is not None and not 0 < season < 100:
        season = None
    return ReleaseGuess(title=title or None, season=season, episode=episode, lang=lang)
