"""MED-174 : les connexions Valkey ont des délais de lecture et connexion bornés."""

import asyncio
import time

import pytest
from redis.exceptions import TimeoutError

from src.config import settings
from src.services.cache import build_redis_client

DELAI_MAX = 6.0


def test_delais_par_defaut():
    """Les délais par défaut du pool valent cinq secondes."""
    client = build_redis_client("redis://127.0.0.1:6379/0")
    options = client.connection_pool.connection_kwargs
    assert options["socket_timeout"] == 5.0
    assert options["socket_connect_timeout"] == 5.0


def test_delais_surchargeables(monkeypatch):
    """Les réglages sont repris à la construction du client."""
    monkeypatch.setitem(settings.__dict__, "REDIS_SOCKET_TIMEOUT", 1.25)
    monkeypatch.setitem(settings.__dict__, "REDIS_SOCKET_CONNECT_TIMEOUT", 2.25)
    options = build_redis_client("redis://127.0.0.1:6379/0").connection_pool.connection_kwargs
    assert options["socket_timeout"] == 1.25
    assert options["socket_connect_timeout"] == 2.25


async def test_serveur_gele_expire_avant_six_secondes():
    """Une connexion acceptée sans réponse finit par lever TimeoutError."""
    connexions = []
    async def gele(reader, writer):
        connexions.append(writer)
        await reader.read()
    try:
        serveur = await asyncio.start_server(gele, "127.0.0.1", 0)
    except PermissionError:
        pytest.skip("socket local indisponible")
    port = serveur.sockets[0].getsockname()[1]
    client = build_redis_client(f"redis://127.0.0.1:{port}/0")
    debut = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(client.get("cle"), DELAI_MAX)
        assert time.monotonic() - debut < DELAI_MAX
    finally:
        await client.aclose()
        for writer in connexions:
            writer.close()
            await writer.wait_closed()
        serveur.close()
        await serveur.wait_closed()
