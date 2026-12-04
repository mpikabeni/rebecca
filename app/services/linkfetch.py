"""Téléchargement d'une vidéo depuis un LIEN DIRECT HTTPS, limité à des domaines autorisés.

Pensé pour des contenus libres de droits ou dont l'utilisateur détient les droits (domaines configurés dans
FREE_CONTENT_DOMAINS). Les liens torrent / magnet ne sont volontairement PAS pris en charge : leur licence
ne peut pas être vérifiée.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import shutil
import socket
from urllib.parse import unquote, urljoin, urlparse

import httpx

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".ogv"}
MAX_REDIRECTS = 5
TOTAL_TIMEOUT = 3600  # secondes pour tout le téléchargement


class LinkError(Exception):
    """Lien refusé ou téléchargement impossible (message destiné à l'utilisateur)."""


def _host_allowed(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def validate_url(url: str, domains: tuple[str, ...], *, require_video_ext: bool = True) -> str:
    raw = (url or "").strip()
    lowered = raw.lower()
    if lowered.startswith("magnet:") or urlparse(lowered).path.endswith(".torrent"):
        raise LinkError("Les liens torrent / magnet ne sont pas pris en charge (licence invérifiable). "
                        "Envoie directement ta vidéo, ou un lien direct d'un site autorisé.")
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.hostname:
        raise LinkError("Le lien doit être un lien direct en https://.")
    if parsed.username or parsed.password or parsed.port not in (None, 443):
        raise LinkError("Lien non autorisé.")
    host = parsed.hostname.lower()
    try:
        ipaddress.ip_address(host)
        raise LinkError("Les adresses IP ne sont pas autorisées.")
    except ValueError:
        pass
    if not domains:
        raise LinkError("Aucun site autorisé n'est configuré par l'administrateur.")
    if not _host_allowed(host, domains):
        raise LinkError("Ce site n'est pas dans la liste des sources autorisées (contenus libres de droits) : "
                        + ", ".join(domains))
    if require_video_ext and os.path.splitext(unquote(parsed.path))[1].lower() not in VIDEO_EXTENSIONS:
        raise LinkError("Envoie un lien direct vers un fichier vidéo (.mp4, .mkv, .webm…).")
    return raw


def filename_from_url(url: str) -> str:
    return unquote(os.path.basename(urlparse(url).path)) or "video.mp4"


async def _ensure_public(host: str) -> None:
    """Refuse les noms qui pointent vers le réseau local (protection SSRF)."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise LinkError("Site injoignable.") from exc
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise LinkError("Adresse non autorisée.")


async def _download(url: str, dest: str, domains: tuple[str, ...], max_bytes: int) -> int:
    timeout = httpx.Timeout(30.0, read=60.0)
    headers = {"User-Agent": "AnimeAutoPublisher/1.0 (+telegram bot)"}
    async with httpx.AsyncClient(timeout=timeout, headers=headers, follow_redirects=False) as client:
        current = url
        for hop in range(MAX_REDIRECTS + 1):
            current = validate_url(current, domains, require_video_ext=(hop == 0))
            await _ensure_public(urlparse(current).hostname or "")
            async with client.stream("GET", current) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise LinkError("Redirection invalide.")
                    current = urljoin(current, location)
                    continue
                if response.status_code != 200:
                    raise LinkError(f"Le site a répondu HTTP {response.status_code}.")
                ctype = response.headers.get("content-type", "").split(";")[0].strip().lower()
                ext = os.path.splitext(unquote(urlparse(current).path))[1].lower()
                if not (ctype.startswith("video/") or ctype == "application/octet-stream" or ext in VIDEO_EXTENSIONS):
                    raise LinkError("Le lien ne pointe pas vers un fichier vidéo.")
                length = int(response.headers.get("content-length") or 0)
                if length and length > max_bytes:
                    raise LinkError(f"Fichier trop gros ({length // 1048576} Mo, limite {max_bytes // 1048576} Mo).")
                if length and shutil.disk_usage(os.path.dirname(dest) or ".").free < length * 1.2:
                    raise LinkError("Espace disque insuffisant sur le serveur.")
                total = 0
                with open(dest, "wb") as handle:
                    async for chunk in response.aiter_bytes(1024 * 256):
                        total += len(chunk)
                        if total > max_bytes:
                            raise LinkError(f"Fichier trop gros (limite {max_bytes // 1048576} Mo).")
                        handle.write(chunk)
                if total == 0:
                    raise LinkError("Fichier vide.")
                return total
        raise LinkError("Trop de redirections.")


async def download(url: str, dest: str, *, domains: tuple[str, ...], max_bytes: int) -> int:
    """Télécharge `url` vers `dest` (taille retournée). Lève LinkError avec un message lisible."""
    try:
        return await asyncio.wait_for(_download(url, dest, domains, max_bytes), TOTAL_TIMEOUT)
    except asyncio.TimeoutError as exc:
        raise LinkError("Téléchargement trop long : abandonné.") from exc
    except httpx.HTTPError as exc:
        logger.warning("Téléchargement par lien échoué : %s", type(exc).__name__)
        raise LinkError("Téléchargement impossible (erreur réseau).") from exc
