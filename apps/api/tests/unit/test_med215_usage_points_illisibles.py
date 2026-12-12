"""Une liste de PDL illisible ne doit jamais provoquer une purge (MED-215)."""

from collections import Counter
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import src.models  # noqa: F401
from src.adapters.myelectricaldata import MyElectricalDataAdapter, RateLimitExceededError
from src.models.base import Base
from src.models.pdl import PDL
from src.models.user import User
from src.services import sync as sync_module
from src.services.sync import SyncService

PRM_PARTAGE = "12345678901240"
PRM_PROPRE = "12345678901241"
ERREUR_INTERNE = {"success": False, "error": {"code": "INTERNAL_ERROR", "message": "boom"}}


@pytest.fixture(autouse=True)
def etat_sync_vide(monkeypatch):
    monkeypatch.setattr(sync_module, "_quota_blocked_until", None)
    monkeypatch.setattr(sync_module, "_pdl_list_cache", None)


@pytest.fixture
async def adaptateur():
    adapter = MyElectricalDataAdapter()
    adapter.client_secret = "secret"
    adapter.base_url = "https://gw.test/api"
    yield adapter
    await adapter.close()


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(User(id="local-user", email="client@example.org", hashed_password="x", client_id="cid", client_secret="x"))
        await session.commit()
        yield session
    await engine.dispose()


def installer_passerelle(adapter, statut=200, corps=None):
    appels = Counter()

    def handler(request):
        chemin = request.url.path
        appels[chemin] += 1
        if chemin == "/api/admin/shared-pdls":
            return httpx.Response(200, json={"success": True, "data": {"pdls": []}})
        assert chemin == "/api/pdl"
        if corps is None:
            return httpx.Response(statut, content=b"")
        return httpx.Response(statut, json=corps)

    adapter._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return appels


def verifier_erreur(exc):
    assert type(exc.value).__name__ == "UsagePointsUnreadableError"
    assert not isinstance(exc.value, ValueError)
    assert "/pdl" in str(exc.value)


async def ajouter_pdls(db, partage=True, propre=True):
    if partage:
        db.add(PDL(id="p-shared", usage_point_id=PRM_PARTAGE, user_id="local-user", shared_owner_id="owner-1", shared_owner_email="o@example.org", is_active=True))
    if propre:
        db.add(PDL(id="p-own", usage_point_id=PRM_PROPRE, user_id="local-user", name="Maison", is_active=True))
    await db.commit()


def creer_service(db, adapter):
    service = SyncService.__new__(SyncService)
    service.db = db
    service.adapter = adapter
    service.sync_pdl = AsyncMock(side_effect=lambda usage_point_id: {"usage_point_id": usage_point_id})
    service.purge_pdl = AsyncMock(wraps=service.purge_pdl)
    return service


@pytest.mark.parametrize(
    "corps",
    [ERREUR_INTERNE, {"success": False, "error": {"code": "MAINTENANCE"}},
     {"success": True, "data": {"pdls": []}}, {"success": True, "data": None}, {}],
    ids=["erreur_interne", "maintenance", "objet", "null", "vide"],
)
async def test_liste_illisible_leve_une_erreur_typee(adaptateur, corps):
    installer_passerelle(adaptateur, corps=corps)
    with pytest.raises(RuntimeError) as exc:
        await adaptateur.get_usage_points()
    verifier_erreur(exc)


async def test_liste_vide_valide(adaptateur):
    installer_passerelle(adaptateur, corps={"success": True, "data": []})
    assert await adaptateur.get_usage_points() == {"usage_points": []}


@pytest.mark.parametrize("erreur", [
    {"code": "RATE_LIMIT_EXCEEDED", "message": "q"},
    {"code": "ENEDIS_RATE_LIMITED", "message": "q", "reason": "queue_full"},
], ids=["quota", "file_pleine"])
async def test_refus_quota_conserve_son_erreur(adaptateur, erreur):
    installer_passerelle(adaptateur, corps={"success": False, "error": erreur})
    with pytest.raises(RateLimitExceededError):
        await adaptateur.get_usage_points()


