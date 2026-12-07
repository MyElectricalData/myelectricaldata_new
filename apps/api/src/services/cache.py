import json
import logging
import time
import redis.asyncio as redis
from redis.exceptions import RedisError
from typing import Any, Optional, cast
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
        """Delete all keys matching pattern"""
        if not self.redis_client:
            return 0

        try:
            keys = []
            async for key in self.redis_client.scan_iter(match=pattern):
                keys.append(key)

            if keys:
                return cast(int, await self.redis_client.delete(*keys))
            return 0
        except RedisError as e:
            self.warn_valkey("purge", e)
            return 0
        except Exception:
            return 0

    def make_cache_key(self, usage_point_id: str, endpoint: str, **kwargs: Any) -> str:
        """Generate cache key"""
        parts = [usage_point_id, endpoint]
        for key, value in sorted(kwargs.items()):
            parts.append(f"{key}:{value}")
        return ":".join(parts)


cache_service = CacheService()
