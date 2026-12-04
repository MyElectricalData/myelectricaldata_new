"""Export Home Assistant : la veille disponible uniquement en courbe de charge (#238).

La carte Linky choisit le dernier jour présent dans les totaux journaliers. Si la veille
n'a pas de relevé DAILY mais possède une courbe DETAILED, elle doit être incluse grâce
au même repli que get_day_total, sans remplacer un relevé DAILY déjà présent.
"""

from collections.abc import AsyncIterator
from datetime import date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models.client_mode import ConsumptionData, DataGranularity, MaxPowerData
from src.services.exporters import home_assistant
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile
from src.services.statistics import StatisticsService

PDL = "12345678901234"
NOW = datetime(2026, 12, 4, 8, 0)
YESTERDAY = date(2026, 12, 3)
DAY_BEFORE = date(2026, 12, 2)
EMPTY_DAY = date(2026, 12, 1)
NIGHT = [(22 * 60, 6 * 60)]


class FrozenDate(date):
    @classmethod
    def today(cls) -> date:
        return NOW.date()


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
        return NOW


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(home_assistant, "date", FrozenDate)
    monkeypatch.setattr(home_assistant, "datetime", FrozenDatetime)


@pytest.fixture
async def session(tmp_path: Path) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'courbe.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(ConsumptionData.__table__.create)
        await conn.run_sync(MaxPowerData.__table__.create)
    async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as db:
        yield db
    await engine.dispose()


def curve(day: date) -> list[ConsumptionData]:
    """48 créneaux de 30 minutes à 500 W, soit 12 000 Wh."""
    return [
        ConsumptionData(
            usage_point_id=PDL,
            date=day,
            granularity=DataGranularity.DETAILED,
            interval_start=f"{minute // 60:02d}:{minute % 60:02d}",
            value=500,
            raw_data={"p": "PT30M"},
        )
        for minute in range(0, 1440, 30)
    ]


def daily(day: date, value: int) -> ConsumptionData:
    return ConsumptionData(
        usage_point_id=PDL,
        date=day,
        granularity=DataGranularity.DAILY,
        interval_start=None,
        value=value,
        raw_data=None,
    )


async def seed_days(session: AsyncSession) -> None:
    session.add_all([daily(DAY_BEFORE, 10000), *curve(DAY_BEFORE), *curve(YESTERDAY)])
    await session.commit()


async def test_veille_sans_valeur_quotidienne_mais_avec_courbe(session: AsyncSession) -> None:
    await seed_days(session)
    exporter = HomeAssistantExporter({"mqtt_broker": "mqtt.local"})
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("HC_HP"), NIGHT, None))  # type: ignore[method-assign]
    published: dict[str, Any] = {}

    async def capture(client: Any, *, attributes: dict[str, Any] | None = None, **kwargs: Any) -> None:
        published.update(attributes or {})

    exporter._publish_sensor_old_format = capture  # type: ignore[method-assign]
    empty = MagicMock()
    empty.first.return_value = None
    empty.all.return_value = []
    empty.scalar_one_or_none.return_value = None
    db = MagicMock()
    db.execute = AsyncMock(return_value=empty)

    assert await exporter._export_linky_card_stats(MagicMock(), StatisticsService(session), db, PDL) == 1
    assert published["dailyweek"].split(",")[0] == "2026-12-03T00:00:00"
    assert published["daily"][0] == pytest.approx(12.0)
    assert published["yesterday"] == pytest.approx(12.0)
    # Cumuls cohérents avec la veille : lundi 30/11 → 03/12 et 1er → 03/12 = 10 kWh (DAILY) + 12 kWh (courbe)
    assert published["current_week"] == pytest.approx(22.0)
    assert published["current_month"] == pytest.approx(22.0)


async def test_get_daily_totals_range_repli_sur_la_courbe(session: AsyncSession) -> None:
    await seed_days(session)
    totals = await StatisticsService(session).get_daily_totals_range(PDL, EMPTY_DAY, YESTERDAY)
    assert totals == {DAY_BEFORE: 10000, YESTERDAY: 12000}


async def test_valeur_quotidienne_prioritaire_sur_la_courbe(session: AsyncSession) -> None:
    session.add_all([daily(YESTERDAY, 8000), *curve(YESTERDAY)])
    await session.commit()
    stats = StatisticsService(session)

    assert await stats.get_day_total(PDL, YESTERDAY) == 8000
    assert await stats.get_daily_totals_range(PDL, EMPTY_DAY, YESTERDAY) == {YESTERDAY: 8000}


