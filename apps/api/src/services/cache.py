import json
import logging
import re
import time
import redis.asyncio as redis
from fnmatch import translate
from redis.exceptions import RedisError
from typing import Any, AsyncIterator, Hashable, Mapping, Optional, TypeVar, cast
from cryptography.fernet import Fernet
from ..config import settings

logger = logging.getLogger(__name__)

# Une rafale d'échecs Valkey (pool saturé, Valkey en panne) donne une ligne par opération et par fenêtre,
# avec le nombre d'échecs tus depuis la ligne précédente.
VALKEY_WARNING_INTERVAL_SECONDS = 10.0


def build_redis_client(url: str) -> redis.Redis:
    """Client Valkey sur un pool BLOQUANT et borné (MED-164).

    Le pool par défaut de redis-py 8.x lève MaxConnectionsError au-delà de 100 connexions : pendant une
    rafale des clients auto-hébergés, chaque lecture en trop devenait un « cache miss » silencieux. Ici une
    commande attend une connexion libre, au plus REDIS_POOL_TIMEOUT_SECONDS. Le client possède le pool
    (from_pool) : le fermer ferme aussi ses connexions.
    """
    pool = redis.BlockingConnectionPool.from_url(
        url,
        max_connections=settings.REDIS_MAX_CONNECTIONS,
        timeout=settings.REDIS_POOL_TIMEOUT_SECONDS,
        # Délais explicites (MED-174) : redis-py 6.4 n'en a pas par défaut, 8.x 5 s ; un Valkey gelé lève
        # TimeoutError au lieu de bloquer la requête (et l'admission Enedis retombe sur son repli local)
        socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
        socket_connect_timeout=settings.REDIS_SOCKET_CONNECT_TIMEOUT,
        encoding="utf-8",
        decode_responses=False,
    )
    return redis.Redis.from_pool(pool)


# Clés par aller-retour SCAN. Sans count, Valkey en rend ~10 : un motif prenait ~65 s sur
# ~317 000 clés en prod, au-delà des 60 s de nginx (issue #241, MED-141).
SCAN_COUNT = 1000
# Clés par commande DEL, pour ne pas accumuler tout le résultat en mémoire.
DELETE_BATCH = 1000

# Clés par commande MGET (MED-280) : une plage de deux ans de courbes ferait sinon une réponse de plusieurs Mo,
# déchiffrée sans rendre la main à la boucle.
MGET_BATCH = 32

_GLOB_CHARS = "*?[\\"
K = TypeVar("K", bound=Hashable)


def _literal_prefix(pattern: str) -> str:
    """Partie littérale d'un motif glob, jusqu'au premier caractère spécial."""
    for i, char in enumerate(pattern):
        if char in _GLOB_CHARS:
            return pattern[:i]
    return pattern


def _server_match(patterns: list[str]) -> str:
    """MATCH envoyé à Valkey pour un parcours qui sert plusieurs motifs.

    Valkey lit tout le keyspace quel que soit MATCH ; un préfixe commun réduit seulement les clés
    renvoyées au client (ex. `consumption:*`, `logs:*`). Sans préfixe commun : `*`.
    """
    if len(patterns) == 1:
        return patterns[0]
    prefixes = [_literal_prefix(p) for p in patterns]
    common = prefixes[0]
    for prefix in prefixes[1:]:
        while not prefix.startswith(common):
            common = common[:-1]
    return f"{common}*"


def _compile(patterns: list[str]) -> re.Pattern[str]:
    """Une regex pour tous les motifs (sémantique de fnmatchcase), au lieu de P appels par clé."""
    return re.compile("|".join(f"(?:{translate(p)})" for p in patterns))


