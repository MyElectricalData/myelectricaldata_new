"""MED-317, lecture anonyme à la demande depuis le client installé."""

import time
from importlib import import_module

import httpx
import pytest
from fastapi import FastAPI

from src.config import APP_VERSION, settings

URL = "https://passerelle.example.test/api"
MESSAGE = {"id": 17, "title": "Maintenance", "body": "Demain", "severity": "info", "link": None, "revision": 1}


def reponse(*messages):
    return httpx.Response(200, json={"success": True, "data": {"announcements": messages}})


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    monkeypatch.setattr(settings, "MED_API_URL", URL)
    monkeypatch.setattr(settings, "MED_CLIENT_SECRET", "secret-a-ne-pas-envoyer")
    module = import_module("src.services.announcements_client")
    module.reset_cache()
    try:
        yield module
    finally:
        module.reset_cache()


@pytest.fixture
def passerelle(service, monkeypatch):
    """Réponses successives sans réseau, horloge indépendante du temps de la boucle asyncio."""
    appels = []
    file = []
    instant = [100_000]

    def traiter(requete):
        appels.append(requete)
        resultat = file.pop(0)
        if isinstance(resultat, Exception):
            raise resultat
        return resultat

    def avancer(secondes):
        instant[0] += secondes

    monkeypatch.setattr(service, "_clock", lambda: instant[0])
    monkeypatch.setattr(service, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(traiter)))
    return appels, file, avancer


async def test_requete_anonyme_et_delai_reel(service, monkeypatch):
    """Conserve le délai de la vraie fabrique, seul le transport HTTP est intercepté."""
    assert service._clock is time.monotonic
    appels = []

    async def traiter(self, requete):
        appels.append(requete)
        return reponse(MESSAGE)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", traiter)
    assert await service.fetch_announcements() == [MESSAGE]
    requete, = appels
    assert requete.method == "GET" and str(requete.url) == f"{URL}/announcements/client"
    assert requete.headers["User-Agent"] == f"MyElectricalData-Client/{APP_VERSION}"
    assert "Authorization" not in requete.headers
    delais = requete.extensions["timeout"]
    for phase in ("connect", "read", "write", "pool"):
        assert 0 < delais[phase] <= 5


async def test_cache_expiration_et_remise_a_zero(service, passerelle):
    appels, file, avancer = passerelle
    ttl = service.CACHE_TTL_SECONDS
    assert 3600 <= ttl <= 12 * 3600
    suite = dict(MESSAGE, revision=2, title="Report")
    file.extend([reponse(MESSAGE), reponse(suite), reponse(MESSAGE)])
    assert await service.fetch_announcements() == [MESSAGE]
    avancer(ttl - 1)
    assert await service.fetch_announcements() == [MESSAGE]
    assert len(appels) == 1
    avancer(2)
    assert await service.fetch_announcements() == [suite]
    assert len(appels) == 2
    service.reset_cache()
    assert await service.fetch_announcements() == [MESSAGE]
    assert len(appels) == 3


@pytest.mark.parametrize("panne", [
    httpx.Response(404, json={"success": True, "data": {"announcements": [MESSAGE]}}),
    httpx.Response(500, json={"success": True, "data": {"announcements": [MESSAGE]}}),
    httpx.ConnectError("hors ligne"),
    httpx.ReadTimeout("trop lent"),
    httpx.Response(200, content=b"{"),
    httpx.Response(200, json={"success": False, "data": {"announcements": [MESSAGE]}}),
    httpx.Response(200, json=[MESSAGE]),
    httpx.Response(200, json={"success": True, "data": None}),
    httpx.Response(200, json={"success": True, "data": {"announcements": MESSAGE}}),
    reponse(),
], ids=["404", "500", "reseau", "delai", "json", "echec", "racine", "data", "liste", "vide"])
async def test_panne_silencieuse_et_reprise(service, passerelle, panne):
    appels, file, avancer = passerelle
    file.extend([panne, reponse(MESSAGE)])
    assert await service.fetch_announcements() == []
    assert len(appels) == 1
    # Pas de nouvel appel immédiat ; la durée de mise en cache d'une panne reste libre jusqu'au TTL
    avancer(30)
    assert await service.fetch_announcements() == []
    assert len(appels) == 1
    avancer(service.CACHE_TTL_SECONDS)
    assert await service.fetch_announcements() == [MESSAGE]
    assert len(appels) == 2


async def test_panne_apres_expiration_ne_ressort_pas_un_ancien_message(service, passerelle):
    appels, file, avancer = passerelle
    file.extend([reponse(MESSAGE), httpx.ConnectError("hors ligne"), reponse(dict(MESSAGE, revision=2))])
    assert await service.fetch_announcements() == [MESSAGE]
    avancer(service.CACHE_TTL_SECONDS + 1)
    assert await service.fetch_announcements() == []
    avancer(service.CACHE_TTL_SECONDS + 1)
    assert await service.fetch_announcements() == [dict(MESSAGE, revision=2)]
    assert len(appels) == 3


async def test_compatibilite_et_filtrage_par_element(service, passerelle):
    _, file, _ = passerelle
    futur = dict(MESSAGE, id=28, severity="nouvelle_gravite")
    sans_id = {k: v for k, v in MESSAGE.items() if k != "id"}
    sans_titre = {k: v for k, v in MESSAGE.items() if k != "title"}
    file.append(reponse(sans_id, dict(futur, champ_futur=42), sans_titre, MESSAGE))
    lus = await service.fetch_announcements()
    assert len(lus) == 2
    assert {a["id"]: {k: a[k] for k in MESSAGE} for a in lus} == {17: MESSAGE, 28: futur}


async def test_route_locale_sans_jeton(passerelle):
    appels, file, _ = passerelle
    file.append(reponse(MESSAGE))
    app = FastAPI()
    app.include_router(import_module("src.routers.announcements_client").router)
    assert not appels
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resultat = await client.get("/announcements")
    assert resultat.status_code == 200, resultat.text
    assert resultat.json()["success"] is True
    assert resultat.json()["data"] == {"announcements": [MESSAGE]}
    assert len(appels) == 1
