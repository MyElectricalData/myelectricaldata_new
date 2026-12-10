"""Régression de l'export Home Assistant en l'absence de courbe de charge (MED-189)."""

from collections.abc import AsyncIterator
from datetime import date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.adapters.enedis_format import v5_to_2026
from src.models.client_mode import ConsumptionData, DataGranularity, ProductionData
from src.services.exporters import home_assistant
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile
from src.services.sync import SyncService

PDL = "12345678901234"
DAY = date(2026, 10, 27)
NOW = datetime(2026, 10, 28, 8, 0)
NIGHT = [(22 * 60, 6 * 60)]


class FrozenDate(date):
    @classmethod
    def today(cls) -> date:
        return NOW.date()


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None) -> datetime:  # type: ignore[override]
        return NOW


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(home_assistant, "date", FrozenDate)
    monkeypatch.setattr(home_assistant, "datetime", FrozenDatetime)


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'repli.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(ConsumptionData.__table__.create)
        await conn.run_sync(ProductionData.__table__.create)
    async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def daily_records(db: AsyncSession, days: list[str], value: int, kind: str) -> list[dict[str, Any]]:
    response = {
        "meter_reading": {
            "usage_point_id": PDL,
            "start": days[0],
            "end": "2026-10-28",
            "reading_type": {"unit": "Wh"},
            "interval_reading": [{"value": str(value), "date": day} for day in days],
        }
    }
    converted = v5_to_2026(response, grandeur_metier=kind, grandeur_physique="EA", pas="P1D")
    records = SyncService(db)._parse_meter_reading(converted, PDL, DataGranularity.DAILY)
    assert len(records) == len(days)
    assert all(record["raw_data"] and "p" not in record["raw_data"] for record in records)
    return records


def exporter_for(profile: str = "BASE") -> HomeAssistantExporter:
    exporter = HomeAssistantExporter({"mqtt_broker": "mqtt.local"})
    ranges = NIGHT if profile == "HC_HP" else None
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile(profile), ranges, None))  # type: ignore[method-assign]
    return exporter


def total(series: list[dict[str, Any]]) -> float:
    return sum(point["state"] for point in series)


async def test_consommation_base_journaliere(db: AsyncSession) -> None:
    """Trois jours déjà exprimés en Wh doivent conserver leur total et leur cumul en BASE."""
    records = daily_records(db, ["2026-10-25", "2026-10-26", "2026-10-27"], 24000, "CONS")
    db.add_all([ConsumptionData(**record) for record in records])
    await db.commit()

    series = (await exporter_for()._get_consumption_statistics_by_tariff(db, PDL))["base"]
    assert total(series) == pytest.approx(72.0)
    assert series[-1]["sum"] == pytest.approx(72.0)


async def test_consommation_hc_hp_journaliere(db: AsyncSession) -> None:
    """Le repli journalier doit répartir 24 kWh entre 8 heures creuses et 16 heures pleines."""
    records = daily_records(db, [DAY.isoformat()], 24000, "CONS")
    db.add_all([ConsumptionData(**record) for record in records])
    await db.commit()

    stats = await exporter_for("HC_HP")._get_consumption_statistics_by_tariff(db, PDL)
    hc, hp = total(stats["hc"]), total(stats["hp"])
    assert hc + hp == pytest.approx(24.0)
    assert hc == pytest.approx(8.0)
    assert hp == pytest.approx(16.0)


async def test_production_journaliere(db: AsyncSession) -> None:
    """La production journalière est déjà en Wh et ne doit pas être divisée par deux."""
    records = daily_records(db, [DAY.isoformat()], 12000, "PROD")
    db.add_all([ProductionData(**record) for record in records])
    await db.commit()

    series = await exporter_for()._get_production_statistics(db, PDL)
    assert total(series) == pytest.approx(12.0)


@pytest.mark.parametrize("model", [ConsumptionData, ProductionData], ids=["consommation", "production"])
async def test_courbe_detaillee_30_minutes(db: AsyncSession, model: type[ConsumptionData] | type[ProductionData]) -> None:
    """Une puissance de 1 000 W sur 48 demi-heures doit toujours donner 24 kWh."""
    db.add_all([
        model(usage_point_id=PDL, date=DAY, granularity=DataGranularity.DETAILED,
              interval_start=f"{minute // 60:02d}:{minute % 60:02d}", value=1000, raw_data={"p": "PT30M"})
        for minute in range(0, 1440, 30)
    ])
    await db.commit()
    exporter = exporter_for()
    if model is ConsumptionData:
        series = (await exporter._get_consumption_statistics_by_tariff(db, PDL))["base"]
    else:
        series = await exporter._get_production_statistics(db, PDL)
    assert total(series) == pytest.approx(24.0)


async def test_journalier_sans_raw_data(db: AsyncSession) -> None:
    """Un relevé journalier sans données brutes doit continuer à conserver ses Wh."""
    db.add(ConsumptionData(usage_point_id=PDL, date=DAY, granularity=DataGranularity.DAILY,
                           interval_start=None, value=24000, raw_data=None))
    await db.commit()

    series = (await exporter_for()._get_consumption_statistics_by_tariff(db, PDL))["base"]
    assert total(series) == pytest.approx(24.0)
