"""MED-240 (retrait de C2) : GET /api/pdl redevient une lecture simple.

Le micro-cache de liste de /api/pdl (C2, services/pdl_list_cache.py) est remplacé par le cache d'authentification
partagé (C3) : un client_secret authentifié sans connexion PG lit la liste directement. Ces tests décrivent l'état
cible : plus de module, plus de clé `pdl:list:` dans Valkey, une lecture SQL par appel quel que soit le mode
d'authentification, JSON inchangé. RED tant que C2 est en place, ils tombent seuls au retrait.
"""

import importlib.util
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request

from src.config import settings
from src.middleware import get_current_user, require_not_demo
from src.models.database import get_db
from src.routers import pdl as pdl_router
from src.services.cache import cache_service
from tests.unit.med164_support import FauxValkey

URL = "/api/pdl"
INSTANT = datetime(2026, 12, 18, 7, 0, 0, tzinfo=UTC)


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
        lignes = list(self.etat.lignes)
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: lignes))

    async def commit(self):
        pass

    def in_transaction(self):
        return False


@pytest.fixture
def environnement(monkeypatch):
    valkey = Valkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    # Route de la passerelle : le client, lui, lit aussi le contrat Enedis gardé en local (MED-295)
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    etat = SimpleNamespace(selects=0, lignes=[un_pdl("12345678901234", "Maison")], methode="client_secret")
    db = FauxDb(etat)

    def utilisateur(request: Request):
        if etat.methode:  # l'ancien marquage de C2 ne doit plus rien changer
            request.state.auth_method = etat.methode
        return SimpleNamespace(id="u1", email="client@test", is_admin=False)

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


def test_le_module_du_micro_cache_est_retire():
    """RED : services/pdl_list_cache.py n'existe plus (le cache d'auth C3 le remplace)."""
    assert importlib.util.find_spec("src.services.pdl_list_cache") is None


def test_pdl_router_ne_reference_plus_le_micro_cache():
    """RED : routers/pdl.py n'importe ni n'invalide plus le micro-cache."""
    import inspect

    source = inspect.getsource(pdl_router)
    assert "pdl_list_cache" not in source


@pytest.mark.parametrize("methode", ["client_secret", None])
async def test_chaque_appel_lit_la_base_et_n_ecrit_rien_dans_valkey(client, environnement, methode):
    """RED : une lecture SQL par appel, y compris pour un client_secret, et aucune clé `pdl:list:`."""
    environnement.methode = methode
    reponses = [await client.get(URL) for _ in range(3)]
    assert all(r.status_code == 200 for r in reponses)
    assert environnement.selects == 3
    assert not [cle for cle in environnement.valkey.valeurs if cle.startswith("pdl:list:")]


async def test_json_de_la_liste_inchange(client, environnement):
    """GARDE : le corps de la liste (champs, created_at) reste celui du response_model."""
    corps = (await client.get(URL)).json()
    assert corps["success"] is True
    pdl = corps["data"][0]
    assert pdl["usage_point_id"] == "12345678901234" and pdl["name"] == "Maison"
    assert pdl["created_at"].startswith("2026-12-18T07:00:00")
    assert pdl["subscribed_power"] == 6 and pdl["pricing_option"] == "HC_HP"


async def test_valkey_absent_ne_change_rien_a_la_lecture(client, environnement, monkeypatch):
    """GARDE : sans Valkey la liste se lit comme avec."""
    monkeypatch.setattr(cache_service, "redis_client", None)
    assert (await client.get(URL)).json()["success"] is True
    assert environnement.selects == 1
