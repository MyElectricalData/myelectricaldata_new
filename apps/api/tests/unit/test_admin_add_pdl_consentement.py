"""Consentement Enedis lors de l'ajout administratif d'un PDL."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.adapters import enedis_adapter
from src.models import Base, PDL
from src.models.database import get_db
from src.models.token import Token
from src.routers.pdl import admin_add_pdl
from src.routers.pdl import router as pdl_router
from src.schemas.requests import AdminPDLCreate
from src.services.enedis_quota import EnedisRateLimited

PRM = "12345678901234"
EMAIL = "cible@example.org"
ADMIN = SimpleNamespace(id="admin-1", email="admin@example.org")


@pytest.fixture
async def db(tmp_path) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text(
            "INSERT INTO users (id, email, hashed_password, client_id, client_secret, is_active, is_admin, "
            "email_verified, debug_mode, admin_data_sharing) VALUES "
            "('cible', 'cible@example.org', 'x', 'cid-1', 'x', true, false, true, false, false), "
            "('autre', 'autre@example.org', 'x', 'cid-2', 'x', true, false, true, false, false)"
        ))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(Token(user_id=None, usage_point_id="__global__", access_token="tok", token_type="Bearer",
                          expires_at=datetime.now(UTC) + timedelta(hours=1)))
        await session.commit()
        yield session
    await engine.dispose()


@pytest.fixture
def contrat(enedis_fixture):
    situation = enedis_fixture("situation_contrat_consommateur")
    situation[0]["customer"] = {"name": "SENTINELLE-IDENTITE"}
    return {"situation_contrat": situation, "synthese_contrat": enedis_fixture("synth_contrat_consommateur"),
            "comptage": None}


@pytest.fixture
def appels_enedis(monkeypatch, contrat):
    get_contract = AsyncMock(return_value=contrat)
    monkeypatch.setattr(enedis_adapter, "get_contract", get_contract)
    monkeypatch.setattr(enedis_adapter, "get_client_credentials_token", AsyncMock(
        return_value={"access_token": "tok", "expires_in": 3600}))
    return get_contract


def erreur_http(code):
    request = httpx.Request("GET", "https://enedis.test")
    return httpx.HTTPStatusError("x", request=request, response=httpx.Response(code, request=request))


def erreur_enveloppee():
    erreur = ValueError("Erreur Enedis")
    erreur.__cause__ = erreur_http(403)
    return erreur


def demande(**kwargs):
    return AdminPDLCreate(user_email=kwargs.pop("user_email", EMAIL), usage_point_id=PRM, **kwargs)


async def pdl_en_base(db):
    return (await db.execute(select(PDL).where(PDL.usage_point_id == PRM))).scalar_one_or_none()


def test_schema_controle_du_consentement_desactive_par_defaut():
    assert demande().skip_consent_check is False


def test_schema_accepte_la_desactivation_du_controle():
    assert demande(skip_consent_check=True).skip_consent_check is True


async def test_consentement_present_applique_le_contrat_sans_exposer_identite(db, appels_enedis):
    response = await admin_add_pdl(demande(), current_user=ADMIN, db=db)
    assert response.success is True
    pdl = await pdl_en_base(db)
    assert pdl is not None and pdl.user_id == "cible"
    assert pdl.subscribed_power == 12
    assert pdl.activation_date == date(2018, 8, 31)
    appels_enedis.assert_awaited_once()
    assert appels_enedis.await_args.args[0] == PRM
    assert "SENTINELLE-IDENTITE" not in response.model_dump_json()
    assert not {"customer", "contact_data", "person"} & response.data.keys()


@pytest.mark.parametrize("erreur", [
    pytest.param(lambda: erreur_http(403), id="http-403"),
    pytest.param(lambda: erreur_http(404), id="http-404"),
    pytest.param(erreur_enveloppee, id="value-error-cause-403"),
])
async def test_consentement_absent_refuse_la_creation(db, appels_enedis, erreur):
    appels_enedis.side_effect = erreur()
    response = await admin_add_pdl(demande(), current_user=ADMIN, db=db)
    assert response.success is False
    assert response.error.code == "CONSENT_NOT_FOUND"
    assert await pdl_en_base(db) is None


@pytest.mark.parametrize("erreur", [
    pytest.param(lambda: erreur_http(500), id="http-500"),
    pytest.param(lambda: httpx.ConnectTimeout("delai depasse"), id="delai-connexion"),
    pytest.param(lambda: erreur_http(429), id="http-429"),
    pytest.param(lambda: EnedisRateLimited(datetime.now(UTC) + timedelta(minutes=1)), id="quota-local"),
])
async def test_enedis_indisponible_refuse_la_creation(db, appels_enedis, erreur):
    appels_enedis.side_effect = erreur()
    response = await admin_add_pdl(demande(), current_user=ADMIN, db=db)
    assert response.success is False
    assert response.error.code == "ENEDIS_UNAVAILABLE"
    assert await pdl_en_base(db) is None


async def test_pdl_deja_lie_a_un_autre_compte_sans_appel_enedis(db, appels_enedis):
    db.add(PDL(id="pdl-autre", user_id="autre", usage_point_id=PRM))
    await db.commit()
    response = await admin_add_pdl(demande(), current_user=ADMIN, db=db)
    assert response.success is False
    assert response.error.code == "PDL_LINKED_ELSEWHERE"
    pdl = await pdl_en_base(db)
    assert pdl is not None and pdl.user_id == "autre"
    appels_enedis.assert_not_awaited()


async def test_pdl_deja_lie_au_meme_compte_sans_appel_enedis(db, appels_enedis):
    db.add(PDL(id="pdl-cible", user_id="cible", usage_point_id=PRM))
    await db.commit()
    response = await admin_add_pdl(demande(), current_user=ADMIN, db=db)
    assert response.success is False
    assert response.error.code == "PDL_EXISTS"
    appels_enedis.assert_not_awaited()


async def test_utilisateur_inconnu_sans_appel_enedis(db, appels_enedis):
    response = await admin_add_pdl(demande(user_email="inconnu@example.org"), current_user=ADMIN, db=db)
    assert response.success is False
    assert response.error.code == "USER_NOT_FOUND"
    appels_enedis.assert_not_awaited()


async def test_controle_ignore_autorise_la_creation_si_enedis_indisponible(db, appels_enedis):
    appels_enedis.side_effect = erreur_http(500)
    requete = demande(skip_consent_check=True)
    assert requete.skip_consent_check is True
    response = await admin_add_pdl(requete, current_user=ADMIN, db=db)
    assert response.success is True
    pdl = await pdl_en_base(db)
    assert pdl is not None and pdl.user_id == "cible"


def erreur_souscription_api():
    """403 de la passerelle d'Enedis quand l'application n'est pas souscrite à l'API (docs data-connect-2026)."""
    request = httpx.Request("GET", "https://enedis.test")
    corps = {"fault": {"code": 900908, "message": "Resource forbidden",
                       "description": "User is NOT authorized to access the Resource. API Subscription validation failed."}}
    return httpx.HTTPStatusError("x", request=request, response=httpx.Response(403, request=request, json=corps))


async def test_api_non_souscrite_ne_vaut_pas_consentement_absent(db, appels_enedis):
    appels_enedis.side_effect = erreur_souscription_api()
    response = await admin_add_pdl(demande(), current_user=ADMIN, db=db)
    assert response.success is False
    assert response.error.code == "ENEDIS_API_NOT_SUBSCRIBED"
    assert await pdl_en_base(db) is None


async def test_contrat_avec_injection_marque_le_pdl_en_production(db, appels_enedis, enedis_fixture):
    appels_enedis.return_value = {
        "situation_contrat": enedis_fixture("situation_contrat_autoconsommation"),
        "synthese_contrat": enedis_fixture("synth_contrat_autoconsommation"),
        "comptage": None,
    }
    response = await admin_add_pdl(demande(), current_user=ADMIN, db=db)
    assert response.success is True
    pdl = await pdl_en_base(db)
    assert pdl.has_production is True
    assert pdl.has_consumption is True
    assert response.data["has_production"] is True


async def test_contrat_sans_injection_garde_le_pdl_en_consommation(db, appels_enedis):
    response = await admin_add_pdl(demande(), current_user=ADMIN, db=db)
    assert response.success is True
    pdl = await pdl_en_base(db)
    assert pdl.has_production is False
    assert pdl.has_consumption is True


# --- Passage HTTP : corps JSON, dépendances de la route, sérialisation de la réponse ---


@pytest.fixture
async def client_http(db):
    """App minimale avec le routeur PDL : la dépendance de permission 'users' et la base sont remplacées."""
    app = FastAPI()
    app.include_router(pdl_router)
    # Dans pdl_router, pas dans app.routes : FastAPI récent n'y met qu'un _IncludedRouter sans chemin (3 erreurs
    # StopIteration en py3.12 sans verrou, MED-215) ; le chemin du routeur porte déjà son préfixe
    route = next(r for r in pdl_router.routes if getattr(r, "path", "").endswith("/admin/add"))
    for dep in route.dependant.dependencies:
        if dep.name == "current_user":
            app.dependency_overrides[dep.call] = lambda: ADMIN
    app.dependency_overrides[get_db] = lambda: db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        client.url_admin_add = route.path
        yield client


async def test_http_refus_serialise_sans_donnee_d_identite(client_http, db, appels_enedis):
    db.add(PDL(id="pdl-autre", user_id="autre", usage_point_id=PRM))
    await db.commit()
    reponse = await client_http.post(client_http.url_admin_add, json={"user_email": EMAIL, "usage_point_id": PRM})
    corps = reponse.json()
    assert reponse.status_code < 300  # un refus métier reste un 2xx : le front le lit sur success
    assert corps["success"] is False
    assert corps["error"]["code"] == "PDL_LINKED_ELSEWHERE"
    assert "autre@example.org" not in reponse.text
    appels_enedis.assert_not_called()


async def test_http_skip_consent_check_lu_dans_le_corps(client_http, db, appels_enedis):
    appels_enedis.side_effect = erreur_http(500)
    reponse = await client_http.post(
        client_http.url_admin_add,
        json={"user_email": EMAIL, "usage_point_id": PRM, "skip_consent_check": True},
    )
    assert reponse.json()["success"] is True
    assert (await pdl_en_base(db)) is not None


async def test_http_sans_skip_consent_check_enedis_en_panne_refuse(client_http, db, appels_enedis):
    appels_enedis.side_effect = erreur_http(500)
    reponse = await client_http.post(client_http.url_admin_add, json={"user_email": EMAIL, "usage_point_id": PRM})
    corps = reponse.json()
    assert corps["success"] is False
    assert corps["error"]["code"] == "ENEDIS_UNAVAILABLE"
    assert (await pdl_en_base(db)) is None