async def test_courbe_incomplete_ignoree_par_les_totaux_de_plage(session: AsyncSession) -> None:
    """Une veille à moitié en courbe ne remplace pas J-2 : la carte publierait un total sous-évalué."""
    session.add_all([daily(DAY_BEFORE, 10000), *curve(YESTERDAY)[:24]])
    await session.commit()
    stats = StatisticsService(session)

    assert await stats.get_daily_totals_range(PDL, EMPTY_DAY, YESTERDAY) == {DAY_BEFORE: 10000}
    assert await stats.get_date_range_total(PDL, EMPTY_DAY, YESTERDAY) == 10000


async def test_creneau_en_double_compte_une_fois(session: AsyncSession) -> None:
    """Même créneau sous deux écritures ("08:00" v5 et "08:00:00" Data Connect) : compté une fois."""
    doublon = ConsumptionData(
        usage_point_id=PDL,
        date=YESTERDAY,
        granularity=DataGranularity.DETAILED,
        interval_start="08:00:00",
        value=500,
        raw_data={"p": "PT30M"},
    )
    session.add_all([*curve(YESTERDAY), doublon])
    await session.commit()
    stats = StatisticsService(session)

    assert await stats.get_daily_totals_range(PDL, EMPTY_DAY, YESTERDAY) == {YESTERDAY: 12000}
    assert await stats.get_day_total(PDL, YESTERDAY) == 12000


async def test_get_date_range_total_compte_la_courbe_des_jours_sans_daily(session: AsyncSession) -> None:
    await seed_days(session)

    assert await StatisticsService(session).get_date_range_total(PDL, EMPTY_DAY, YESTERDAY) == 22000


async def test_courbe_a_23_heures_ignoree_un_jour_ordinaire(session: AsyncSession) -> None:
    """Deux créneaux manquants un jour de 24 h : 23 h de courbe ne font pas un jour complet."""
    session.add_all([daily(DAY_BEFORE, 10000), *curve(YESTERDAY)[:46]])
    await session.commit()
    stats = StatisticsService(session)

    assert await stats.get_daily_totals_range(PDL, EMPTY_DAY, YESTERDAY) == {DAY_BEFORE: 10000}
    assert await stats.get_date_range_total(PDL, EMPTY_DAY, YESTERDAY) == 10000


async def test_jour_de_passage_a_l_heure_d_ete_complet_a_23_heures(session: AsyncSession) -> None:
    """Le 29/03/2026 dure 23 h à Paris : ses 46 créneaux font un jour complet."""
    changement = date(2026, 3, 29)
    session.add_all(curve(changement)[:46])
    await session.commit()

    assert await StatisticsService(session).get_daily_totals_range(PDL, changement, changement) == {changement: 11500}


async def test_pas_deduit_des_horaires_quand_il_n_est_pas_declare(session: AsyncSession) -> None:
    """Courbe au pas de 10 minutes sans pas déclaré : 144 points à 600 W = 14 400 Wh, pas 43 200."""
    points = [
        ConsumptionData(
            usage_point_id=PDL,
            date=YESTERDAY,
            granularity=DataGranularity.DETAILED,
            interval_start=f"{minute // 60:02d}:{minute % 60:02d}",
            value=600,
            raw_data=None,
        )
        for minute in range(0, 1440, 10)
    ]
    session.add_all(points)
    await session.commit()
    stats = StatisticsService(session)

    assert await stats.get_daily_totals_range(PDL, EMPTY_DAY, YESTERDAY) == {YESTERDAY: 14400}
    assert await stats.get_day_total(PDL, YESTERDAY) == 14400


async def test_creneau_en_double_de_valeurs_differentes_prend_toujours_le_meme(session: AsyncSession) -> None:
    """"08:00" et "08:00:00" divergent : le premier dans l'ordre (date, interval_start) l'emporte, comme l'exporteur."""
    doublon = ConsumptionData(
        usage_point_id=PDL,
        date=YESTERDAY,
        granularity=DataGranularity.DETAILED,
        interval_start="08:00:00",
        value=9000,
        raw_data={"p": "PT30M"},
    )
    session.add_all([doublon, *curve(YESTERDAY)])
    await session.commit()

    assert await StatisticsService(session).get_daily_totals_range(PDL, EMPTY_DAY, YESTERDAY) == {YESTERDAY: 12000}
