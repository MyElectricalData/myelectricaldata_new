"""Exporteur VictoriaMetrics : `this_year` (stats et couleurs Tempo) suit la période d'analyse (MED-177).

Suite de MED-38 (HA et MQTT). Les tests passent par `run_full_export`, seul point d'entrée stable : ils
voient donc aussi la lecture de la préférence (une fois par PDL) et le format de ligne réellement envoyé.

Règles prouvées :
- préférence NULL (ou « calendar ») : lignes identiques à l'année civile d'avant, octet pour octet
  (gabarit GOLDEN_NULL), et un jour J-1 présent en DETAILED seul n'entre PAS dans `this_year` (aucun
  repli courbe #238 : ce serait un autre chiffre que celui que les tableaux Grafana existants lisent) ;
- préférence enregistrée : `electricity_stats{period="this_year"}` (conso, prod) et
  `electricity_tempo{period="this_year"}` somment la fenêtre « début de période .. aujourd'hui », y compris
  à cheval sur le 1er janvier ;
- tout le reste est inchangé : `tempo_days` (saison Tempo réglementaire 01/09), `this_month`, `this_week`,
  `electricity_linear`, nombre de lignes et jeu de tags (une nouvelle série doublerait les `sum by`) ;
- PDL production seule (#234, MED-173) : stats de production seulement, aucune ligne Tempo de conso.
"""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import User
from src.models.client_mode import ConsumptionData, DataGranularity, MaxPowerData, ProductionData
from src.models.energy_provider import EnergyOffer
from src.models.pdl import PDL
from src.models.tempo_day import TempoColor, TempoDay
from src.services import statistics
from src.services.exporters import victoriametrics
from src.services.exporters.victoriametrics import VictoriaMetricsExporter

PDL_ID = "12345678901234"
PDL_PROD = "98765432109876"
TODAY = date(2026, 12, 4)

# Fixture de MED-38 : une valeur par jour, chaque jour dans une fenêtre différente. Couleur Tempo ajoutée.
B, W, R = TempoColor.BLUE, TempoColor.WHITE, TempoColor.RED
DAILY = {
    date(2025, 1, 1): (1000, B),
    date(2025, 10, 12): (2000, B),
    date(2025, 10, 13): (4000, W),
    date(2025, 12, 3): (8000, R),
    date(2025, 12, 4): (16000, B),
    date(2026, 1, 1): (32000, W),
    date(2026, 10, 12): (64000, R),
    date(2026, 10, 13): (128000, B),
    date(2026, 12, 3): (256000, W),
}
YESTERDAY = date(2026, 12, 3)

CUSTOM = {"preset": "custom", "custom_date": {"day": 13, "month": 10}}
TEMPO = {"preset": "tempo"}
ROLLING = {"preset": "rolling"}
CALENDAR = {"preset": "calendar"}

# (conso = prod en Wh, {couleur: Wh}) attendus par préférence, TODAY = 2026-12-04, DAILY seul.
EXPECTED = {
    "null": (480000, {"BLUE": 128000, "WHITE": 288000, "RED": 64000}),
    "calendar": (480000, {"BLUE": 128000, "WHITE": 288000, "RED": 64000}),
    # 13/10/2026 .. : 128000 + 256000
    "custom": (384000, {"BLUE": 128000, "WHITE": 256000, "RED": 0}),
    # 01/09/2026 .. : + le 12/10 (rouge)
    "tempo": (448000, {"BLUE": 128000, "WHITE": 256000, "RED": 64000}),
    # 04/12/2025 .. : à cheval sur le 1er janvier, le 04/12/2025 (bleu) compte, le 03/12/2025 non
    "rolling": (496000, {"BLUE": 144000, "WHITE": 288000, "RED": 64000}),
}
PERIODS = {"null": None, "calendar": CALENDAR, "custom": CUSTOM, "tempo": TEMPO, "rolling": ROLLING}
WITH_PREFERENCE = ["custom", "tempo", "rolling"]

