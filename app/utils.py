"""Petites fonctions utilitaires."""
from __future__ import annotations

import re

_HOUR_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def parse_hours(text: str) -> list[str] | None:
    """'9:00, 13:30 19:00' -> ['09:00', '13:30', '19:00'] ; None si invalide."""
    parts = [p for p in re.split(r"[,\s;]+", (text or "").strip()) if p]
    result: list[str] = []
    for part in parts:
        match = _HOUR_RE.match(part)
        if not match:
            return None
        result.append(f"{int(match.group(1)):02d}:{match.group(2)}")
    return sorted(set(result)) or None


def split_csv(value: str | None) -> list[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def as_bool(value: object) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on", "oui"}


def as_int(value: object, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default
