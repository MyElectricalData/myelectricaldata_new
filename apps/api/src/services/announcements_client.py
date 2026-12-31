"""Lecture des messages d'information de la passerelle par le client installé (MED-317).

À la demande de l'interface, jamais par le planificateur. Le ciblage est fait par la passerelle d'après le
User-Agent : aucun jeton n'est envoyé, un client aux identifiants cassés reçoit donc aussi l'information.
Toute panne (passerelle ancienne en 404, injoignable, réponse illisible) vaut « aucun message ».
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

import httpx

from ..config import APP_VERSION, settings

logger = logging.getLogger(__name__)

# Un message désactivé disparaît au plus tard après cette durée
CACHE_TTL_SECONDS = 3 * 3600
# Après une panne : assez long pour ne pas ralentir chaque page, assez court pour revenir vite
FAILURE_TTL_SECONDS = 600
TIMEOUT_SECONDS = 5.0

# (messages, instant d'expiration) ; en mémoire du process, le client n'a qu'un worker
_cache: Optional[tuple[list[dict[str, Any]], float]] = None
# Remplacée par les tests
_clock = time.monotonic


def reset_cache() -> None:
    global _cache
    _cache = None


def _http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT_SECONDS)


def _parse_item(item: Any) -> Optional[dict[str, Any]]:
    """Champs connus d'un message, None s'il est inaffichable. Une gravité inconnue est gardée telle quelle."""
    if not isinstance(item, dict):
        return None
    identifier, title, body = item.get("id"), item.get("title"), item.get("body")
    if not isinstance(identifier, int) or not isinstance(title, str) or not isinstance(body, str):
        return None
    severity, link, revision = item.get("severity"), item.get("link"), item.get("revision")
    return {
        "id": identifier,
        "title": title,
        "body": body,
        "severity": severity if isinstance(severity, str) else "info",
        "link": link if isinstance(link, str) else None,
        "revision": revision if isinstance(revision, int) else 1,
    }


async def _read_gateway() -> list[dict[str, Any]]:
    async with _http_client() as client:
        response = await client.get(
            f"{settings.MED_API_URL.rstrip('/')}/announcements/client",
            headers={"User-Agent": f"MyElectricalData-Client/{APP_VERSION}"},
        )
    if response.status_code != 200:
        raise ValueError(f"HTTP {response.status_code}")
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise ValueError("réponse en échec")
    data = payload.get("data")
    items = data.get("announcements") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("liste absente")
    return [parsed for parsed in map(_parse_item, items) if parsed is not None]


async def fetch_announcements() -> list[dict[str, Any]]:
    """Messages à afficher, en cache quelques heures ; liste vide sur toute panne, jamais d'exception."""
    global _cache
    if _cache is not None and _clock() < _cache[1]:
        return _cache[0]
    try:
        messages, ttl = await _read_gateway(), CACHE_TTL_SECONDS
    except Exception as error:  # httpx.InvalidURL n'est pas une HTTPError
        logger.info("[ANNOUNCEMENTS] Messages de la passerelle non lus : %s %s", type(error).__name__, error)
        messages, ttl = [], FAILURE_TTL_SECONDS
    _cache = (messages, _clock() + ttl)
    return messages
