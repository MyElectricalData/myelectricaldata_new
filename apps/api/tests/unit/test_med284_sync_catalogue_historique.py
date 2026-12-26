"""Arrivée de l'historique EDF en mode client et réversibilité de la synchro."""

from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models.base import Base
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.pdl import PDL
from src.models.role import Role
from src.models.user import User
from src.routers.energy_offers import _offer_to_dict
from src.services.sync import SyncService
from tests.unit.postgres_reel import postgres_url  # noqa: F401
from tests.unit.test_med284_ha_cout_par_grille import (
    BASCULE,
    FIN,
    PDL_ID,
    catalogue,
    exporteur,
    grille,
    installer,
    releves,
    selection,
)

FEVRIER_2025 = datetime.fromisoformat("2025-01-31T23:00:00Z")
FIN_JUILLET_2025 = datetime.fromisoformat("2025-07-31T21:59:59Z")
AOUT_2025 = datetime.fromisoformat("2025-07-31T22:00:00Z")
FIN_JANVIER_2026 = datetime.fromisoformat("2026-01-31T22:59:59Z")
FEVRIER_2026 = datetime.fromisoformat("2026-01-31T23:00:00Z")


@pytest.fixture(params=["sqlite", "postgres"])
def url(request):
    if request.param == "postgres":
        return request.getfixturevalue("postgres_url")
    return "sqlite+aiosqlite:///:memory:"


@pytest.fixture
async def db(url):
    moteur = create_async_engine(url)
    tables = [Role.__table__, User.__table__, EnergyProvider.__table__, EnergyOffer.__table__, PDL.__table__]
    try:
        async with moteur.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=tables)
        async with async_sessionmaker(moteur, expire_on_commit=False)() as session:
            await installer(session, "BASE", catalogue("BASE"), "close")
            yield session
    finally:
        async with moteur.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all, tables=tables)
        await moteur.dispose()


def catalogue_distant(migre):
    close, courante = catalogue("BASE")
    offres = [close, courante]
    if migre:
        close.valid_from = AOUT_2025
        close.valid_to = FIN_JANVIER_2026
        offres.extend(
            [
                grille(
                    "fevrier-2025",
                    valid_from=FEVRIER_2025,
                    valid_to=FIN_JUILLET_2025,
                    is_active=False,
                    base_price=0.2016,
                ),
                grille("fevrier-2026", valid_from=FEVRIER_2026, valid_to=FIN, is_active=False, base_price=0.1940),
            ]
        )
    return [_offer_to_dict(offre) | {"provider_id": "edf-passerelle"} for offre in offres]


@pytest.fixture
def service(db, monkeypatch):
    adaptateur = AsyncMock()
    adaptateur.get_energy_providers.return_value = {"data": [{"id": "edf-passerelle", "name": "EDF"}]}
    monkeypatch.setattr("src.services.sync.get_med_adapter", lambda: adaptateur)
    return SyncService(db)


async def synchroniser(service, catalogue):
    service.adapter.get_energy_offers.return_value = {"success": True, "data": catalogue}
    bilan = await service.sync_energy_offers()
    service.adapter.get_energy_offers.assert_awaited_with(include_history=True)
    assert bilan["errors"] == []
    service.db.expire_all()
    return bilan


async def test_arrivee_des_grilles_closes(db, service):
    bilan = await synchroniser(service, catalogue_distant(True))
    assert (bilan["created"], bilan["updated"]) == (2, 1)
    offres = {offre.id: offre for offre in await db.scalars(select(EnergyOffer))}
    attendues = {
        "fevrier-2025": (FEVRIER_2025, FIN_JUILLET_2025, False, 0.2016),
        "close": (AOUT_2025, FIN_JANVIER_2026, False, 0.1952),
        "fevrier-2026": (FEVRIER_2026, FIN, False, 0.1940),
        "courante": (BASCULE, None, True, 0.2001),
    }
    assert offres.keys() == attendues.keys()
    for identifiant, (debut, fin, active, prix) in attendues.items():
        offre = offres[identifiant]
        assert (offre.valid_from, offre.valid_to, offre.is_active) == (debut, fin, active)
        assert float(offre.base_price) == pytest.approx(prix)
        assert offre.provider_id == "edf-local"
    assert await selection(db) == "close"


@pytest.mark.parametrize(
    ("migre", "prix"),
    [
        pytest.param(True, [0.2016, 0.1952, 0.1940, 0.2001], id="passerelle-migree"),
        pytest.param(False, [0.1952, 0.1952, 0.1952, 0.2001], id="passerelle-non-migree"),
    ],
)
async def test_export_apres_synchro(db, service, migre, prix):
    await synchroniser(service, catalogue_distant(migre))
    dates = [
        "2025-03-10T12:00:00+01:00",
        "2025-10-10T12:00:00+02:00",
        "2026-03-10T12:00:00+01:00",
        "2026-08-10T12:00:00+02:00",
    ]
    couts = await exporteur("BASE")._get_cost_statistics_by_tariff(db, PDL_ID, {"base": releves(dates)})
    # Pour un kWh dans chaque période, le coût en euros est le prix unitaire du catalogue reçu.
    assert [s["start"] for s in couts["base"]] == dates
    assert [s["state"] for s in couts["base"]] == pytest.approx(prix)
    assert await selection(db) == "close"


async def test_deuxieme_synchro_identique(service):
    await synchroniser(service, catalogue_distant(True))
    bilan = await synchroniser(service, catalogue_distant(True))
    assert (bilan["created"], bilan["updated"], bilan["deleted"], bilan["unchanged"]) == (0, 0, 0, 4)


async def test_retour_arriere(db, service):
    await synchroniser(service, catalogue_distant(True))
    bilan = await synchroniser(service, catalogue_distant(False))
    assert bilan["deleted"] == 2
    assert set(await db.scalars(select(EnergyOffer.id))) == {"close", "courante"}
    assert await selection(db) == "close"
    close = await db.get(EnergyOffer, "close")
    assert close.valid_to == FIN
    assert close.valid_from is None


async def test_reouverture_efface_la_fin(db, service):
    offres = catalogue_distant(False)
    offres[0].update(is_active=True, valid_to=None)
    await synchroniser(service, offres[:1])
    close = await db.get(EnergyOffer, "close")
    assert close.is_active
    assert close.valid_to is None
    assert await selection(db) == "close"