# Lignes de l'année civile d'avant MED-177, sans horodatage, sur le jeu ci-dessus (NULL).
GOLDEN_NULL = [
    f"electricity_stats,direction=consumption,period=this_year,usage_point_id={PDL_ID} value_wh=480000i,value_kwh=480.0",
    f"electricity_stats,direction=production,period=this_year,usage_point_id={PDL_ID} value_wh=480000i,value_kwh=480.0",
    f"electricity_tempo,color=BLUE,period=this_year,usage_point_id={PDL_ID} value_wh=128000i,value_kwh=128.0",
    f"electricity_tempo,color=WHITE,period=this_year,usage_point_id={PDL_ID} value_wh=288000i,value_kwh=288.0",
    f"electricity_tempo,color=RED,period=this_year,usage_point_id={PDL_ID} value_wh=64000i,value_kwh=64.0",
]


class FrozenDate(date):
    @classmethod
    def today(cls):
        return TODAY


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(victoriametrics, "date", FrozenDate)
    monkeypatch.setattr(statistics, "date", FrozenDate)


async def seed(db, curve_only_yesterday: bool) -> User:
    user = User(email="local@example.test", hashed_password="x", client_id="local", client_secret="x")
    db.add(user)
    await db.flush()
    db.add(PDL(usage_point_id=PDL_ID, user_id=user.id, has_production=True))
    db.add(PDL(usage_point_id=PDL_PROD, user_id=user.id, has_consumption=False, has_production=True))
    for model in (ConsumptionData, ProductionData):
        for usage_point in (PDL_ID, PDL_PROD):
            if model is ConsumptionData and usage_point == PDL_PROD:
                continue
            for day, (value, _) in DAILY.items():
                if curve_only_yesterday and day == YESTERDAY:
                    continue  # J-1 : seule la courbe est arrivée
                db.add(model(usage_point_id=usage_point, date=day, granularity=DataGranularity.DAILY, value=value))
    if curve_only_yesterday:
        # Courbe COMPLÈTE de J-1 (48 créneaux de 30 min à 1000 W = 24000 Wh) : un repli courbe la compterait.
        for model in (ConsumptionData, ProductionData):
            for index in range(48):
                hour, minute = divmod(index * 30, 60)
                db.add(model(usage_point_id=PDL_ID, date=YESTERDAY, granularity=DataGranularity.DETAILED,
                             interval_start=f"{hour:02d}:{minute:02d}", value=1000, raw_data={"p": "PT30M"}))
    for day, (_, color) in DAILY.items():
        db.add(TempoDay(id=day.isoformat(), date=datetime(day.year, day.month, day.day, tzinfo=UTC), color=color))
    await db.commit()
    return user


async def make_db(curve_only_yesterday: bool) -> AsyncIterator:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for table in (User.__table__, PDL.__table__, EnergyOffer.__table__, TempoDay.__table__,
                      ConsumptionData.__table__, ProductionData.__table__, MaxPowerData.__table__):
            await conn.run_sync(table.create)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        user = await seed(db, curve_only_yesterday)
        yield db, user, engine
    await engine.dispose()


@pytest.fixture
async def db_user() -> AsyncIterator:
    async for item in make_db(curve_only_yesterday=False):
        yield item


@pytest.fixture
async def db_user_curve_only() -> AsyncIterator:
    async for item in make_db(curve_only_yesterday=True):
        yield item


async def save_period(db, user, period):
    user.analysis_period = period
    await db.commit()


async def export(db, pdls=(PDL_ID,)) -> list[str]:
    """Lignes envoyées par run_full_export, sans horodatage final (varie à chaque appel)."""
    exporter = VictoriaMetricsExporter({"url": "http://vm.local:8428", "export_ecowatt": False})
    sent: list[str] = []

    async def capture(lines):
        sent.extend(lines)

    exporter._send_lines = capture
    results = await exporter.run_full_export(db, list(pdls))
    assert results["errors"] == []
    return [line.rsplit(" ", 1)[0] for line in sent]


def this_year(lines, measurement, pdl=PDL_ID) -> dict[str, int]:
    """{direction ou couleur: Wh} des lignes `period=this_year` d'une mesure pour un PDL."""
    values = {}
    for line in lines:
        head, fields = line.split(" ", 1)
        name, *tags = head.split(",")
        tag = dict(item.split("=", 1) for item in tags)
        if name == measurement and tag.get("period") == "this_year" and tag["usage_point_id"] == pdl:
            values[tag.get("direction") or tag["color"]] = int(fields.split(",")[0].removeprefix("value_wh=").rstrip("i"))
    return values


