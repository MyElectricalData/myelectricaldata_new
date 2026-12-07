"""MED-164 : pool Valkey du cache_service et erreurs Valkey journalisées.

redis-py 8.x (image de prod, installée sans verrou) plafonne le pool par défaut à 100 connexions et lève
MaxConnectionsError au-delà ; get_raw/set_raw l'avalaient sans rien dire, donc une rafale de lectures
devenait autant de « cache miss » silencieux (2 calculs generation-forecast mesurés à la sonde au lieu de 1).
"""

import logging

import pytest
import redis.asyncio as redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import MaxConnectionsError

from src.config import settings
from src.services import cache as cache_module
from src.services.cache import CacheService, build_redis_client

PDL = "12345678901234"


class FailingClient:
    """Client Valkey dont chaque commande échoue comme un pool saturé."""

    def __init__(self, exc: Exception) -> None:
        self.exc = exc
        self.calls = 0

    async def _fail(self, *args, **kwargs):
        self.calls += 1
        raise self.exc

    get = setex = delete = _fail


def valkey_warnings(caplog):
    return [r for r in caplog.records if r.levelno == logging.WARNING and r.name == cache_module.logger.name]


@pytest.mark.asyncio
async def test_pool_bloquant_borne_et_attente_bornee():
    client = build_redis_client("redis://127.0.0.1:6399/0")
    try:
        pool = client.connection_pool
        assert isinstance(pool, redis.BlockingConnectionPool)
        assert pool.max_connections == settings.REDIS_MAX_CONNECTIONS
        assert pool.timeout == settings.REDIS_POOL_TIMEOUT_SECONDS
        # Le délai d'attente d'une connexion reste bien sous les 60 s de nginx : il retombe en « miss », jamais en 504
        assert 0 < settings.REDIS_POOL_TIMEOUT_SECONDS < 60
        assert settings.REDIS_MAX_CONNECTIONS > 100
        assert client.auto_close_connection_pool or getattr(client, "_auto_close_connection_pool", False)
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.get_raw("generation_forecast:x"),
        lambda s: s.set_raw("generation_forecast:x", "{}", ttl=10),
    ],
    ids=["get_raw", "set_raw"],
)
async def test_erreur_valkey_raw_journalisee(caplog, call):
    service = CacheService()
    service.redis_client = FailingClient(MaxConnectionsError("Too many connections"))
    caplog.set_level(logging.WARNING)

    result = await call(service)

    assert result in (None, False)
    warnings = valkey_warnings(caplog)
    assert len(warnings) == 1
    assert "MaxConnectionsError" in warnings[0].getMessage()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.get(s.make_cache_key(PDL, "consumption_daily"), "secret"),
        lambda s: s.set(s.make_cache_key(PDL, "consumption_daily"), {"a": 1}, "secret"),
        lambda s: s.delete(s.make_cache_key(PDL, "consumption_daily")),
    ],
    ids=["get", "set", "delete"],
)
async def test_erreur_valkey_cle_chiffree_sans_pdl(caplog, call):
    service = CacheService()
    service.redis_client = FailingClient(RedisConnectionError("No connection available."))
    caplog.set_level(logging.WARNING)

    await call(service)

    warnings = valkey_warnings(caplog)
    assert len(warnings) == 1
    assert PDL not in warnings[0].getMessage()


@pytest.mark.asyncio
async def test_rafale_d_erreurs_une_ligne_par_fenetre(caplog, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: now[0])
    service = CacheService()
    service.redis_client = FailingClient(MaxConnectionsError("Too many connections"))
    caplog.set_level(logging.WARNING)

    for _ in range(50):
        assert await service.get_raw("tempo:x") is None
    assert len(valkey_warnings(caplog)) == 1

    now[0] += cache_module.VALKEY_WARNING_INTERVAL_SECONDS + 1
    assert await service.get_raw("tempo:x") is None
    warnings = valkey_warnings(caplog)
    assert len(warnings) == 2
    # Les 49 échecs tus entre deux lignes sont comptés, pas perdus
    assert "49" in warnings[1].getMessage()


@pytest.mark.asyncio
async def test_cle_chiffree_illisible_reste_silencieuse(caplog):
    """Un échec de déchiffrement n'est pas une panne Valkey : pas d'avertissement."""

    class Client:
        async def get(self, key):
            return b"pas-du-fernet"

    service = CacheService()
    service.redis_client = Client()
    caplog.set_level(logging.WARNING)

    assert await service.get(service.make_cache_key(PDL, "contract"), "secret") is None
    assert valkey_warnings(caplog) == []


@pytest.mark.asyncio
async def test_get_chiffre_avale_toute_exception_du_client():
    """Revue MED-164 : un get() qui plante autrement qu'en RedisError (socket brute) reste un « miss »,
    comme avant la scission du try : il ne doit jamais remonter jusqu'à la route."""
    service = CacheService()
    service.redis_client = FailingClient(OSError("connection reset"))
    assert await service.get("user:cache:x", "secret") is None


@pytest.mark.asyncio
async def test_cache_de_reponses_valkey_en_panne_une_ligne_par_operation_et_par_fenetre(monkeypatch, caplog):
    """Revue MED-164 : response_cache journalisait une ligne par requete (1000 par rafale Valkey en panne),
    il partage maintenant le limiteur de cache_service."""
    import asyncio

    from starlette.requests import Request

    from src.services import response_cache as response_cache_module
    from src.services.response_cache import SharedResponseCache

    client = FailingClient(MaxConnectionsError("Too many connections"))
    monkeypatch.setattr(cache_module.cache_service, "redis_client", client)
    monkeypatch.setattr(cache_module.cache_service, "_warned", {})
    cache = SharedResponseCache("test:med164:rafale", ttl=300, label="TEST")
    request = Request({"type": "http", "headers": []})

    async def compute() -> str:
        return "{}"

    caplog.set_level(logging.INFO)
    await asyncio.gather(*(cache.respond(request, f"k{i}", compute) for i in range(50)))

    lignes = [
        r
        for r in caplog.records
        if r.levelno == logging.WARNING and r.name in (cache_module.logger.name, response_cache_module.logger.name)
    ]
    # une pour la lecture, une pour l'ecriture : pas une par requete
    assert len(lignes) == 2, [r.getMessage() for r in lignes]
    assert client.calls >= 100
