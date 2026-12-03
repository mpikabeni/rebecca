"""Textes réutilisables côté utilisateur."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from app.bot.keyboards import btn, markup


def access_prompt(status: str) -> tuple[str, InlineKeyboardMarkup | None]:
    """Message affiché à un utilisateur qui n'a pas (encore) accès au bot."""
    if status == "pending":
        return ("⏳ <b>Demande en cours d'examen</b>\nL'administrateur n'a pas encore répondu. "
                "Tu seras prévenu ici dès qu'il aura décidé."), None
    if status == "rejected":
        return "❌ <b>Ta demande d'accès a été refusée.</b>\nContacte l'administrateur si tu penses que c'est une erreur.", None
    if status == "blocked":
        return "⛔ Accès refusé.", None
    return (
        "🔒 <b>Accès restreint</b>\n\nCe bot est privé : l'administrateur doit approuver ton accès avant que tu "
        "puisses l'utiliser.\nAppuie sur le bouton ci-dessous pour envoyer ta demande.",
        markup([[btn("📨 Demander l'accès", "acc:request")]]),
    )