def tag_sets(lines) -> list[tuple[str, ...]]:
    """Jeux de noms de tags distincts des lignes : une série à tag nouveau doublerait les `sum by`."""
    return sorted({tuple(sorted(tag.split("=")[0] for tag in line.split(" ", 1)[0].split(",")[1:])) for line in lines})


def without_this_year(lines) -> list[str]:
    return sorted(line for line in lines if "period=this_year" not in line)


async def test_null_preference_keeps_calendar_year_lines_byte_for_byte(db_user):
    db, _, _ = db_user
    lines = await export(db)
    this_year_lines = [line for line in lines if "period=this_year" in line]
    assert this_year_lines == GOLDEN_NULL


@pytest.mark.parametrize("name", ["null", "calendar", "custom", "tempo", "rolling"])
async def test_this_year_series_follow_the_saved_period(db_user, name):
    db, user, _ = db_user
    await save_period(db, user, PERIODS[name])
    lines = await export(db)
    wh, colors = EXPECTED[name]
    assert this_year(lines, "electricity_stats") == {"consumption": wh, "production": wh}
    assert this_year(lines, "electricity_tempo") == colors


@pytest.mark.parametrize("name", WITH_PREFERENCE)
async def test_everything_but_this_year_is_unchanged_by_a_preference(db_user, name):
    """this_month, this_week, linear, tempo_days (saison 01/09), tempo_color, données brutes : mêmes lignes
    qu'à préférence NULL, même nombre de lignes, même jeu de tags (aucune série nouvelle)."""
    db, user, _ = db_user
    baseline = await export(db)
    await save_period(db, user, PERIODS[name])
    current = await export(db)
    assert without_this_year(current) == without_this_year(baseline)
    assert len(current) == len(baseline)
    assert tag_sets(current) == tag_sets(baseline)
    assert any(line.startswith("tempo_days,") for line in current)  # le témoin voit bien la saison Tempo


async def test_null_preference_ignores_a_curve_only_yesterday(db_user_curve_only):
    """J-1 en DETAILED seul : `this_year` reste la somme DAILY de l'année civile (aucun repli courbe)."""
    db, _, _ = db_user_curve_only
    lines = await export(db)
    assert this_year(lines, "electricity_stats") == {"consumption": 224000, "production": 224000}
    assert this_year(lines, "electricity_tempo") == {"BLUE": 128000, "WHITE": 32000, "RED": 64000}


@pytest.mark.parametrize("name", WITH_PREFERENCE)
async def test_preference_ignores_a_curve_only_yesterday(db_user_curve_only, name):
    """Avec préférence, même règle : somme DAILY seule, la courbe de J-1 (24000 Wh) n'y entre pas."""
    db, user, _ = db_user_curve_only
    await save_period(db, user, PERIODS[name])
    lines = await export(db)
    wh, colors = EXPECTED[name]
    yesterday_wh = DAILY[YESTERDAY][0]
    assert this_year(lines, "electricity_stats") == {"consumption": wh - yesterday_wh, "production": wh - yesterday_wh}
    expected_colors = dict(colors)
    expected_colors["WHITE"] -= yesterday_wh
    assert this_year(lines, "electricity_tempo") == expected_colors


async def test_production_only_pdl_follows_the_period_without_consumption_lines(db_user):
    db, user, _ = db_user
    await save_period(db, user, CUSTOM)
    lines = await export(db, (PDL_PROD,))
    assert this_year(lines, "electricity_stats", PDL_PROD) == {"production": 384000}
    assert not [line for line in lines if "direction=consumption" in line or line.startswith("electricity_tempo,")]


async def test_preference_is_read_once_per_pdl(db_user):
    db, user, engine = db_user
    await save_period(db, user, CUSTOM)
    reads = []
    event.listen(engine.sync_engine, "before_cursor_execute",
                 lambda conn, cursor, statement, *args: reads.append(statement) if "analysis_period" in statement else None)
    lines = await export(db, (PDL_ID, PDL_PROD))
    assert len(reads) == 2
    assert this_year(lines, "electricity_stats", PDL_ID) == {"consumption": 384000, "production": 384000}
    assert this_year(lines, "electricity_stats", PDL_PROD) == {"production": 384000}