async def test_partages_liste_propre_illisible_sans_purge(db, adaptateur):
    await ajouter_pdls(db, propre=False)
    appels = installer_passerelle(adaptateur, corps=ERREUR_INTERNE)
    service = creer_service(db, adaptateur)
    with pytest.raises(RuntimeError) as exc:
        await service.sync_shared_pdls(own_usage_points=None)
    verifier_erreur(exc)
    service.purge_pdl.assert_not_awaited()
    # L'ordre des deux lectures est libre : seule compte l'absence de purge
    assert appels["/api/admin/shared-pdls"] <= 1
    assert appels["/api/pdl"] == 1
    await db.rollback()
    pdl = (await db.execute(select(PDL).where(PDL.id == "p-shared"))).scalar_one()
    assert pdl.is_active is True


async def test_sync_all_liste_illisible_repli_sans_volet_partage(db, adaptateur):
    await ajouter_pdls(db)
    appels = installer_passerelle(adaptateur, corps=ERREUR_INTERNE)
    service = creer_service(db, adaptateur)
    resultat = await service.sync_all(max_pdl_list_age=None)
    assert [appel.args[0] for appel in service.sync_pdl.await_args_list] == [PRM_PROPRE]
    service.purge_pdl.assert_not_awaited()
    await db.rollback()
    assert (await db.execute(select(PDL).where(PDL.id == "p-shared"))).scalar_one().is_active is True
    assert appels["/api/pdl"] == 1
    assert appels["/api/admin/shared-pdls"] == 0
    assert sync_module._quota_blocked_until is None
    assert sync_module._pdl_list_cache is None
    assert resultat["success"] is False
    assert any(e["pdl"] is None and "repli" in e["error"] for e in resultat["errors"])


async def test_sync_liste_illisible_ne_modifie_aucun_pdl(db, adaptateur):
    await ajouter_pdls(db, partage=False)
    installer_passerelle(adaptateur, corps=ERREUR_INTERNE)
    service = creer_service(db, adaptateur)
    with pytest.raises(RuntimeError) as exc:
        await service.sync_pdl_list("local-user")
    verifier_erreur(exc)
    await db.rollback()
    pdls = (await db.execute(select(PDL))).scalars().all()
    assert len(pdls) == 1
    assert pdls[0].id == "p-own"
    assert pdls[0].name == "Maison"


async def test_sync_all_502_repli_puis_tente_les_partages(db, adaptateur):
    await ajouter_pdls(db)
    appels = installer_passerelle(adaptateur, statut=502)
    service = creer_service(db, adaptateur)
    await service.sync_all()
    assert PRM_PROPRE in [appel.args[0] for appel in service.sync_pdl.await_args_list]
    assert appels["/api/admin/shared-pdls"] >= 1
    assert appels["/api/pdl"] >= 2
    service.purge_pdl.assert_not_awaited()
    await db.rollback()
    assert (await db.execute(select(PDL).where(PDL.id == "p-shared"))).scalar_one().is_active is True
    assert sync_module._quota_blocked_until is None


async def test_sync_all_401_arrete_sans_repli_ni_partages(db, adaptateur):
    await ajouter_pdls(db)
    appels = installer_passerelle(adaptateur, statut=401, corps={"detail": "Invalid authentication"})
    service = creer_service(db, adaptateur)
    resultat = await service.sync_all()
    assert resultat["auth_refused"] is True
    service.sync_pdl.assert_not_awaited()
    assert appels["/api/admin/shared-pdls"] == 0


async def test_sync_all_quota_bloque_sans_repli_ni_purge(db, adaptateur):
    await ajouter_pdls(db)
    installer_passerelle(adaptateur, corps={"success": False, "error": {"code": "RATE_LIMIT_EXCEEDED", "message": "q"}})
    service = creer_service(db, adaptateur)
    await service.sync_all()
    assert sync_module._quota_blocked_until is not None
    service.sync_pdl.assert_not_awaited()
    service.purge_pdl.assert_not_awaited()
