"""Banc HTTP et Valkey en mémoire pour la liste publique des offres."""

import asyncio
import re
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event

from src.routers import admin, energy_offers
from src.services.cache import cache_service

from .med164_support import FauxValkey as ValkeyAvecExpiration
from .med312_support import ouvrir_banc

URL = "/energy/offers"
PREFIXE = "energy_offers:response"
EPOQUE = f"{PREFIXE}:epoch"
GZIP = {"Accept-Encoding": "gzip"}
SELECT_OFFRES = re.compile(r'^\s*SELECT\b.*?\b(?:FROM|JOIN)\s+"?energy_offers\b', re.I | re.S)


class FauxValkey(ValkeyAvecExpiration):
    async def incr(self, cle):
        valeur = int(await self.get(cle) or 0) + 1
        self.valeurs[cle] = str(valeur).encode()
        return valeur

    async def close(self):
        """Le routeur admin ferme le client après consultation de l'aperçu."""

    def entrees(self):
        return {cle: valeur for cle, valeur in self.valeurs.items() if cle.startswith(f"{PREFIXE}:") and cle != EPOQUE}

    def verifier_absence(self):
        assert not [cle for cle in self.valeurs if cle.startswith("energy_offers:")]


class ValkeySansMarqueur(FauxValkey):
    """La lecture du marqueur échoue (pool saturé, délai dépassé), celle des listes réussit."""

    def __init__(self, valkey):
        super().__init__()
        self.__dict__.update(valkey.__dict__)

    async def get(self, cle):
        await asyncio.sleep(0)
        if cle == EPOQUE:
            raise ConnectionError("délai dépassé")
        return await super().get(cle)


class ValkeyEnPanne:
    async def indisponible(self, *args, **kwargs):
        raise ConnectionError("Valkey injoignable")

    get = set = setex = incr = delete = ttl = close = indisponible


@pytest.fixture(name="banc")
async def banc_offres(postgres_url, monkeypatch):
    async with ouvrir_banc(postgres_url, monkeypatch) as banc:
        banc.client._transport.app.include_router(admin.router)
        banc.valkey = FauxValkey()
        banc.monkeypatch = monkeypatch
        monkeypatch.setattr(cache_service, "redis_client", banc.valkey)
        monkeypatch.setattr(admin, "_get_redis_client", AsyncMock(return_value=banc.valkey))
        monkeypatch.setattr(energy_offers, "async_session_maker", banc.sessions, raising=False)

        # La session HTTP et la session propre au calcul utilisent deux moteurs distincts.
        banc.selects = []

        def compter(conn, cursor, statement, parameters, context, executemany):
            if SELECT_OFFRES.search(statement):
                banc.selects.append(statement)

        for moteur in {banc.moteur, banc.temoin}:
            event.listen(moteur.sync_engine, "before_cursor_execute", compter)
        yield banc


def succes(reponse, statut=200):
    assert reponse.status_code == statut, reponse.text
    corps = reponse.json()
    assert corps["success"] is True, corps
    return corps


def sans_horodatage(corps):
    return {cle: valeur for cle, valeur in corps.items() if cle != "timestamp"}


async def lire(banc, historique=False, *, encodage="gzip", **filtres):
    return await banc.client.get(
        URL,
        params={"include_history": historique, **filtres},
        headers={"Accept-Encoding": encodage},
    )
