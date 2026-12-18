"""Exporteur VictoriaMetrics : repli courbe #238 sur les agrégats de période (MED-197, suite de MED-177).

Enedis livre souvent la courbe de J-1 avant son relevé quotidien : Home Assistant compte déjà ce jour
(get_date_range_total), l'exporteur VM le comptait un jour plus tard. Règles prouvées par run_full_export :
- un jour SANS relevé DAILY mais à courbe complète compte son total de courbe dans
  `electricity_stats{period=this_year|this_month|this_week}` (conso et prod) et
  `electricity_tempo{period=this_year|this_month}`, avec ou sans période d'analyse enregistrée ;
- Tempo : le jour pris sur la courbe compte pour la couleur de sa DATE CIVILE (pas de découpage 6 h-6 h,
  MED-195) : J-1 est blanc entre une veille rouge et un jour bleu, les 24000 Wh vont tous au blanc ;
- une courbe partielle n'entre pas ; un jour qui a un DAILY garde le DAILY (aucun double compte) ;
  un créneau écrit "08:00" et "08:00:00" n'est compté qu'une fois ;
- PDL production seule (#234) : stats de production avec repli, aucune ligne de conso ni Tempo ;
- les helpers partagés (get_year_total, get_month_total, get_week_total, get_tempo_range_totals par défaut,
  get_all_annual_stats du MQTT) restent DAILY seul ; nombre de lignes et jeux de tags inchangés.
"""
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import User
from src.models.client_mode import ConsumptionData, ContractData, DataGranularity, MaxPowerData, ProductionData
from src.models.energy_provider import EnergyOffer
from src.models.pdl import PDL
from src.models.tempo_day import TempoColor, TempoDay
from src.services import statistics
from src.services.exporters import victoriametrics
from src.services.exporters.victoriametrics import VictoriaMetricsExporter
from src.services.statistics import StatisticsService

PDL_ID = "12345678901234"
TODAY = date(2026, 12, 4)
YESTERDAY = date(2026, 12, 3)
CUSTOM = {"preset": "custom", "custom_date": {"day": 13, "month": 10}}


class FrozenDate(date):
    @classmethod
    def today(cls):
        return TODAY


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 4, 12, tzinfo=tz)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(victoriametrics, "date", FrozenDate)
    monkeypatch.setattr(victoriametrics, "datetime", FrozenDateTime)
    monkeypatch.setattr(statistics, "date", FrozenDate)


@pytest.fixture
async def db_user() -> AsyncIterator:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for table in (User.__table__, PDL.__table__, EnergyOffer.__table__, ContractData.__table__, TempoDay.__table__,
                      ConsumptionData.__table__, ProductionData.__table__, MaxPowerData.__table__):
            await conn.run_sync(table.create)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        user = User(email="local@example.test", hashed_password="x", client_id="local", client_secret="x")
        db.add(user)
        await db.flush()
        pdl = PDL(usage_point_id=PDL_ID, user_id=user.id, has_production=True)
        db.add(pdl)
        # Année : 8000 + 4000 + 1000 + 2000 = 15000 Wh ; mois : 2000 Wh ; semaine : 3000 Wh.
        daily = [(date(2026, 1, 1), 8000, TempoColor.RED),
                 (date(2026, 10, 13), 4000, TempoColor.BLUE),
                 (date(2026, 11, 30), 1000, TempoColor.BLUE),
                 (date(2026, 12, 2), 2000, TempoColor.RED)]
        for day, value, color in daily:
            for model in (ConsumptionData, ProductionData):
                db.add(model(usage_point_id=PDL_ID, date=day, granularity=DataGranularity.DAILY, value=value))
            db.add(TempoDay(id=day.isoformat(), date=datetime(day.year, day.month, day.day, tzinfo=UTC), color=color))
        # J-1 blanc, veille rouge et aujourd'hui bleu : même les créneaux avant 6 h sont blancs.
        for day, color in [(YESTERDAY, TempoColor.WHITE), (TODAY, TempoColor.BLUE)]:
            db.add(TempoDay(id=day.isoformat(), date=datetime(day.year, day.month, day.day, tzinfo=UTC), color=color))
        await db.commit()
        yield db, user, pdl
    await engine.dispose()


async def add_curve(db, slots=48, duplicate=False, daily=None, production_only=False):
    for model in ((ProductionData,) if production_only else (ConsumptionData, ProductionData)):
        if daily is not None:
            db.add(model(usage_point_id=PDL_ID, date=YESTERDAY, granularity=DataGranularity.DAILY, value=daily))
        for index in range(slots):
            hour, minute = divmod(index * 30, 60)
            db.add(model(usage_point_id=PDL_ID, date=YESTERDAY, granularity=DataGranularity.DETAILED,
                         interval_start=f"{hour:02d}:{minute:02d}", value=1000, raw_data={"p": "PT30M"}))
        if duplicate:
            db.add(model(usage_point_id=PDL_ID, date=YESTERDAY, granularity=DataGranularity.DETAILED,
                         interval_start="08:00:00", value=9000, raw_data={"p": "PT30M"}))
    await db.commit()


async def export(db):
    exporter = VictoriaMetricsExporter({"url": "http://vm.local:8428", "export_ecowatt": False})
    lines = []

    async def capture(batch):
        lines.extend(batch)

    exporter._send_lines = capture
    results = await exporter.run_full_export(db, [PDL_ID])
    assert results["errors"] == []
    return [line.rsplit(" ", 1)[0] for line in lines]