class CacheService:
    def __init__(self) -> None:
        self.redis_client: Optional[redis.Redis] = None
        self.ttl = settings.CACHE_TTL_SECONDS
        # opération -> (instant de la dernière ligne, échecs tus depuis)
        self._warned: dict[str, tuple[float, int]] = {}

    def warn_valkey(self, operation: str, error: Exception, key: Optional[str] = None) -> None:
        """Journalise un échec Valkey, une ligne par opération et par fenêtre.

        ``key`` n'est passée que pour les clés publiques : celles de make_cache_key commencent par un PDL.
        """
        now = time.monotonic()
        last, suppressed = self._warned.get(operation, (None, 0))
        if last is not None and now - last < VALKEY_WARNING_INTERVAL_SECONDS:
            self._warned[operation] = (last, suppressed + 1)
            return
        self._warned[operation] = (now, 0)
        where = f" ({key})" if key else ""
        tus = f", {suppressed} échec(s) tus depuis la ligne précédente" if suppressed else ""
        logger.warning(f"[CACHE] {operation} Valkey impossible{where} : {type(error).__name__}: {error}{tus}")

    async def connect(self) -> None:
        """Connect to Redis (graceful failure in client mode without Redis)"""
        try:
            self.redis_client = build_redis_client(settings.REDIS_URL)
            # Test connection
            await self.redis_client.ping()
            logger.info(
                "[CACHE] Connected to Redis/Valkey (pool bloquant, %s connexions, attente %s s)",
                settings.REDIS_MAX_CONNECTIONS,
                settings.REDIS_POOL_TIMEOUT_SECONDS,
            )
        except Exception as e:
            if self.redis_client is not None:
                await self.redis_client.aclose()
            if settings.CLIENT_MODE:
                # In client mode, Redis is optional - we use PostgreSQL for storage
                logger.info("[CACHE] Redis not available in client mode - using PostgreSQL only")
                self.redis_client = None
            else:
                # In server mode, Redis is required for caching
                logger.error(f"[CACHE] Failed to connect to Redis: {e}")
                raise

    async def disconnect(self) -> None:
        """Disconnect from Redis"""
        if self.redis_client:
            await self.redis_client.aclose()

    def _get_cipher(self, encryption_key: str) -> Fernet:
        """Get Fernet cipher with user's client_secret as key"""
        # Derive a valid Fernet key from client_secret
        from base64 import urlsafe_b64encode
        from hashlib import sha256

        key = urlsafe_b64encode(sha256(encryption_key.encode()).digest())
        return Fernet(key)

    async def get(self, key: str, encryption_key: str) -> Optional[dict[str, Any]]:
        """Get cached value and decrypt it"""
        if not self.redis_client:
            return None

        try:
            encrypted_data = await self.redis_client.get(key)
        except Exception as e:
            # Pas seulement RedisError : une exception brute du client reste un « miss », comme avant MED-164
            self.warn_valkey("lecture", e)
            return None
        try:
            if not encrypted_data:
                return None

            cipher = self._get_cipher(encryption_key)
            decrypted_data = cipher.decrypt(encrypted_data)
            return cast(dict[str, Any], json.loads(decrypted_data.decode()))
        except Exception:
            return None

    async def get_many(self, keys: list[str], encryption_key: str) -> list[Optional[dict[str, Any]]]:
        """`get` de plusieurs clés, dans l'ordre, par paquets de MGET_BATCH (MED-280).

        Une lecture par jour coûtait 15 allers-retours à une courbe de 7 jours refusée, soit un tiers du CPU de la
        requête pendant les rafales. Même contrat que `get`, clé par clé : une valeur absente, illisible ou
        chiffrée avec une autre clé vaut None sans toucher aux autres ; Valkey en panne vaut None pour le paquet.
        """
        values: list[Optional[dict[str, Any]]] = [None] * len(keys)
        if not self.redis_client:
            return values

        cipher: Optional[Fernet] = None
        for offset in range(0, len(keys), MGET_BATCH):
            try:
                batch = await self.redis_client.mget(keys[offset : offset + MGET_BATCH])
            except Exception as e:
                self.warn_valkey("lecture", e)
                continue
            for index, encrypted_data in enumerate(batch, offset):
                if not encrypted_data:
                    continue
                try:
                    cipher = cipher or self._get_cipher(encryption_key)
                    values[index] = json.loads(cipher.decrypt(encrypted_data).decode())
                except Exception:
                    continue
        return values

    async def set(self, key: str, value: dict[str, Any], encryption_key: str, ttl: Optional[int] = None) -> bool:
        """Encrypt and cache value"""
        if not self.redis_client:
            return False

        try:
            cipher = self._get_cipher(encryption_key)
            json_data = json.dumps(value).encode()
            encrypted_data = cipher.encrypt(json_data)

            cache_ttl = ttl if ttl is not None else self.ttl
            await self.redis_client.setex(key, cache_ttl, encrypted_data)
            return True
        except RedisError as e:
            self.warn_valkey("écriture", e)
            return False
        except Exception:
            return False

    async def delete(self, key: str) -> bool:
        """Delete cached value"""
        if not self.redis_client:
            return False

        try:
            await self.redis_client.delete(key)
            return True
        except RedisError as e:
            self.warn_valkey("suppression", e)
            return False
        except Exception:
            return False

    async def get_raw(self, key: str) -> Optional[str]:
        """Get cached value without decryption (for non-sensitive data)"""
        if not self.redis_client:
            return None

        try:
            data = await self.redis_client.get(key)
            if data:
                return data.decode() if isinstance(data, bytes) else data
            return None
        except RedisError as e:
            self.warn_valkey("lecture", e, key)
            return None
        except Exception:
            return None

    async def set_raw(self, key: str, value: str, ttl: Optional[int] = None) -> bool:
        """Cache value without encryption (for non-sensitive data)"""
        if not self.redis_client:
            return False

        try:
            cache_ttl = ttl if ttl is not None else self.ttl
            await self.redis_client.setex(key, cache_ttl, value)
            return True
        except RedisError as e:
            self.warn_valkey("écriture", e, key)
            return False
        except Exception:
            return False

    async def delete_pattern(self, pattern: str) -> int:
        """Delete all keys matching pattern (un parcours du keyspace, MATCH côté Valkey)."""
        return await self._scan_and_delete([pattern])

    async def delete_patterns(self, patterns: list[str]) -> int:
        """Delete all keys matching any of the patterns, in ONE pass over the keyspace.

        Un SCAN par motif reparcourt tout le keyspace à chaque fois (MATCH filtre après lecture
        de la page) : avec ~317 000 clés, trois motifs coûtaient trois parcours (MED-141), et une
        purge admin d'un compte à 4 PDL en coûtait 40 (MED-182). Ici un seul SCAN, filtré côté
        client par une regex compilée (glob Valkey ~ fnmatch pour `*`, `?` et `[...]`).
        """
        uniques = list(dict.fromkeys(patterns))
        if not uniques:
            return 0
        return await self._scan_and_delete(uniques)

    async def scan_matching(self, patterns: list[str]) -> AsyncIterator[str]:
        """Clés (décodées) qui répondent à l'un des motifs, en UN parcours SCAN par pages de SCAN_COUNT.

        Lève RedisError : à l'appelant de choisir entre avaler (purges) et signaler (logs/clear).
        """
        uniques = list(dict.fromkeys(patterns))
        if not self.redis_client or not uniques:
            return
        match = _server_match(uniques)
        regex = None if uniques == [match] else _compile(uniques)
        async for key in self.redis_client.scan_iter(match=match, count=SCAN_COUNT):
            name = key.decode() if isinstance(key, bytes) else key
            if regex is None or regex.match(name):
                yield name

    async def count_patterns(self, patterns: Mapping[K, str]) -> dict[K, int]:
        """Nombre de clés par motif, en UN parcours (chaque motif compté indépendamment).

        Lève RedisError, comme les SCAN qu'elle remplace dans les routes admin.
        """
        counts: dict[K, int] = {label: 0 for label in patterns}
        compiled = [(label, re.compile(translate(p))) for label, p in patterns.items()]
        async for name in self.scan_matching(list(patterns.values())):
            for label, regex in compiled:
                if regex.match(name):
                    counts[label] += 1
        return counts

    async def _scan_and_delete(self, patterns: list[str]) -> int:
        """SCAN par pages de SCAN_COUNT clés, DEL par lots, une seule fois par clé."""
        if not self.redis_client:
            return 0

        deleted = 0
        batch: list[str] = []
        try:
            async for name in self.scan_matching(patterns):
                batch.append(name)
                if len(batch) >= DELETE_BATCH:
                    deleted += cast(int, await self.redis_client.delete(*batch))
                    batch = []
            if batch:
                deleted += cast(int, await self.redis_client.delete(*batch))
            return deleted
        except RedisError as e:
            # Pas de motif dans le journal : il contient un PDL (MED-164, key non passée)
            self.warn_valkey("purge", e)
            return deleted
        except Exception:
            return deleted

    def make_cache_key(self, usage_point_id: str, endpoint: str, **kwargs: Any) -> str:
        """Generate cache key"""
        parts = [usage_point_id, endpoint]
        for key, value in sorted(kwargs.items()):
            parts.append(f"{key}:{value}")
        return ":".join(parts)


cache_service = CacheService()
