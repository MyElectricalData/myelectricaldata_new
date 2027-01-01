"""MED-164 : cache des jours zen_flex, sans serveur Valkey."""

import asyncio
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from src.models.database import get_db
from src.routers import zen_flex
from src.services.cache import cache_service
from tests.unit.med164_support import FauxValkey

URL = "/api/zen-flex/days"
PARAMETRES = {"start": "2026-12-01"}


@pytest.fixture
def environnement(monkeypatch):
    valkey = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    monkeypatch.setattr(zen_flex.settings, "SERVER_MODE", True)  # CLIENT_MODE = not SERVER_MODE
    etat = SimpleNamespace(appels=[], erreurs=[], valeur="ECO", nombre=1,
                           demarre=asyncio.Event(), continuer=None)
    instant = datetime(2026, 10, 1, 12, tzinfo=UTC)

    async def calcul(db, debut, fin):
        etat.appels.append((debut, fin))
        valeur = etat.valeur
        etat.demarre.set()
        if etat.continuer is not None:
            await etat.continuer.wait()
        else:
            await asyncio.sleep(0.05)
        if etat.erreurs:
            raise etat.erreurs.pop(0)
        return [SimpleNamespace(
            id=(date.fromisoformat("2026-12-01") + timedelta(days=i)).isoformat(),
            day_type=SimpleNamespace(value=valeur), updated_at=instant,
        ) for i in range(etat.nombre)]

    async def actualiser(db):
        return {"updated": 1, "backfilled": 0, "errors": []}

    monkeypatch.setattr(zen_flex.edf_zen_flex_service, "get_days", calcul)
    monkeypatch.setattr(zen_flex.edf_zen_flex_service, "update_zen_flex_cache", actualiser)
    app = FastAPI()
    app.include_router(zen_flex.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: object()
    etat.app = app
    etat.valkey = valkey
    return etat


@pytest.fixture
async def client(environnement):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=environnement.app), base_url="http://test") as client:
        yield client


def verifier_succes(reponse):
    assert reponse.status_code == 200
    assert reponse.json()["success"] is True


async def rafraichir():
    resultat = await zen_flex.refresh_zen_flex(current_user=SimpleNamespace(id="admin", email="admin@test"), db=object())
    assert resultat.success is True


async def test_vingt_requetes_concurrentes_ne_declenchent_qu_un_calcul(client, environnement):
    reponses = await asyncio.gather(*(client.get(URL, params=PARAMETRES) for _ in range(20)))
    for reponse in reponses:
        verifier_succes(reponse)
    assert len(environnement.appels) == 1
    assert all(r.json() == reponses[0].json() for r in reponses)


async def test_deux_requetes_identiques_partagent_le_cache(client, environnement):
    premiere = await client.get(URL, params=PARAMETRES)
    seconde = await client.get(URL, params=PARAMETRES)
    verifier_succes(premiere)
    verifier_succes(seconde)
    assert len(environnement.appels) == 1
    assert premiere.json() == seconde.json()


async def test_parametres_differents_utilisent_des_entrees_distinctes(client, environnement):
    parametres = [{"start": "2026-12-01"}, {"start": "2026-12-02"}, {"start": "2026-12-01", "end": "2026-12-05"}]
    reponses = [await client.get(URL, params=p) for p in parametres + parametres]
    for reponse in reponses:
        verifier_succes(reponse)
    assert len(environnement.appels) == 3
    assert [r.json() for r in reponses[:3]] == [r.json() for r in reponses[3:]]


async def test_le_corps_json_reste_inchange(client):
    reponse = await client.get(URL, params=PARAMETRES)
    verifier_succes(reponse)
    corps = reponse.json()
    assert datetime.fromisoformat(corps["timestamp"])
    assert corps == {"success": True, "data": [{"date": "2026-12-01", "day_type": "ECO",
        "updated_at": "2026-10-01T12:00:00+00:00"}],
        "error": None, "timestamp": corps["timestamp"]}


async def test_la_reponse_en_cache_a_un_ttl_court(client, environnement):
    verifier_succes(await client.get(URL, params=PARAMETRES))
    assert environnement.valkey.valeurs, "Aucune réponse enregistrée dans Valkey"
    assert all([1 <= await environnement.valkey.ttl(cle) <= 600 for cle in environnement.valkey.valeurs])


async def test_sans_valkey_chaque_requete_calcule_sans_erreur(client, environnement, monkeypatch):
    monkeypatch.setattr(cache_service, "redis_client", None)
    for _ in range(2):
        verifier_succes(await client.get(URL, params=PARAMETRES))
    assert len(environnement.appels) == 2


