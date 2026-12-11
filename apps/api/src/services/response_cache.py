"""Cache partagé de réponses JSON publiques (MED-164).

Les clients auto-hébergés appellent les mêmes routes publiques à la même seconde (tempo à l'heure pile,
zen-flex tous les quarts d'heure) : sans cache, chaque appel relit la base et resérialise ~530 Ko.

- Valkey garde le corps JSON déjà compressé en gzip (TTL court) : compressé une fois par calcul.
- Dans le process, un seul calcul tourne par clé : les requêtes simultanées attendent la même tâche,
  protégée par ``asyncio.shield`` (un client parti n'annule pas le calcul des autres).
- Une erreur n'est jamais mise en cache : elle se propage à chaque requête qui attendait le calcul.
- L'époque fait partie de la clé : ``invalidate()`` l'incrémente, sans SCAN de Valkey (65 s sur 317k
  clés en prod, MED-141) ; les anciennes entrées expirent seules. Un calcul démarré avant
  l'invalidation ne réécrit pas le cache. Depuis MED-174 (plusieurs pods), l'époque est aussi publiée dans
  Valkey (``<préfixe>:epoch``, INCR par ``ainvalidate()``) et relue au plus une fois par seconde par pod :
  un autre pod cesse de servir l'ancienne réponse en moins d'une seconde au lieu d'attendre son TTL.
- Sans Valkey (ou Valkey en panne), chaque requête calcule, sans erreur.
"""

import asyncio
import gzip
import logging
import time
from collections.abc import Awaitable, Callable

from fastapi import Request
from fastapi.responses import Response

from .cache import cache_service

logger = logging.getLogger(__name__)

# Relecture de l'époque partagée : au plus une fois par seconde et par pod (une lecture Valkey de plus
# par seconde, pas par requête)
EPOCH_SYNC_SECONDS = 1.0

# Paramètre absent : valeur qui ne peut pas être une vraie date ni un vrai filtre
NO_VALUE = "*"


def accepts_gzip(request: Request) -> bool:
    """Le client accepte-t-il gzip ? (``gzip;q=0`` vaut refus)"""
    for part in request.headers.get("accept-encoding", "").lower().split(","):
        coding, _, params = part.strip().partition(";")
        if coding.strip() in ("gzip", "*"):
            return params.replace(" ", "") not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
    return False


class SharedResponseCache:
    """Cache d'une route : clé = préfixe, époque et paramètres résolus."""

    def __init__(self, prefix: str, ttl: int, label: str) -> None:
        self.prefix = prefix
        self.ttl = ttl
        self.label = label
        self._epoch = 0
        self._epoch_checked = 0.0
        self._inflight: dict[str, asyncio.Task[bytes]] = {}

    def key(self, *parts: object) -> str:
        values = [NO_VALUE if part is None else str(part) for part in parts]
        return ":".join([self.prefix, f"e{self._epoch}", *values])

    async def respond(self, request: Request, key: str, compute: Callable[[], Awaitable[str]]) -> Response:
        """Réponse servie depuis Valkey, depuis le calcul en cours, ou après un nouveau calcul."""
        key = await self._current_key(key)
        compressed = await self._read(key)
        if compressed is None:
            task = self._inflight.get(key)
            if task is None:
                task = asyncio.create_task(self._compute_and_store(key, compute))
                self._inflight[key] = task
                task.add_done_callback(self._forget(key))
            compressed = await asyncio.shield(task)
        return self._response(request, compressed)

    def invalidate(self) -> None:
        """Les réponses en cache et les calculs en cours ne seront plus servis (CE pod seulement)."""
        self._epoch += 1
        self._inflight.clear()

    async def ainvalidate(self) -> None:
        """Invalide pour TOUS les pods : bump local, puis époque partagée dans Valkey (sans Valkey : local)."""
        self.invalidate()
        client = cache_service.redis_client
        if client is None:
            return
        try:
            shared = int(await client.incr(self._epoch_key))
        except Exception as e:
            cache_service.warn_valkey("écriture réponse", e, self._epoch_key)
            return
        if shared > self._epoch:
            self._adopt(shared)

    @property
    def _epoch_key(self) -> str:
        return f"{self.prefix}:epoch"

    def _adopt(self, epoch: int) -> None:
        self._epoch = epoch
        self._inflight.clear()

    async def _current_key(self, key: str) -> str:
        """Aligne l'époque sur celle publiée par les autres pods, puis réécrit la clé si elle a changé."""
        now = time.monotonic()
        if now - self._epoch_checked < EPOCH_SYNC_SECONDS:
            return self._with_epoch(key)
        self._epoch_checked = now
        client = cache_service.redis_client
        if client is not None:
            try:
                value = await client.get(self._epoch_key)
                if value is not None and int(value) > self._epoch:
                    self._adopt(int(value))
            except Exception as e:
                cache_service.warn_valkey("lecture réponse", e, self._epoch_key)
        return self._with_epoch(key)

    def _with_epoch(self, key: str) -> str:
        """`key()` a été construite avant la lecture de l'époque partagée : la remplace par l'époque courante."""
        head = f"{self.prefix}:e"
        if not key.startswith(head):
            return key
        _, _, rest = key[len(head):].partition(":")
        return f"{head}{self._epoch}:{rest}"

    async def _compute_and_store(self, key: str, compute: Callable[[], Awaitable[str]]) -> bytes:
        epoch = self._epoch
        compressed = gzip.compress((await compute()).encode(), compresslevel=6)
        if epoch != self._epoch:
            logger.info(f"[{self.label}] calcul {key} périmé par un refresh, non mis en cache")
            return compressed
        stored = await self._write(key, compressed)
        logger.info(f"[{self.label}] calcul (cache miss) {key}, {len(compressed)} o gzip, mis en cache: {stored}")
        return compressed

    def _forget(self, key: str) -> Callable[["asyncio.Task[bytes]"], None]:
        def forget(task: "asyncio.Task[bytes]") -> None:
            if self._inflight.get(key) is task:
                del self._inflight[key]
            # Toutes les requêtes en attente ont pu partir : l'erreur est lue ici, jamais perdue en silence
            if not task.cancelled() and task.exception() is not None:
                logger.error(f"[{self.label}] calcul {key} en erreur : {task.exception()}")

        return forget

    @staticmethod
    def _response(request: Request, compressed: bytes) -> Response:
        headers = {"Vary": "Accept-Encoding"}
        if accepts_gzip(request):
            headers["Content-Encoding"] = "gzip"
            return Response(content=compressed, media_type="application/json", headers=headers)
        return Response(content=gzip.decompress(compressed), media_type="application/json", headers=headers)

    @staticmethod
    async def _read(key: str) -> bytes | None:
        client = cache_service.redis_client
        if client is None:
            return None
        try:
            data = await client.get(key)
        except Exception as e:
            cache_service.warn_valkey("lecture réponse", e, key)
            return None
        return data if isinstance(data, bytes) else None

    async def _write(self, key: str, compressed: bytes) -> bool:
        client = cache_service.redis_client
        if client is None:
            return False
        try:
            await client.setex(key, self.ttl, compressed)
            return True
        except Exception as e:
            cache_service.warn_valkey("écriture réponse", e, key)
            return False
