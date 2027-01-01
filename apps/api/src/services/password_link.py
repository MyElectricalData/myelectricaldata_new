"""Lien de choix du mot de passe : un seul chemin pour « Mot de passe oublié » et l'administration (MED-336)."""

import logging
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import PasswordResetToken, User

logger = logging.getLogger(__name__)

LINK_LIFETIME = timedelta(hours=1)  # durée annoncée dans les mails et sur la page Utilisateurs


async def send_password_link(db: AsyncSession, user: User, send: Callable[[str, str], Awaitable[bool]]) -> bool:
    """Remplacer le lien du compte par un neuf et l'envoyer par `send(adresse, lien)` ; True si le mail est parti.

    Le mot de passe actuel n'est pas touché. L'appelant journalise l'issue, sans adresse ni lien (MED-331).
    """
    token = secrets.token_urlsafe(32)
    # Un envoi à la fois par compte : sans ce verrou, deux envois simultanés laissent deux liens valables
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    await db.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id))
    db.add(PasswordResetToken(user_id=user.id, token=token, expires_at=datetime.now(UTC) + LINK_LIFETIME))
    await db.commit()

    try:
        return await send(user.email, f"{settings.FRONTEND_URL}/reset-password?token={token}")
    except Exception as e:
        # Type seul : le texte de l'erreur peut citer l'adresse ou le lien (MED-331)
        logger.error(f"[PASSWORD_LINK] Sending failed for user {user.id}: {type(e).__name__}")
        return False