async def test_valkey_en_panne_declenche_un_calcul_direct(client, environnement, monkeypatch):
    async def panne(*args, **kwargs):
        raise ConnectionError("Valkey indisponible")
    for methode in ("get", "set", "setex"):
        monkeypatch.setattr(environnement.valkey, methode, panne)
    for _ in range(2):
        verifier_succes(await client.get(URL, params=PARAMETRES))
    assert len(environnement.appels) == 2


async def test_une_erreur_n_est_pas_mise_en_cache(client, environnement):
    environnement.erreurs.append(RuntimeError("calcul impossible"))
    try:
        erreur = await client.get(URL, params=PARAMETRES)
    except RuntimeError as exc:
        assert str(exc) == "calcul impossible"
    else:
        assert erreur.status_code >= 500 or erreur.json()["success"] is False
    assert not environnement.valkey.valeurs
    succes = await client.get(URL, params=PARAMETRES)
    verifier_succes(succes)
    assert len(environnement.appels) == 2
    encore = await client.get(URL, params=PARAMETRES)
    verifier_succes(encore)
    assert len(environnement.appels) == 2
    assert encore.json() == succes.json()


async def test_date_invalide_sans_calcul_ni_ecriture(client, environnement):
    reponse = await client.get(URL, params={"start": "pas-une-date"})
    assert reponse.status_code == 200
    assert reponse.json()["success"] is False
    assert reponse.json()["error"]["code"] == "INVALID_DATE"
    assert not environnement.appels
    assert not environnement.valkey.valeurs


async def test_calcul_partage_survit_a_l_annulation_de_la_premiere_requete(client, environnement):
    environnement.continuer = asyncio.Event()
    premiere = asyncio.create_task(client.get(URL, params=PARAMETRES))
    await asyncio.wait_for(environnement.demarre.wait(), timeout=1)
    premiere.cancel()
    with pytest.raises(asyncio.CancelledError):
        await premiere
    suivante = asyncio.create_task(client.get(URL, params=PARAMETRES))
    await asyncio.sleep(0.01)
    environnement.continuer.set()
    verifier_succes(await asyncio.wait_for(suivante, timeout=1))
    assert len(environnement.appels) == 1


async def test_refresh_vide_le_cache_et_recalcule(client, environnement):
    premiere = await client.get(URL, params=PARAMETRES)
    verifier_succes(premiere)
    assert environnement.valkey.valeurs, "La première réponse doit être mise en cache"
    environnement.valeur = "SOBRIETY"
    await rafraichir()
    seconde = await client.get(URL, params=PARAMETRES)
    verifier_succes(seconde)
    assert len(environnement.appels) == 2
    assert seconde.json()["data"][0]["day_type"] == "SOBRIETY"


async def test_calcul_lent_avant_refresh_ne_reecrit_pas_le_cache(client, environnement):
    environnement.continuer = asyncio.Event()
    lent = asyncio.create_task(client.get(URL, params=PARAMETRES))
    await asyncio.wait_for(environnement.demarre.wait(), timeout=1)
    try:
        await rafraichir()
    finally:
        environnement.continuer.set()
    verifier_succes(await asyncio.wait_for(lent, timeout=1))
    assert not environnement.valkey.valeurs, "Le calcul périmé a réécrit le cache après le refresh"
    verifier_succes(await client.get(URL, params=PARAMETRES))
    assert environnement.valkey.valeurs, "Le nouveau calcul doit être mis en cache"


async def test_compression_gzip_de_la_reponse_volumineuse(client, environnement):
    environnement.nombre = 3000
    brute = await client.get(URL, params=PARAMETRES, headers={"Accept-Encoding": "identity"})
    compressee = await client.get(URL, params=PARAMETRES, headers={"Accept-Encoding": "gzip"})
    verifier_succes(brute)
    verifier_succes(compressee)
    assert len(brute.content) > 30000
    assert "content-encoding" not in brute.headers
    assert compressee.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in compressee.headers["vary"].lower()
    assert compressee.num_bytes_downloaded < len(compressee.content)
    assert compressee.json() == brute.json()


async def test_dates_par_defaut_partagees_le_jour_et_renouvelees_le_lendemain(client, environnement, monkeypatch):
    horloge = SimpleNamespace(jour=date(2026, 12, 1))
    monkeypatch.setattr(zen_flex, "paris_today", lambda: horloge.jour)
    premiere = await client.get(URL)
    seconde = await client.get(URL)
    horloge.jour = date(2026, 12, 2)
    lendemain = await client.get(URL)
    for reponse in (premiere, seconde, lendemain):
        verifier_succes(reponse)
    assert len(environnement.appels) == 2
    assert environnement.appels == [(zen_flex.OFFER_START, date(2026, 12, 2)),
                                    (zen_flex.OFFER_START, date(2026, 12, 3))]
    assert premiere.json() == seconde.json()
