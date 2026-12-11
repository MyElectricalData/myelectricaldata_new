"""MED-202, suite de MED-191 et issue #253 : les routes d'affichage lisent les marqueurs
sans les écrire, avec la même règle de sept jours ; les courbes restent exclues.
"""

import inspect
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import src.models  # noqa: F401
from src.models.base import Base
from src.models.client_mode import (
    ConfirmedEmptyDay, ConsumptionData, DataGranularity, MaxPowerData, ProductionData,
)
from src.routers import enedis_client
from src.services.local_data import LocalDataService

PDL = "12345678901234"
OTHER = "12345678901235"
EMPTY = {"success": True, "data": {}}


def window(n: int) -> date:
    return date.today() - timedelta(days=n)


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def seed_gap(db, model=ConsumptionData, granularity=DataGranularity.DAILY):
    for n in list(range(21, 31)) + list(range(1, 9)):
        fields = dict(usage_point_id=PDL, date=window(n), value=10)
        if model is not MaxPowerData:
            fields["granularity"] = granularity
        db.add(model(**fields))
    await db.commit()


async def seed_markers(db, data_type="consumption", days=range(9, 21), *,
                       pdl=PDL, granularity="daily", age=0):
    for n in days:
        db.add(ConfirmedEmptyDay(
            usage_point_id=pdl, data_type=data_type, granularity=granularity,
            day=window(n), checked_at=datetime.now(UTC) - timedelta(days=age),
        ))
    await db.commit()


@pytest.fixture
def adapter(monkeypatch):
    adapter = MagicMock(**{
        name: AsyncMock(return_value=EMPTY) for name in (
            "get_consumption_daily", "get_production_daily", "get_consumption_detail",
            "get_production_detail", "get_consumption_max_power",
        )
    })
    monkeypatch.setattr(enedis_client, "get_med_adapter", lambda: adapter)
    monkeypatch.setattr(enedis_client, "verify_pdl_ownership", AsyncMock(return_value=True))
    monkeypatch.setattr(enedis_client, "get_activation_date", AsyncMock(return_value=None))
    monkeypatch.setattr(enedis_client, "_detail_chunk_backoff", {})
    return adapter


def route_args(db, use_cache=True):
    return dict(usage_point_id=PDL, start=window(30).isoformat(), end=window(1).isoformat(),
                use_cache=use_cache, current_user=MagicMock(), db=db)


def test_constante_partagee_et_dependance_a_sens_unique():
    from src.services import local_data, sync
    from src.services.local_data import EMPTY_DAY_RETRY

    assert EMPTY_DAY_RETRY == timedelta(days=7)
    assert sync.EMPTY_DAY_RETRY is EMPTY_DAY_RETRY
    source = inspect.getsource(local_data)
    assert all(texte not in source for texte in ("from .sync", "services.sync", "from . import sync"))


async def test_requete_filtre_pdl_type_granularite_dates_et_age(db):
    from src.services.local_data import confirmed_empty_days_query

    await seed_markers(db, days=[20, 19])
    await seed_markers(db, days=[18], pdl=OTHER)
    await seed_markers(db, "production", days=[17])
    await seed_markers(db, days=[16], granularity="detailed")
    await seed_markers(db, days=[15], age=8)
    await seed_markers(db, days=[21, 14])
    query = confirmed_empty_days_query(PDL, "consumption", window(20), window(14))
    assert set((await db.execute(query)).scalars()) == {window(20), window(19)}


@pytest.mark.parametrize("kind,model", [("consumption", ConsumptionData), ("production", ProductionData)])
async def test_quotidien_exclut_trou_confirme_sans_creer_de_points(db, kind, model):
    await seed_gap(db, model)
    await seed_markers(db, kind)
    points, missing = await getattr(LocalDataService(db), f"get_{kind}_daily")(PDL, window(30), window(1))
    assert missing == []
    assert {point["d"] for point in points} == {window(n).isoformat() for n in list(range(21, 31)) + list(range(2, 9))}
    assert all(point["v"] == "10" for point in points)


async def test_marqueur_expire_redevient_manquant(db):
    await seed_gap(db)
    await seed_markers(db, age=8)
    _, missing = await LocalDataService(db).get_consumption_daily(PDL, window(30), window(1))
    assert missing == [(window(20), window(8))]


