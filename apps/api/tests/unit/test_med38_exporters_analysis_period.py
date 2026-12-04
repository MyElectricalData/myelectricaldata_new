"""Exports annuels : compatibilité civile puis préférence personnalisée persistée."""

from collections.abc import AsyncIterator
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import User
from src.models.client_mode import ConsumptionData, ProductionData, DataGranularity, MaxPowerData
from src.models.energy_provider import EnergyOffer
from src.models.pdl import PDL
from src.models.tempo_day import TempoDay
from src.services.exporters import home_assistant, mqtt
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.mqtt import MQTTExporter
from src.services.exporters.tariff import TariffProfile
from src.services.statistics import StatisticsService

PDL_ID = "12345678901234"
TODAY = date(2026, 12, 4)
CUSTOM = {"preset": "custom", "custom_date": {"day": 13, "month": 10}}
DAILY = {
    date(2025, 1, 1): 1000, date(2025, 10, 12): 2000,
    date(2025, 10, 13): 4000, date(2025, 12, 3): 8000,
    date(2025, 12, 4): 16000, date(2026, 1, 1): 32000,
    date(2026, 10, 12): 64000, date(2026, 10, 13): 128000,
    date(2026, 12, 3): 256000,
}


class FrozenDate(date):
    @classmethod
    def today(cls):
        return TODAY


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(home_assistant, "date", FrozenDate)
    monkeypatch.setattr(mqtt, "date", FrozenDate)


@pytest.fixture
async def db_user() -> AsyncIterator:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for table in (User.__table__, PDL.__table__, EnergyOffer.__table__, TempoDay.__table__,
                      ConsumptionData.__table__, ProductionData.__table__, MaxPowerData.__table__):
            await conn.run_sync(table.create)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        user = User(email="local@example.test", hashed_password="x", client_id="local", client_secret="x")
        db.add(user)
        await db.flush()
        db.add(PDL(usage_point_id=PDL_ID, user_id=user.id, has_production=True))
        for model in (ConsumptionData, ProductionData):
            db.add_all([model(usage_point_id=PDL_ID, date=day, granularity=DataGranularity.DAILY, value=value)
                        for day, value in DAILY.items()])
        for day in (date(2026, 1, 1), date(2026, 10, 12), date(2026, 10, 13), date(2026, 12, 3)):
            for hour in ("10:00", "23:00"):
                db.add(ConsumptionData(usage_point_id=PDL_ID, date=day, granularity=DataGranularity.DETAILED,
                                       interval_start=hour, value=2000, raw_data={"p": "PT30M"}))
        await db.commit()
        yield db, user
    await engine.dispose()


async def save_period(db, user, period):
    user.analysis_period = period
    await db.commit()


def ha_exporter():
    exporter = HomeAssistantExporter({"mqtt_broker": "mqtt.local"})
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("BASE"), [], None))
    return exporter


async def linky_values(db):
    exporter = ha_exporter()
    published = {}

    async def capture(client, *, attributes=None, **kwargs):
        published.update(attributes or {})

    exporter._publish_sensor_old_format = capture
    assert await exporter._export_linky_card_stats(MagicMock(), StatisticsService(db), db, PDL_ID) == 1
    return tuple(published[key] for key in ("current_year", "current_year_last_year", "last_year"))


async def test_home_assistant_linky_years_follow_saved_period(db_user):
    db, user = db_user
    assert await linky_values(db) == (480, 15, 31)
    await save_period(db, user, CUSTOM)
    assert await linky_values(db) == (384, 12, 124)


@pytest.mark.parametrize("direction", ["consumption", "production"])
async def test_mqtt_year_follows_saved_period(db_user, direction):
    db, user = db_user
    exporter = MQTTExporter.__new__(MQTTExporter)
    exporter.config = {}
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("BASE"), [], None))
    method = getattr(exporter, f"_get_{direction}_stats")
    assert (await method(db, PDL_ID))["this_year_kwh"] == 480
    await save_period(db, user, CUSTOM)
    assert (await method(db, PDL_ID))["this_year_kwh"] == 384


@pytest.mark.parametrize("kind", ["home_assistant", "mqtt"])
async def test_hp_hc_year_follows_saved_period(db_user, kind):
    db, user = db_user
    exporter = ha_exporter() if kind == "home_assistant" else MQTTExporter.__new__(MQTTExporter)
    exporter.config = {}
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("HC_HP"), [(1320, 360)], None))
    baseline = await exporter._get_hp_hc_summary(db, PDL_ID, TODAY)
    assert (baseline["this_year_hp_kwh"], baseline["this_year_hc_kwh"]) == (4, 4)
    await save_period(db, user, CUSTOM)
    current = await exporter._get_hp_hc_summary(db, PDL_ID, TODAY)
    assert (current["this_year_hp_kwh"], current["this_year_hc_kwh"]) == (2, 2)