def series(lines, measurement, period):
    values = {}
    for line in lines:
        head, fields = line.split(" ", 1)
        name, *tags = head.split(",")
        tag = dict(item.split("=", 1) for item in tags)
        if name == measurement and tag.get("period") == period:
            values[tag.get("direction") or tag["color"]] = int(fields.split(",")[0].removeprefix("value_wh=").rstrip("i"))
    return values


# 48 × 1000 W × 30 / 60 = 24000 Wh, attribués au blanc du 3 décembre.
FULL = [
    ("electricity_stats", "this_year", {"consumption": 39000, "production": 39000}),
    ("electricity_stats", "this_month", {"consumption": 26000, "production": 26000}),
    ("electricity_stats", "this_week", {"consumption": 27000, "production": 27000}),
    ("electricity_tempo", "this_year", {"BLUE": 5000, "WHITE": 24000, "RED": 10000}),
    ("electricity_tempo", "this_month", {"BLUE": 0, "WHITE": 24000, "RED": 2000}),
]
BASE = [
    ("electricity_stats", "this_year", {"consumption": 15000, "production": 15000}),
    ("electricity_stats", "this_month", {"consumption": 2000, "production": 2000}),
    ("electricity_stats", "this_week", {"consumption": 3000, "production": 3000}),
    ("electricity_tempo", "this_year", {"BLUE": 5000, "WHITE": 0, "RED": 10000}),
    ("electricity_tempo", "this_month", {"BLUE": 0, "WHITE": 0, "RED": 2000}),
]
# DAILY de J-1 : 7000 Wh remplacent les 24000 Wh de la courbe.
DAILY_AND_CURVE = [
    ("electricity_stats", "this_year", {"consumption": 22000, "production": 22000}),
    ("electricity_stats", "this_month", {"consumption": 9000, "production": 9000}),
    ("electricity_stats", "this_week", {"consumption": 10000, "production": 10000}),
    ("electricity_tempo", "this_year", {"BLUE": 5000, "WHITE": 7000, "RED": 10000}),
    ("electricity_tempo", "this_month", {"BLUE": 0, "WHITE": 7000, "RED": 2000}),
]


@pytest.mark.parametrize("measurement,period,expected", FULL)
async def test_complete_curve_is_counted(db_user, measurement, period, expected):
    db, _, _ = db_user
    await add_curve(db)
    assert series(await export(db), measurement, period) == expected


@pytest.mark.parametrize("measurement,period,expected", BASE)
async def test_partial_curve_is_excluded(db_user, measurement, period, expected):
    db, _, _ = db_user
    await add_curve(db, slots=40)
    assert series(await export(db), measurement, period) == expected


@pytest.mark.parametrize("measurement,period,expected", DAILY_AND_CURVE)
async def test_daily_takes_precedence_over_curve(db_user, measurement, period, expected):
    db, _, _ = db_user
    await add_curve(db, daily=7000)
    assert series(await export(db), measurement, period) == expected


@pytest.mark.parametrize("measurement,period,expected", FULL)
async def test_duplicate_slot_is_counted_once(db_user, measurement, period, expected):
    db, _, _ = db_user
    await add_curve(db, duplicate=True)
    assert series(await export(db), measurement, period) == expected


@pytest.mark.parametrize("measurement,expected", [
    # Depuis le 13 octobre : 4000 + 1000 + 2000 + 24000 = 31000 Wh.
    ("electricity_stats", {"consumption": 31000, "production": 31000}),
    ("electricity_tempo", {"BLUE": 5000, "WHITE": 24000, "RED": 2000}),
])
async def test_custom_period_counts_curve(db_user, measurement, expected):
    db, user, _ = db_user
    user.analysis_period = CUSTOM
    await add_curve(db)
    assert series(await export(db), measurement, "this_year") == expected


async def test_shared_helpers_remain_daily_only_and_export_schema_is_stable(db_user):
    db, _, _ = db_user
    await add_curve(db)
    stats = StatisticsService(db)
    for direction in ("consumption", "production"):
        assert await stats.get_year_total(PDL_ID, 2026, direction) == 15000
        assert await stats.get_month_total(PDL_ID, 2026, 12, direction) == 2000
        assert await stats.get_week_total(PDL_ID, 2026, TODAY.isocalendar().week, direction) == 3000
        assert await stats.get_tempo_range_totals(PDL_ID, date(2026, 1, 1), TODAY, direction) == {
            "BLUE": 5000, "WHITE": 0, "RED": 10000}
        annual = await stats.get_all_annual_stats(PDL_ID, direction)
        assert [annual[key]["Wh"] for key in ("thisYear", "thisMonth", "thisWeek")] == [15000, 2000, 3000]
    lines = await export(db)
    # 129 depuis MED-233 : premier passage sans état = tout l'historique brut (01/01 et 13/10 en plus, 2 sens)
    assert len(lines) == 129
    tags = {tuple(sorted(tag.split("=")[0] for tag in line.split(" ", 1)[0].split(",")[1:])) for line in lines}
    assert tags == {("day",), ("color",), ("direction", "offset", "usage_point_id"),
                    ("direction", "period", "usage_point_id"), ("color", "period", "usage_point_id"),
                    ("granularity", "usage_point_id")}


@pytest.mark.parametrize("period,expected", [("this_year", 39000), ("this_month", 26000), ("this_week", 27000)])
async def test_production_only_counts_curve_without_consumption_or_tempo(db_user, period, expected):
    db, _, pdl = db_user
    pdl.has_consumption = False
    await add_curve(db, production_only=True)
    lines = await export(db)
    assert not [line for line in lines if "direction=consumption" in line or line.startswith("electricity_tempo,")
                or line.startswith("electricity_consumption,")]
    assert series(lines, "electricity_stats", period) == {"production": expected}
