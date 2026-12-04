"""MED-164 : cache des prévisions et calcul unique, testés sans serveur Valkey."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from src.models.database import get_db
from src.routers import generation_forecast
from src.services.cache import cache_service

URL = "/api/generation-forecast"
DATES = {"start_date": "2026-10-01", "end_date": "2026-10-04"}


class FauxValkey:
    """Client asynchrone minimal avec expiration réelle et TTL en secondes."""

    def __init__(self):
        self.valeurs = {}
        self.ttls = {}
        self.expirations = {}

    def expirer(self, cle):
        if cle in self.expirations and time.monotonic() >= self.expirations[cle]:
            self.valeurs.pop(cle, None)
            self.ttls.pop(cle, None)
            self.expirations.pop(cle, None)

    async def get(self, cle):
        self.expirer(cle)
        return self.valeurs.get(cle)

    async def set(self, cle, valeur, *, nx=False, ex=None, px=None):
        self.expirer(cle)
        if nx and cle in self.valeurs:
            return None
        self.valeurs[cle] = valeur if isinstance(valeur, bytes) else str(valeur).encode()
        duree = ex if ex is not None else (px / 1000 if px is not None else None)
        self.ttls.pop(cle, None)
        self.expirations.pop(cle, None)
        if duree is not None:
            self.ttls[cle] = duree
            self.expirations[cle] = time.monotonic() + duree
        return True

    async def setex(self, cle, seconds, valeur):
        return await self.set(cle, valeur, ex=seconds)

    async def delete(self, *cles):
        nombre = 0
        for cle in cles:
            self.expirer(cle)
            if cle in self.valeurs:
                nombre += 1
                del self.valeurs[cle]
            self.ttls.pop(cle, None)
            self.expirations.pop(cle, None)
        return nombre

    async def ttl(self, cle):
        self.expirer(cle)
        if cle not in self.valeurs:
            return -2
        if cle not in self.expirations:
            return -1
        return max(0, round(self.expirations[cle] - time.monotonic()))


@pytest.fixture
def environnement(monkeypatch):
    valkey = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    appels, erreurs = [], []

    async def calcul(db, **kwargs):
        appels.append(kwargs)
        await asyncio.sleep(0.05)
        if erreurs:
            raise erreurs.pop(0)
        debut = kwargs["start_date"]
        return [SimpleNamespace(
            production_type=kwargs.get("production_type") or "SOLAR",
            forecast_type=kwargs.get("forecast_type") or "D-1",
            start_date=debut + timedelta(hours=i),
            end_date=debut + timedelta(hours=i + 1),
            value=100 + i,
            updated_date=debut,
        ) for i in range(2)]

    monkeypatch.setattr(generation_forecast.rte_service, "get_generation_forecast", calcul)
    app = FastAPI()
    app.include_router(generation_forecast.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: object()
    return SimpleNamespace(app=app, valkey=valkey, appels=appels, erreurs=erreurs)


@pytest.fixture
async def client(environnement):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=environnement.app), base_url="http://test") as client:
        yield client


def verifier_succes(reponse):
    assert reponse.status_code == 200
    assert reponse.json()["success"] is True


async def test_vingt_requetes_concurrentes_ne_declenchent_qu_un_calcul(client, environnement):
    reponses = await asyncio.gather(*(client.get(URL, params=DATES) for _ in range(20)))
    for reponse in reponses:
        verifier_succes(reponse)
    assert len(environnement.appels) == 1
    assert all(r.json() == reponses[0].json() for r in reponses)


async def test_deux_requetes_identiques_partagent_le_cache(client, environnement):
    premiere = await client.get(URL, params=DATES)
    seconde = await client.get(URL, params=DATES)
    verifier_succes(premiere)
    verifier_succes(seconde)
    assert len(environnement.appels) == 1
    assert premiere.json() == seconde.json()


async def test_parametres_differents_utilisent_des_entrees_distinctes(client, environnement):
    solar = {**DATES, "production_type": "SOLAR"}
    wind = {**DATES, "production_type": "WIND"}
    reponses = [await client.get(URL, params=p) for p in (solar, wind, solar, wind)]
    for reponse in reponses:
        verifier_succes(reponse)
    assert len(environnement.appels) == 2
    assert reponses[0].json() == reponses[2].json()
    assert reponses[1].json() == reponses[3].json()
    assert reponses[0].json() != reponses[1].json()


async def test_dates_par_defaut_partagees_le_jour_et_renouvelees_le_lendemain(client, environnement, monkeypatch):
    class Horloge(datetime):
        instant = datetime(2026, 10, 1, 8, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)

    monkeypatch.setattr(generation_forecast, "datetime", Horloge)
    premiere = await client.get(URL)
    Horloge.instant = datetime(2026, 10, 1, 21, tzinfo=UTC)
    seconde = await client.get(URL)
    Horloge.instant = datetime(2026, 10, 2, 1, tzinfo=UTC)
    lendemain = await client.get(URL)
    for reponse in (premiere, seconde, lendemain):
        verifier_succes(reponse)
    assert len(environnement.appels) == 2
    assert premiere.json() == seconde.json()
    assert premiere.json()["data"]["period"] == {"start": "2026-10-01T00:00:00+00:00", "end": "2026-10-04T00:00:00+00:00"}
    assert lendemain.json()["data"]["period"]["start"] == "2026-10-02T00:00:00+00:00"


async def test_la_reponse_en_cache_a_un_ttl_court(client, environnement):
    verifier_succes(await client.get(URL, params=DATES))
    assert environnement.valkey.valeurs, "Aucune réponse enregistrée dans Valkey"
    assert all(0 < environnement.valkey.ttls.get(cle, 0) <= 600 for cle in environnement.valkey.valeurs)


async def test_sans_valkey_chaque_requete_calcule_sans_erreur(client, environnement, monkeypatch):
    monkeypatch.setattr(cache_service, "redis_client", None)
    for _ in range(2):
        verifier_succes(await client.get(URL, params=DATES))
    assert len(environnement.appels) == 2


async def test_une_erreur_n_est_pas_mise_en_cache(client, environnement):
    environnement.erreurs.append(RuntimeError("calcul impossible"))
    erreur = await client.get(URL, params=DATES)
    assert erreur.status_code == 200
    assert erreur.json()["success"] is False
    assert erreur.json()["error"]["code"] == "SERVER_ERROR"
    succes = await client.get(URL, params=DATES)
    verifier_succes(succes)
    assert len(environnement.appels) == 2
    encore = await client.get(URL, params=DATES)
    verifier_succes(encore)
    assert len(environnement.appels) == 2
    assert encore.json() == succes.json()


async def test_valkey_en_panne_declenche_un_calcul_direct(client, environnement, monkeypatch):
    async def panne(*args, **kwargs):
        raise ConnectionError("Valkey indisponible")

    monkeypatch.setattr(environnement.valkey, "get", panne)
    monkeypatch.setattr(environnement.valkey, "set", panne)
    monkeypatch.setattr(environnement.valkey, "setex", panne)
    for _ in range(2):
        verifier_succes(await client.get(URL, params=DATES))
    assert len(environnement.appels) == 2


async def test_verrou_libere_apres_succes_et_apres_echec(client, environnement):
    verifier_succes(await client.get(URL, params=DATES))
    assert environnement.valkey.valeurs, "Aucune réponse enregistrée dans Valkey"
    assert all([await environnement.valkey.ttl(cle) >= 0 for cle in environnement.valkey.valeurs])
    environnement.erreurs.append(RuntimeError("calcul impossible"))
    autres = {**DATES, "production_type": "WIND"}
    erreur = await client.get(URL, params=autres)
    assert erreur.json()["success"] is False
    reprise = await asyncio.wait_for(client.get(URL, params=autres), timeout=1)
    verifier_succes(reprise)
    assert len(environnement.appels) == 3
    assert all([await environnement.valkey.ttl(cle) >= 0 for cle in environnement.valkey.valeurs])


async def test_all_litteral_et_filtre_absent_ont_des_entrees_distinctes(client, environnement):
    sans_filtre = await client.get(URL, params=DATES)
    filtre_all = await client.get(URL, params={**DATES, "production_type": "ALL"})
    verifier_succes(sans_filtre)
    verifier_succes(filtre_all)
    assert len(environnement.appels) == 2


async def test_calcul_partage_survit_a_l_annulation_de_la_premiere_requete(environnement):
    """Le calcul ouvre sa propre session : l'annulation de la requête qui l'a lancé ne le casse pas."""
    transport = httpx.ASGITransport(app=environnement.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        premiere = asyncio.create_task(client.get(URL, params=DATES))
        await asyncio.sleep(0.01)
        premiere.cancel()
        with pytest.raises(asyncio.CancelledError):
            await premiere
        suivante = await client.get(URL, params=DATES)
    verifier_succes(suivante)
    assert len(environnement.appels) == 1


async def test_un_calcul_demarre_avant_un_refresh_ne_remet_pas_ses_donnees_en_cache(client, environnement):
    lent = asyncio.create_task(client.get(URL, params=DATES))
    await asyncio.sleep(0.01)
    # simule l'effet de POST /refresh : époque incrémentée puis cache vidé
    generation_forecast._cache_epoch += 1
    generation_forecast._inflight.clear()
    await cache_service.delete_pattern(f"{generation_forecast.CACHE_PREFIX}:*")
    verifier_succes(await lent)
    assert not environnement.valkey.valeurs, "Le calcul périmé a réécrit le cache après le refresh"
