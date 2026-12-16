"""MED-240 (rafale de 07:00Z) : micro-cache de GET /api/pdl pour les appelants client_secret.

Rafale du 16/12 à 07:00Z : /api/pdl 385 requêtes lentes sur 486, 34 x 500 (pools pleins). Les clients < 2.30
listent leurs PDL à chaque synchro ; servie par le cache, la liste ne prend plus de connexion PG. Le front web
(JWT) lit toujours la base : une invalidation oubliée ne peut pas lui montrer une liste périmée.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.security import HTTPAuthorizationCredentials

from src.middleware import auth as auth_module
from src.middleware import get_current_user, require_not_demo
from src.models.database import get_db
from src.routers import pdl as pdl_router
from src.services.cache import cache_service
from tests.unit.med164_support import FauxValkey

URL = "/api/pdl"
INSTANT = datetime(2026, 12, 16, 7, 0, 0, tzinfo=UTC)


class Valkey(FauxValkey):
    async def incr(self, cle):
        valeur = int((await self.get(cle)) or 0) + 1
        self.valeurs[cle] = str(valeur).encode()
        return valeur

    async def expire(self, cle, secondes):
        return cle in self.valeurs


def un_pdl(usage_point_id: str, nom: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=f"id-{usage_point_id}", usage_point_id=usage_point_id, name=nom, created_at=INSTANT, display_order=None,
        subscribed_power=6, offpeak_hours=["22:00-06:00"], pricing_option="HC_HP", has_consumption=True,
        has_production=False, is_active=True, oldest_available_data_date=None, activation_date=INSTANT.date(),
        linked_production_pdl_id=None, shared_owner_email=None, selected_offer_id=None, user_id="u1",
    )


class FauxDb:
    def __init__(self, etat):
        self.etat = etat

    async def execute(self, requete):
        self.etat.selects += 1
        self.etat.transaction = True
        lignes = list(self.etat.lignes)
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: lignes),
            scalar_one_or_none=lambda: lignes[0] if lignes else None,
        )

    async def commit(self):
        self.etat.commits += 1
        self.etat.transaction = False

    async def refresh(self, objet):
        pass

    def in_transaction(self):
        return self.etat.transaction


@pytest.fixture
def environnement(monkeypatch):
    valkey = Valkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    etat = SimpleNamespace(selects=0, commits=0, transaction=False, lignes=[un_pdl("12345678901234", "Maison")],
                           methode="client_secret", utilisateur="u1")
    db = FauxDb(etat)

    def utilisateur(request: Request):
        if etat.methode:
            request.state.auth_method = etat.methode
        return SimpleNamespace(id=etat.utilisateur, email="client@test", is_admin=False)

    app = FastAPI()
    app.include_router(pdl_router.router, prefix="/api")
    app.dependency_overrides[get_current_user] = utilisateur
    app.dependency_overrides[require_not_demo] = utilisateur
    app.dependency_overrides[get_db] = lambda: db
    etat.app = app
    etat.valkey = valkey
    return etat


@pytest.fixture
async def client(environnement):
    transport = httpx.ASGITransport(app=environnement.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def sans_horodatage(corps: dict) -> dict:
    return {cle: valeur for cle, valeur in corps.items() if cle != "timestamp"}


def test_le_module_de_cache_est_expose():
    from src.services import pdl_list_cache

    assert 5 <= pdl_list_cache.TTL_SECONDS <= 60
    for nom in ("read", "store", "invalidate"):
        assert callable(getattr(pdl_list_cache, nom, None)), f"{nom} absent"


async def test_client_secret_une_seule_lecture_puis_cache(client, environnement):
    reponses = [await client.get(URL) for _ in range(5)]
    assert all(r.status_code == 200 for r in reponses)
    assert environnement.selects == 1
    assert all(r.json() == reponses[0].json() for r in reponses)


async def test_jwt_lit_toujours_la_base(client, environnement):
    environnement.methode = None
    for _ in range(3):
        assert (await client.get(URL)).status_code == 200
    assert environnement.selects == 3
    assert not [cle for cle in environnement.valkey.valeurs if cle.startswith("pdl:list:")]


async def test_json_identique_entre_cache_et_base(client, environnement):
    environnement.methode = None
    base = (await client.get(URL)).json()
    environnement.methode = "client_secret"
    manque = (await client.get(URL)).json()
    servi = (await client.get(URL)).json()
    assert environnement.selects == 2
    assert sans_horodatage(manque) == sans_horodatage(base)
    assert sans_horodatage(servi) == sans_horodatage(base)
    assert base["data"][0]["created_at"] == servi["data"][0]["created_at"]


async def test_entrees_distinctes_par_compte(client, environnement):
    await client.get(URL)
    environnement.utilisateur = "u2"
    environnement.lignes = [un_pdl("99999999999999", "Autre")]
    reponse = await client.get(URL)
    assert reponse.json()["data"][0]["usage_point_id"] == "99999999999999"
    assert environnement.selects == 2


async def test_ecriture_de_pdl_invalide_la_liste_du_compte(client, environnement):
    premiere = await client.get(URL)
    environnement.lignes[0].name = "Renommé"
    reponse = await client.patch(f"{URL}/id-12345678901234/name", json={"name": "Renommé"})
    assert reponse.json()["success"] is True
    seconde = await client.get(URL)
    assert premiere.json()["data"][0]["name"] == "Maison"
    assert seconde.json()["data"][0]["name"] == "Renommé"


async def test_valkey_absent_lecture_directe(client, environnement, monkeypatch):
    monkeypatch.setattr(cache_service, "redis_client", None)
    for _ in range(2):
        assert (await client.get(URL)).json()["success"] is True
    assert environnement.selects == 2


async def test_calcul_concurrent_d_une_invalidation_jamais_servi(monkeypatch):
    from src.services import pdl_list_cache

    monkeypatch.setattr(cache_service, "redis_client", Valkey())
    version, corps = await pdl_list_cache.read("u1")
    assert corps is None
    await pdl_list_cache.invalidate("u1")
    await pdl_list_cache.store("u1", version, b'{"perime": true}')
    assert (await pdl_list_cache.read("u1"))[1] is None


async def test_get_current_user_marque_l_authentification_par_client_secret(monkeypatch):
    utilisateur = SimpleNamespace(id="u1", is_active=True, email_verified=True)

    async def par_secret(db, token, use_cache=True):
        return utilisateur

    monkeypatch.setattr(auth_module, "decode_access_token", lambda token: None)
    monkeypatch.setattr(auth_module, "_active_user_by_client_secret", par_secret)
    monkeypatch.setattr(auth_module.settings, "SERVER_MODE", True)
    request = Request({"type": "http", "method": "GET", "headers": [], "path": URL, "query_string": b""})
    trouve = await auth_module.get_current_user(
        request, oauth_token=None, bearer_token=HTTPAuthorizationCredentials(scheme="Bearer", credentials="secret"),
        db=object(),
    )
    assert trouve is utilisateur
    assert getattr(request.state, "auth_method", None) == "client_secret"


async def test_miss_rend_la_connexion_avant_l_ecriture_valkey(client, environnement):
    """Revue : sur un miss, la transaction de lecture est close AVANT d'attendre Valkey (sinon la connexion PG
    reste idle in transaction pendant l'écriture du cache, en pleine rafale)."""
    transactions_a_l_ecriture = []
    setex = environnement.valkey.setex

    async def setex_observe(cle, secondes, valeur):
        transactions_a_l_ecriture.append(environnement.transaction)
        return await setex(cle, secondes, valeur)

    environnement.valkey.setex = setex_observe
    assert (await client.get(URL)).status_code == 200
    assert transactions_a_l_ecriture == [False]