@pytest.mark.parametrize("pdl,kind,granularity", [
    (OTHER, "consumption", "daily"), (PDL, "production", "daily"),
    (PDL, "max_power", "daily"), (PDL, "consumption", "detailed"),
])
async def test_marqueur_sans_correspondance_est_ignore(db, pdl, kind, granularity):
    await seed_gap(db)
    await seed_markers(db, kind, pdl=pdl, granularity=granularity)
    _, missing = await LocalDataService(db).get_consumption_daily(PDL, window(30), window(1))
    assert missing == [(window(20), window(8))]


@pytest.mark.parametrize("kind,model", [("consumption", ConsumptionData), ("production", ProductionData)])
async def test_courbe_ignore_marqueurs_quotidiens(db, kind, model):
    await seed_gap(db, model, DataGranularity.DETAILED)
    await seed_markers(db, kind)
    points, missing = await getattr(LocalDataService(db), f"get_{kind}_detail")(PDL, window(30), window(1))
    assert len(points) == 17
    assert missing == [(window(20), window(8))]


@pytest.mark.parametrize("kind,expected", [("max_power", []), ("consumption", [(window(20), window(8))])])
async def test_puissance_max_filtre_par_type(db, kind, expected):
    await seed_gap(db, MaxPowerData)
    await seed_markers(db, kind)
    points, missing = await LocalDataService(db).get_max_power(PDL, window(30), window(1))
    assert len(points) == 17
    assert missing == expected


async def test_jours_recents_sans_donnee_ni_marqueur_restent_manquants(db):
    await seed_gap(db)
    await seed_markers(db)
    # Retirer les mesures récentes, sans créer de marqueurs pour elles.
    from sqlalchemy import delete
    await db.execute(delete(ConsumptionData).where(ConsumptionData.date >= window(2)))
    await db.commit()
    _, missing = await LocalDataService(db).get_consumption_daily(PDL, window(30), window(0))
    assert missing == [(window(2), window(0))]


@pytest.mark.parametrize("kind,model", [("consumption", ConsumptionData), ("production", ProductionData)])
async def test_route_quotidienne_couverte_ne_sollicite_pas_la_passerelle(db, adapter, kind, model):
    await seed_gap(db, model)
    await seed_markers(db, kind)
    response = await getattr(enedis_client, f"get_{kind}_daily")(**route_args(db))
    assert response.success
    assert response.data["_from_local_cache"] is True
    getattr(adapter, f"get_{kind}_daily").assert_not_awaited()


@pytest.mark.parametrize("kind,model", [("consumption", ConsumptionData), ("production", ProductionData)])
async def test_route_quotidienne_redemande_trou_expire(db, adapter, kind, model):
    await seed_gap(db, model)
    await seed_markers(db, kind, age=8)
    response = await getattr(enedis_client, f"get_{kind}_daily")(**route_args(db))
    assert response.success
    getattr(adapter, f"get_{kind}_daily").assert_awaited_once_with(PDL, window(20).isoformat(), window(8).isoformat())


async def test_route_puissance_max_couverte_ne_sollicite_pas_la_passerelle(db, adapter):
    await seed_gap(db, MaxPowerData)
    await seed_markers(db, "max_power")
    response = await enedis_client.get_max_power(**route_args(db))
    assert response.success
    adapter.get_consumption_max_power.assert_not_awaited()


async def test_route_courbe_redemande_trou_malgre_marqueurs(db, adapter):
    await seed_gap(db, ConsumptionData, DataGranularity.DETAILED)
    await seed_markers(db)
    response = await enedis_client.get_consumption_detail(**route_args(db))
    assert response.success
    adapter.get_consumption_detail.assert_awaited_once_with(PDL, window(20).isoformat(), window(8).isoformat())


async def test_route_sans_cache_appelle_passerelle(db, adapter):
    await seed_gap(db)
    await seed_markers(db)
    response = await enedis_client.get_consumption_daily(**route_args(db, use_cache=False))
    assert response.success
    adapter.get_consumption_daily.assert_awaited_once_with(PDL, window(30).isoformat(), window(1).isoformat(), use_cache=False)
