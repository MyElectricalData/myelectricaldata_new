"""Heure d'arrivée de la requête HTTP courante, pour le budget de la file Enedis (MED-176).

Un middleware ASGI pur pose `time.monotonic()` dans une ContextVar dès l'entrée de la requête, avant tout
autre middleware et avant l'attente d'une connexion PostgreSQL. Le limiteur Enedis (`RateLimiter.reserve`)
y lit le temps déjà écoulé pour refuser un appel qui ferait dépasser le budget de la requête entière.

ASGI pur et non BaseHTTPMiddleware : la valeur est posée dans le contexte de la tâche qui exécute
l'application, que les tâches filles (BaseHTTPMiddleware, dépendances) héritent par copie. Hors requête HTTP
(planificateur, jobs, tests), la valeur reste None et aucun budget ne s'applique.
"""

import time
from contextvars import ContextVar, Token

from starlette.types import ASGIApp, Receive, Scope, Send

_request_started_at: ContextVar[float | None] = ContextVar("med176_request_started_at", default=None)


def mark_request_start(at: float | None = None) -> Token[float | None]:
    """Pose l'heure d'arrivée (horloge monotone) de la requête courante ; rend le jeton de remise à zéro."""
    return _request_started_at.set(time.monotonic() if at is None else at)


def reset_request_start(token: Token[float | None]) -> None:
    _request_started_at.reset(token)


def request_elapsed(now: float | None = None) -> float | None:
    """Secondes écoulées depuis l'arrivée de la requête courante, None hors requête HTTP."""
    started = _request_started_at.get()
    if started is None:
        return None
    return (time.monotonic() if now is None else now) - started


class RequestStartMiddleware:
    """Middleware ASGI pur : horodate chaque requête HTTP à son entrée dans l'application."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = mark_request_start()
        try:
            await self.app(scope, receive, send)
        finally:
            reset_request_start(token)
