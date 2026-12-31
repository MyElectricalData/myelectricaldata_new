"""MED-233 (revue) : un relevé rejoué à l'identique par la synchro ne repousse pas son updated_at.

L'export VictoriaMetrics / InfluxDB incrémental relit les relevés dont updated_at dépasse son curseur.
Si l'upsert de la synchro le repousse à chaque conflit, valeur inchangée comprise, chaque jour rejoué
par la synchro repart vers la cible au passage suivant. Seul un changement de valeur doit le faire.
SQLite toujours ; PostgreSQL si TEST_POSTGRES_URL est posé (fixtures de test_daily_duplicates).
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from src.models.client_mode import ConsumptionData, DataGranularity, ProductionData
from src.services.sync import upsert_energy
from tests.integration import test_daily_duplicates as base
from tests.integration.test_daily_duplicates import PDL, START, _energy, _sync_service

# Fixtures SQLite / PostgreSQL de MED-103, reprises telles quelles
db_url = base.db_url
session = base.session

OLD = datetime(2020, 1, 1, tzinfo=UTC)
MODELS = [ConsumptionData, ProductionData]


async def _age_rows(db, model) -> None:
    await db.execute(update(model).values(updated_at=OLD))
    await db.commit()


async def _updated_at(db, model) -> list[datetime]:
    db.expire_all()
    rows = (await db.execute(select(model.updated_at).order_by(model.date, model.interval_start))).scalars().all()
    return [value if value.tzinfo else value.replace(tzinfo=UTC) for value in rows]


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("interval", [None, "00:30"], ids=["daily", "detailed"])
async def test_synchro_valeur_identique_garde_updated_at(session, monkeypatch, model, interval):
    service = _sync_service(session, monkeypatch)
    records = [_energy(START + timedelta(days=i), 1000 + i, interval) for i in range(3)]
    await service._upsert_energy_records(records, model)
    await _age_rows(session, model)

    await service._upsert_energy_records([dict(r) for r in records], model)

    assert await _updated_at(session, model) == [OLD, OLD, OLD]


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("interval", [None, "00:30"], ids=["daily", "detailed"])
async def test_synchro_valeur_changee_avance_updated_at(session, monkeypatch, model, interval):
    service = _sync_service(session, monkeypatch)
    await service._upsert_energy_records([_energy(START + timedelta(days=i), 1000 + i, interval) for i in range(3)], model)
    await _age_rows(session, model)

    # Le jour du milieu est corrigé, les deux autres reviennent à l'identique
    await service._upsert_energy_records(
        [_energy(START + timedelta(days=i), 1000 + i + (500 if i == 1 else 0), interval) for i in range(3)], model
    )

    stamps = await _updated_at(session, model)
    assert stamps[0] == OLD and stamps[2] == OLD
    assert stamps[1] > OLD + timedelta(days=365)


@pytest.mark.parametrize("model", MODELS)
async def test_detail_batch_valeur_identique_garde_updated_at(session, model):
    """Même règle pour l'upsert des pages /detail/batch (MED-192), qui écrit la courbe hors synchro"""
    points = [{"v": str(200 + i), "d": f"{START.isoformat()} 0{i}:30:00", "p": "PT30M"} for i in range(3)]
    assert await upsert_energy(session, model, points, PDL, DataGranularity.DETAILED) == 3
    await _age_rows(session, model)

    points[2]["v"] = "999"
    await upsert_energy(session, model, points, PDL, DataGranularity.DETAILED)

    stamps = await _updated_at(session, model)
    assert stamps[:2] == [OLD, OLD]
    assert stamps[2] > OLD + timedelta(days=365)
