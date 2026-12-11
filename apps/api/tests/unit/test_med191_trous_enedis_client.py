"""Mémorisation temporaire des jours sans mesure confirmés par Enedis."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import src.models  # noqa: F401
from src.adapters.myelectricaldata import RateLimitExceededError
from src.models.base import Base
from src.models.client_mode import ConsumptionData, DataGranularity, MaxPowerData, ProductionData
from src.services.sync import SyncService

PDL = "12345678901234"
OTHER = "12345678901235"


def window(n: int) -> date:
    return date.today() - timedelta(days=n)


def response(days=()):
    return {"success": True, "data": {"grandeur": [{"points": [
        {"d": day.isoformat(), "v": "123"} for day in days
    ]}]}}


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def service_for(db):
    service = SyncService.__new__(SyncService)
    service.db = db
    service.adapter = MagicMock()
    return service


async def seed_gap(db, model=ConsumptionData, pdl=PDL):
    for n in list(range(21, 31)) + list(range(1, 9)):
        fields = dict(usage_point_id=pdl, date=window(n), value=10)
        if model is not MaxPowerData:
            fields["granularity"] = DataGranularity.DAILY
        db.add(model(**fields))
    await db.commit()


def gap_calls(fetch, first_day=None, last_day=None):
    first_day = first_day or window(20)
    last_day = last_day or window(8)
    return [(date.fromisoformat(c.args[1]), date.fromisoformat(c.args[2]))
            for c in fetch.await_args_list
            if date.fromisoformat(c.args[1]) < last_day and date.fromisoformat(c.args[2]) > first_day]


async def run(service, fetch, data_type="consumption", model=ConsumptionData, pdl=PDL,
              granularity=DataGranularity.DAILY, max_days=30):
    return await service._sync_energy_data(pdl, data_type, granularity, max_days, fetch, model)


async def marker_count(db):
    exists = (await db.execute(text("SELECT count(*) FROM sqlite_master WHERE type='table' AND name='confirmed_empty_days'"))).scalar_one()
    if not exists:
        return 0
    return (await db.execute(text("SELECT count(*) FROM confirmed_empty_days"))).scalar_one()


async def markers(db):
    assert await marker_count(db) > 0, "aucun jour vide confirmé enregistré"
    from src.models.client_mode import ConfirmedEmptyDay
    return (await db.execute(select(ConfirmedEmptyDay))).scalars().all()


@pytest.mark.parametrize("data_type,model", [("consumption", ConsumptionData), ("production", ProductionData)])
async def test_trou_quotidien_memorise(db, data_type, model):
    await seed_gap(db, model)
    service, fetch = service_for(db), AsyncMock(return_value=response())
    await run(service, fetch, data_type, model)
    assert gap_calls(fetch) == [(window(20), window(8))]
    rows = await markers(db)
    assert {r.day for r in rows} == {window(n) for n in range(9, 21)}
    assert all(r.usage_point_id == PDL and r.data_type == data_type and r.granularity == DataGranularity.DAILY for r in rows)
    fetch.reset_mock()
    await run(service, fetch, data_type, model)
    assert gap_calls(fetch) == []


@pytest.mark.parametrize("data_type,model", [("consumption", ConsumptionData), ("production", ProductionData)])
async def test_deuxieme_synchro_ne_redemande_pas_le_trou(db, data_type, model):
    """Preuve par les appels seuls (sans lire la table) : le quota n'est plus consommé pour un trou connu."""
    await seed_gap(db, model)
    service, fetch = service_for(db), AsyncMock(return_value=response())
    await run(service, fetch, data_type, model)
    assert gap_calls(fetch) == [(window(20), window(8))]
    fetch.reset_mock()
    await run(service, fetch, data_type, model)
    assert gap_calls(fetch) == [], "le trou confirmé vide est redemandé à la passerelle à chaque synchro"


@pytest.mark.parametrize("target_pdl,target_type,target_model", [(PDL, "production", ProductionData), (OTHER, "consumption", ConsumptionData)])
async def test_marqueur_isole_par_pdl_et_type(db, target_pdl, target_type, target_model):
    await seed_gap(db)
    await seed_gap(db, target_model, target_pdl)
    service = service_for(db)
    await run(service, AsyncMock(return_value=response()))
    assert len(await markers(db)) == 12
    fetch = AsyncMock(return_value=response())
    await run(service, fetch, target_type, target_model, target_pdl)
    assert gap_calls(fetch) == [(window(20), window(8))]


async def test_puissance_max_independante_et_memorisee(db, monkeypatch):
    from src.services import sync as sync_module
    monkeypatch.setattr(sync_module, "MAX_DAILY_DAYS", 30)
    await seed_gap(db)
    await seed_gap(db, MaxPowerData)
    service = service_for(db)
    await run(service, AsyncMock(return_value=response()))
    assert len(await markers(db)) == 12
    fetch = service.adapter.get_consumption_max_power = AsyncMock(return_value=response())
    await service._sync_consumption_max_power(PDL)
    assert gap_calls(fetch) == [(window(20), window(8))]
    rows = await markers(db)
    assert {r.day for r in rows if r.data_type == "max_power"} == {window(n) for n in range(9, 21)}
    assert all(r.granularity == DataGranularity.DAILY for r in rows)
    fetch.reset_mock()
    await service._sync_consumption_max_power(PDL)
    assert gap_calls(fetch) == []


