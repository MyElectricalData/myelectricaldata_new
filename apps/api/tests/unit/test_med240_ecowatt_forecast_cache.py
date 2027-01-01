"""MED-240 : contrat du cache partagé des prévisions EcoWatt."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from src.middleware import get_current_user
from src.models.database import get_db
from src.models.ecowatt import EcoWattResponse
from src.routers import admin_rte, ecowatt
from src.services.cache import cache_service
from src.services.response_cache import SharedResponseCache
from tests.unit.med164_support import FauxValkey

URL = "/api/ecowatt/forecast"


@pytest.fixture
def environnement(monkeypatch):
    valkey = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    monkeypatch.setattr(ecowatt.settings, "SERVER_MODE", True)
    etat = SimpleNamespace(appels=[], quotas=[], erreurs=[], valeur=1, sessions=0,
                           demarre=asyncio.Event(), continuer=None, autorise=True)
    instant = datetime(2026, 10, 1, 12, tzinfo=UTC)

    def ligne(valeur):
        return SimpleNamespace(id=1, periode=instant, dvalue=valeur, message="Signal",
                               values=[valeur] * 24, hdebut=0, hfin=23,
                               generation_datetime=instant, created_at=instant, updated_at=instant)

    etat.ligne = ligne

    class FauxDb:
        async def execute(self, requete):
            etat.appels.append(requete)
            valeur = etat.valeur
            etat.demarre.set()
            if etat.continuer is not None:
                await etat.continuer.wait()
            else:
                await asyncio.sleep(0.05)
            if etat.erreurs:
                raise etat.erreurs.pop(0)
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [ligne(valeur)]))

    db = FauxDb()

    @asynccontextmanager
    async def session():
        etat.sessions += 1
        yield db

    async def quota(*args):
        etat.quotas.append(args)
        return (True, len(etat.quotas), 100) if etat.autorise else (False, 11, 10)

    async def actualiser(db):
        return 1

    monkeypatch.setattr(ecowatt, "async_session_maker", session, raising=False)
    monkeypatch.setattr(ecowatt.rate_limiter, "increment_and_check", quota)
    monkeypatch.setattr(ecowatt.rte_service, "update_ecowatt_cache", actualiser)
    app = FastAPI()
    app.include_router(ecowatt.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=42, is_admin=False, email="admin@test")
    app.dependency_overrides[get_db] = lambda: db
    etat.app = app
    etat.valkey = valkey
    return etat


@pytest.fixture
async def client(environnement):
    transport = httpx.ASGITransport(app=environnement.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def verifier_succes(reponse):
    assert reponse.status_code == 200
    assert reponse.json()["success"] is True


def entrees(valkey):
    return {cle: valeur for cle, valeur in valkey.valeurs.items()
            if cle.startswith("ecowatt:forecast:response:e") and not cle.endswith(":epoch")}


async def rafraichir(route):
    resultat = await route(current_user=SimpleNamespace(id="admin", email="admin@test"), db=object())
    assert resultat.success is True


def test_le_cache_et_la_fabrique_de_session_sont_exposes():
    assert isinstance(getattr(ecowatt, "forecast_cache", None), SharedResponseCache), "forecast_cache absent"
    assert ecowatt.forecast_cache.prefix == "ecowatt:forecast:response"
    assert 1 <= ecowatt.forecast_cache.ttl <= 600
    assert callable(getattr(ecowatt, "async_session_maker", None)), "async_session_maker absent"


async def test_vingt_requetes_concurrentes_ne_declenchent_qu_un_calcul(client, environnement):
    reponses = await asyncio.gather(*(client.get(URL) for _ in range(20)))
    for reponse in reponses:
        verifier_succes(reponse)
    assert len(environnement.quotas) == 20
    # chemin de la route : sans le préfixe d'include_router sous FastAPI >= 0.121 (MED-240), avec sous 0.118
    assert all(args[:3] == (42, False, False) and args[3].endswith("/ecowatt/forecast") for args in environnement.quotas)
    assert len(environnement.appels) == 1
    assert environnement.sessions == 1
    assert all(reponse.json() == reponses[0].json() for reponse in reponses)


async def test_quota_depasse_sans_calcul_ni_lecture_valkey(client, environnement, monkeypatch):
    environnement.autorise = False
    lectures = []
    async def lecture(cle):
        lectures.append(cle)
        return None
    monkeypatch.setattr(environnement.valkey, "get", lecture)
    reponse = await client.get(URL)
    assert reponse.status_code == 429
    assert len(environnement.quotas) == 1
    assert not environnement.appels
    assert not lectures


async def test_deux_requetes_identiques_partagent_le_cache(client, environnement):
    premiere = await client.get(URL)
    seconde = await client.get(URL)
    verifier_succes(premiere)
    verifier_succes(seconde)
    assert len(environnement.quotas) == 2
    assert len(environnement.appels) == 1
    assert premiere.json() == seconde.json()


async def test_jours_differents_utilisent_des_entrees_distinctes(client, environnement):
    reponses = [await client.get(URL, params={"days": jours}) for jours in (1, 4, 7, 1, 4, 7)]
    for reponse in reponses:
        verifier_succes(reponse)
    assert len(environnement.appels) == 3
    assert len(entrees(environnement.valkey)) == 3
    assert [r.json() for r in reponses[:3]] == [r.json() for r in reponses[3:]]


async def test_le_jour_courant_fait_partie_de_la_cle(client, environnement, monkeypatch):
    class DateControlee(date):
        jour = date(2026, 10, 1)

        @classmethod
        def today(cls):
            return cls.jour

    monkeypatch.setattr(ecowatt, "date", DateControlee)
    premiere = await client.get(URL)
    DateControlee.jour += timedelta(days=1)
    environnement.valeur = 3
    seconde = await client.get(URL)
    verifier_succes(premiere)
    verifier_succes(seconde)
    assert len(environnement.appels) == 2
    assert seconde.json()["data"][0]["dvalue"] == 3
    assert len(entrees(environnement.valkey)) == 2


async def test_le_corps_json_reste_inchange(client, environnement):
    reponse = await client.get(URL)
    verifier_succes(reponse)
    corps = reponse.json()
    assert datetime.fromisoformat(corps["timestamp"])
    attendu = EcoWattResponse.from_orm(environnement.ligne(1)).model_dump(mode="json")
    assert corps == {"success": True, "data": [attendu], "error": None, "timestamp": corps["timestamp"]}


async def test_la_reponse_en_cache_a_un_ttl_court(client, environnement):
    verifier_succes(await client.get(URL))
    cles = entrees(environnement.valkey)
    assert cles, "Aucune réponse EcoWatt enregistrée dans Valkey"
    assert all([1 <= await environnement.valkey.ttl(cle) <= 600 for cle in cles])


async def test_sans_valkey_chaque_requete_calcule_sans_erreur(client, environnement, monkeypatch):
    monkeypatch.setattr(cache_service, "redis_client", None)
    for _ in range(2):
        verifier_succes(await client.get(URL))
    assert len(environnement.appels) == 2
    assert environnement.sessions == 2


async def test_valkey_en_panne_declenche_un_calcul_direct(client, environnement, monkeypatch):
    async def panne(*args, **kwargs):
        raise ConnectionError("Valkey indisponible")
    for methode in ("get", "set", "setex"):
        monkeypatch.setattr(environnement.valkey, methode, panne)
    for _ in range(2):
        verifier_succes(await client.get(URL))
    assert len(environnement.appels) == 2
    assert environnement.sessions == 2


async def test_une_erreur_de_calcul_n_est_pas_mise_en_cache(client, environnement):
    environnement.erreurs.append(RuntimeError("calcul impossible"))
    erreur = await client.get(URL)
    assert erreur.status_code >= 500 or (erreur.status_code == 200 and erreur.json()["success"] is False)
    assert not entrees(environnement.valkey)
    succes = await client.get(URL)
    verifier_succes(succes)
    encore = await client.get(URL)
    verifier_succes(encore)
    assert len(environnement.appels) == 2
    assert encore.json() == succes.json()


async def test_le_calcul_survit_a_l_annulation_de_la_premiere_requete(client, environnement):
    environnement.continuer = asyncio.Event()
    premiere = asyncio.create_task(client.get(URL))
    await asyncio.wait_for(environnement.demarre.wait(), timeout=1)
    premiere.cancel()
    with pytest.raises(asyncio.CancelledError):
        await premiere
    suivante = asyncio.create_task(client.get(URL))
    await asyncio.sleep(0.01)
    environnement.continuer.set()
    verifier_succes(await asyncio.wait_for(suivante, timeout=1))
    assert len(environnement.appels) == 1
    assert environnement.sessions == 1


@pytest.mark.parametrize("route", [ecowatt.refresh_ecowatt_cache, admin_rte.refresh_ecowatt_cache], ids=["ecowatt", "admin_rte"])
async def test_refresh_invalide_le_cache_et_recalcule(client, environnement, route):
    verifier_succes(await client.get(URL))
    assert entrees(environnement.valkey), "La première réponse doit être mise en cache"
    environnement.valeur = 3
    await rafraichir(route)
    seconde = await client.get(URL)
    verifier_succes(seconde)
    assert len(environnement.appels) == 2
    assert seconde.json()["data"][0]["dvalue"] == 3


@pytest.mark.parametrize("route", [ecowatt.refresh_ecowatt_cache, admin_rte.refresh_ecowatt_cache], ids=["ecowatt", "admin_rte"])
async def test_calcul_lent_avant_refresh_ne_reecrit_pas_le_cache(client, environnement, route):
    environnement.continuer = asyncio.Event()
    lent = asyncio.create_task(client.get(URL))
    await asyncio.wait_for(environnement.demarre.wait(), timeout=1)
    try:
        await rafraichir(route)
    finally:
        environnement.continuer.set()
    verifier_succes(await asyncio.wait_for(lent, timeout=1))
    assert not entrees(environnement.valkey), "Le calcul périmé a réécrit le cache après le refresh"
    verifier_succes(await client.get(URL))
    assert len(environnement.appels) == 2
    assert entrees(environnement.valkey), "Le nouveau calcul doit être mis en cache"
