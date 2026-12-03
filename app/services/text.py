"""Nettoyage des textes renvoyés par les API."""
from __future__ import annotations

import html
import re

_TAG_RE = re.compile(r"<[^>]+>")


def clean_description(raw: str | None) -> str | None:
    if not raw:
        return None
    text = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = re.sub(r"\(Source:[^)]*\)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\[Written by[^\]]*\]", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or None