async def test_reponse_partielle_ne_marque_aucun_jour(db):
    await seed_gap(db)
    service = service_for(db)
    fetch = AsyncMock(return_value=response([window(n) for n in (20, 19, 18)]))
    await run(service, fetch)
    assert await marker_count(db) == 0
    fetch.reset_mock()
    await run(service, fetch)
    assert gap_calls(fetch) == [(window(17), window(8))]


def gateway_500():
    request = httpx.Request("GET", "https://gateway.invalid/")
    return httpx.HTTPStatusError("503", request=request, response=httpx.Response(503, request=request))


@pytest.mark.parametrize("kind", ["failure", "value_error", "quota", "http_500", "partial_error"])
async def test_erreurs_ne_marquent_pas_et_sont_redemandees(db, kind):
    await seed_gap(db)
    service = service_for(db)
    outcomes = {
        "failure": {"success": False, "data": None, "error": {"code": "ENEDIS_ERROR", "message": "erreur"}},
        "value_error": ValueError("erreur"),
        "quota": RateLimitExceededError(),
        "http_500": gateway_500(),
        "partial_error": {**response(), "error": {"code": "PARTIAL_DATA", "message": "incomplet"}},
    }
    outcome = outcomes[kind]

    async def on_gap(_pdl, start, end):
        # Depuis MED-190 la plage récente (J-2/J-1 redemandés) part AVANT le trou : l'erreur ne vise que le trou,
        # sinon un refus sur l'appel récent arrêterait la synchro avant de l'atteindre
        if not (date.fromisoformat(start) < window(8) and date.fromisoformat(end) > window(20)):
            return response()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    fetch = AsyncMock(side_effect=on_gap)
    for _ in range(2):
        if kind in ("quota", "http_500"):
            with pytest.raises(type(outcome)):
                await run(service, fetch)
        else:
            await run(service, fetch)
        assert gap_calls(fetch) == [(window(20), window(8))]
        assert await marker_count(db) == 0
        fetch.reset_mock()


async def test_jours_recents_jusqua_j_moins_trois_exclus(db):
    service, fetch = service_for(db), AsyncMock(return_value=response())
    await run(service, fetch, max_days=8)
    assert {r.day for r in await markers(db)} == {window(n) for n in range(4, 9)}
    fetch.reset_mock()
    await run(service, fetch, max_days=8)
    assert gap_calls(fetch, window(3), window(0)) == [(window(3), window(0))]


async def test_revalidation_renouvelle_sans_doublon(db):
    await seed_gap(db)
    service, fetch = service_for(db), AsyncMock(return_value=response())
    await run(service, fetch)
    assert len(await markers(db)) == 12
    from src.models.client_mode import ConfirmedEmptyDay
    for age in (6, 8):
        await db.execute(update(ConfirmedEmptyDay).values(checked_at=datetime.now(UTC) - timedelta(days=age)))
        await db.commit()
        fetch.reset_mock()
        await run(service, fetch)
        assert gap_calls(fetch) == ([] if age == 6 else [(window(20), window(8))])
    rows = await markers(db)
    assert len(rows) == 12
    assert all(timedelta(0) <= datetime.now(UTC) - r.checked_at < timedelta(minutes=1) for r in rows)


async def test_revalidation_enregistre_les_nouveaux_points(db):
    await seed_gap(db)
    service, fetch = service_for(db), AsyncMock(return_value=response())
    await run(service, fetch)
    assert len(await markers(db)) == 12
    from src.models.client_mode import ConfirmedEmptyDay
    await db.execute(update(ConfirmedEmptyDay).values(checked_at=datetime.now(UTC) - timedelta(days=8)))
    await db.commit()
    fetch.return_value = response([window(n) for n in (20, 19, 18)])
    fetch.reset_mock()
    await run(service, fetch)
    assert gap_calls(fetch) == [(window(20), window(8))]
    dates = set((await db.execute(select(ConsumptionData.date).where(ConsumptionData.value == 123))).scalars())
    assert dates == {window(n) for n in (20, 19, 18)}
    fetch.reset_mock()
    await run(service, fetch)
    assert all(start >= window(17) for start, end in gap_calls(fetch))


async def test_courbe_vide_toujours_redemandee(db):
    service, fetch = service_for(db), AsyncMock(return_value=response())
    await run(service, fetch, granularity=DataGranularity.DETAILED, max_days=14)
    assert fetch.await_count == 2
    fetch.reset_mock()
    await run(service, fetch, granularity=DataGranularity.DETAILED, max_days=14)
    assert fetch.await_count == 2
    assert await marker_count(db) == 0


async def test_mesures_normales_enregistrees_et_non_redemandees(db):
    await seed_gap(db)
    service = service_for(db)
    fetch = AsyncMock(return_value=response([window(n) for n in range(9, 21)]))
    await run(service, fetch)
    count = (await db.execute(select(func.count()).select_from(ConsumptionData).where(ConsumptionData.value == 123))).scalar_one()
    assert count == 12
    fetch.reset_mock()
    await run(service, fetch)
    assert gap_calls(fetch) == []
