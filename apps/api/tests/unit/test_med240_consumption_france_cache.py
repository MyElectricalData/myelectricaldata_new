"""MED-240 (rafale de 07:00Z) : cache partagé de GET /api/consumption-france.

Les clients < 2.30 appellent la route sans paramètre, tous à la même minute : un seul calcul par minute,
servi gzip depuis Valkey, sans connexion PG prise par la requête elle-même.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from src.models.database import get_db
from src.routers import consumption_france
from src.services.cache import cache_service
from src.services.response_cache import SharedResponseCache
from tests.unit.med164_support import FauxValkey

URL = "/api/consumption-france"
PREFIXE = "consumption_france:response"


class DbInterdite:
    """Session de la requête : la route servie par le cache ne doit jamais s'en servir."""

    async def execute(self, *args, **kwargs):
        raise AssertionError("la route a utilisé la session de la requête")

    async def commit(self):
        raise AssertionError("la route a utilisé la session de la requête")

    def in_transaction(self):
        return False


@pytest.fixture
def environnement(monkeypatch):
    valkey = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    monkeypatch.setattr(consumption_france.settings, "SERVER_MODE", True)
    etat = SimpleNamespace(appels=[], sessions=0, erreurs=[], valeur=1000.0)
    debut = datetime(2026, 12, 16, 6, 0)

    def ligne(valeur):
        return SimpleNamespace(type="REALISED", start_date=debut, end_date=debut + timedelta(minutes=15),
                               value=valeur, updated_date=debut)

    async def lire(db, consumption_type=None, start_date=None, end_date=None):
        etat.appels.append((consumption_type, start_date, end_date))
        valeur = etat.valeur
        await asyncio.sleep(0.05)
        if etat.erreurs:
            raise etat.erreurs.pop(0)
        return [ligne(valeur)]

    @asynccontextmanager
    async def session():
        etat.sessions += 1
        yield object()

    monkeypatch.setattr(consumption_france.rte_service, "get_consumption_france", lire)
    monkeypatch.setattr(consumption_france, "async_session_maker", session, raising=False)
    app = FastAPI()
    app.include_router(consumption_france.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: DbInterdite()
    etat.app = app
    etat.valkey = valkey
    return etat


@pytest.fixture
async def client(environnement):
    transport = httpx.ASGITransport(app=environnement.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def entrees(valkey):
    return {cle: valeur for cle, valeur in valkey.valeurs.items()
            if cle.startswith(f"{PREFIXE}:e") and not cle.endswith(":epoch")}


def verifier_succes(reponse):
    assert reponse.status_code == 200
    assert reponse.json()["success"] is True


def test_le_cache_et_la_fabrique_de_session_sont_exposes():
    cache = getattr(consumption_france, "consumption_cache", None)
    assert isinstance(cache, SharedResponseCache), "consumption_cache absent"
    assert cache.prefix == PREFIXE
    assert 1 <= cache.ttl <= 300
    assert callable(getattr(consumption_france, "async_session_maker", None)), "async_session_maker absent"


async def test_vingt_requetes_sans_parametre_un_seul_calcul_sans_session_de_requete(client, environnement):
    reponses = await asyncio.gather(*(client.get(URL) for _ in range(20)))
    for reponse in reponses:
        verifier_succes(reponse)
    assert len(environnement.appels) == 1
    assert environnement.sessions == 1
    assert all(reponse.json() == reponses[0].json() for reponse in reponses)
    assert len(entrees(environnement.valkey)) == 1


async def test_fenetre_par_defaut_arrondie_a_la_minute(client, environnement):
    reponse = await client.get(URL)
    verifier_succes(reponse)
    periode = reponse.json()["data"]["period"]
    debut = datetime.fromisoformat(periode["start"])
    fin = datetime.fromisoformat(periode["end"])
    assert debut.second == 0 and debut.microsecond == 0
    assert fin - debut == timedelta(days=2)
    maintenant = datetime.now(UTC)
    assert maintenant - timedelta(days=1, minutes=1) <= debut <= maintenant - timedelta(days=1)
    # la fenêtre lue en base est celle annoncée
    _, lu_debut, lu_fin = environnement.appels[0]
    assert (lu_debut, lu_fin) == (debut, fin)


async def test_reponse_inchangee_pour_le_client(client, environnement):
    reponse = await client.get(URL)
    corps = reponse.json()
    assert corps["data"]["short_term"] == [{
        "type": "REALISED",
        "values": [{
            "start_date": "2026-12-16T06:00:00",
            "end_date": "2026-12-16T06:15:00",
            "value": 1000.0,
            "updated_date": "2026-12-16T06:00:00",
        }],
    }]
    assert corps.get("error") is None


async def test_dates_explicites_entrees_distinctes(client, environnement):
    parametres = [{"start_date": "2026-12-15", "end_date": "2026-12-16"},
                  {"start_date": "2026-12-14", "end_date": "2026-12-15", "type": "D-1"}]
    reponses = [await client.get(URL, params=p) for p in parametres * 2]
    for reponse in reponses:
        verifier_succes(reponse)
    assert len(environnement.appels) == 2
    assert len(entrees(environnement.valkey)) == 2
    assert environnement.appels[1][0] == "D-1"


async def test_date_invalide_ni_calcul_ni_cache(client, environnement):
    reponse = await client.get(URL, params={"start_date": "pas-une-date"})
    assert reponse.status_code == 200
    assert reponse.json()["success"] is False
    assert reponse.json()["error"]["code"] == "INVALID_DATE"
    assert not environnement.appels
    assert not entrees(environnement.valkey)


async def test_erreur_de_lecture_jamais_mise_en_cache(client, environnement):
    environnement.erreurs.append(RuntimeError("base KO"))
    premiere = await client.get(URL)
    assert premiere.json()["success"] is False
    assert premiere.json()["error"]["code"] == "SERVER_ERROR"
    assert not entrees(environnement.valkey)
    seconde = await client.get(URL)
    verifier_succes(seconde)
    assert len(environnement.appels) == 2


async def test_ecriture_rte_invalide_le_cache(client, environnement, monkeypatch):
    premiere = await client.get(URL)
    environnement.valeur = 2000.0

    class FausseSession:
        async def execute(self, *args, **kwargs):
            return SimpleNamespace(scalar_one_or_none=lambda: None)

        def add(self, objet):
            pass

        async def commit(self):
            pass

        async def rollback(self):
            pass

    async def recuperer(**kwargs):
        return {"short_term": [{"type": "REALISED", "values": [
            {"start_date": "2026-12-16T07:00:00+01:00", "end_date": "2026-12-16T07:15:00+01:00", "value": 1}]}]}

    rte = consumption_france.rte_service
    monkeypatch.setattr(rte, "fetch_consumption_france", recuperer)
    assert await rte.update_consumption_france_cache(FausseSession()) == 1
    seconde = await client.get(URL)
    assert premiere.json()["data"]["short_term"][0]["values"][0]["value"] == 1000.0
    assert seconde.json()["data"]["short_term"][0]["values"][0]["value"] == 2000.0


async def test_synchro_client_invalide_le_cache(monkeypatch):
    from src.services.sync import SyncService

    monkeypatch.setattr(cache_service, "redis_client", FauxValkey())
    epoque = consumption_france.consumption_cache._epoch

    class FausseSession:
        async def execute(self, *args, **kwargs):
            return SimpleNamespace(scalar_one_or_none=lambda: None)

        def add(self, objet):
            pass

        async def commit(self):
            pass

    service = SyncService.__new__(SyncService)
    service.db = FausseSession()

    async def recent(*args):
        return False

    async def suivi(*args):
        return None

    async def passerelle():
        return {"success": True, "data": {"short_term": [{"type": "REALISED", "values": [
            {"start_date": "2026-12-16T06:00:00+00:00", "value": 1}]}]}}

    service._synced_recently = recent
    service._update_sync_tracker = suivi
    service.adapter = SimpleNamespace(get_consumption_france=passerelle)
    resultat = await service.sync_consumption_france()
    assert resultat["created"] == 1
    assert consumption_france.consumption_cache._epoch > epoque
