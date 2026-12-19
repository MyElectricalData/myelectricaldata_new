"""Puissance maximale et heure publiées par la carte Linky pour chaque jour (MED-261)."""

from collections.abc import AsyncIterator, Sequence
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
NOW = datetime(2026, 10, 28, 8, 0)
TODAY = NOW.date()
YESTERDAY = date(2026, 10, 27)
DAY_BEFORE = date(2026, 10, 26)


class FrozenDate(date):
    @classmethod
    def today(cls) -> date:
        return TODAY


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None) -> datetime:  # type: ignore[override]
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


def curve(day: date = YESTERDAY, peak_time: str = "13:00", peak_watts: int = 1920) -> list[ConsumptionData]:
    """Construit une journée à 500 W avec une pointe sur un seul créneau de 30 minutes."""
    records = []
    for minute in range(0, 1440, 30):
        start = f"{minute // 60:02d}:{minute % 60:02d}"
        is_peak = start == peak_time[:5]
        records.append(
            ConsumptionData(
                usage_point_id=PDL,
                date=day,
                granularity=DataGranularity.DETAILED,
                interval_start=peak_time if is_peak else start,
                value=peak_watts if is_peak else 500,
                raw_data={"p": "PT30M"},
            )
        )
    return records


def pma(time: str | None = "18:42", value: int = 3320) -> MaxPowerData:
    return MaxPowerData(usage_point_id=PDL, date=YESTERDAY, interval_start=time, value=value)


async def export_mp(
    session: AsyncSession,
    records: Sequence[ConsumptionData | MaxPowerData],
    subscribed_kva: int = 6,
) -> dict[date, tuple[str, str, str]]:
    """Exporte les relevés et lit le triplet de chaque jour à son index dans dailyweek."""
    session.add_all(records)
    days = {row.date for row in records}
    for day in days:
        session.add(
            ConsumptionData(
                usage_point_id=PDL,
                date=day,
                granularity=DataGranularity.DAILY,
                interval_start=None,
                value=12000,
            )
        )
    await session.commit()

    exporter = HomeAssistantExporter({"mqtt_broker": "mqtt.local"})
    exporter._get_pdl_contract_info = AsyncMock(  # type: ignore[method-assign]
        return_value=(TariffProfile("BASE"), [], subscribed_kva)
    )
    published: dict[str, Any] = {}

    async def capture(client: Any, *, attributes: dict[str, Any] | None = None, **kwargs: Any) -> None:
        published.update(attributes or {})

    exporter._publish_sensor_old_format = capture  # type: ignore[method-assign]

    # Requêtes propres à l'export (offre, PDL, Tempo) : aucune ligne, la config d'export fait foi
    empty = MagicMock()
    empty.first.return_value = None
    empty.all.return_value = []
    empty.scalar_one_or_none.return_value = None
    db = MagicMock()
    db.execute = AsyncMock(return_value=empty)

    assert await exporter._export_linky_card_stats(MagicMock(), StatisticsService(session), db, PDL) == 1

    dates = published["dailyweek"].split(",")
    mp = published["dailyweek_MP"].split(",")
    time = published["dailyweek_MP_time"].split(",")
    over = published["dailyweek_MP_over"].split(",")
    result = {}
    for day in days:
        index = dates.index(f"{day.isoformat()}T00:00:00")
        result[day] = (mp[index], time[index], over[index])
    return result


async def test_pma_prioritaire_sur_la_courbe(session: AsyncSession) -> None:
    """La carte publie la PMA et son heure pour le relevé de l'issue #285."""
    result = await export_mp(session, [*curve(), pma()])

    assert result[YESTERDAY] == ("3.32", "2026-10-27T18:42:00", "false")


async def test_pma_sans_courbe(session: AsyncSession) -> None:
    """La PMA reste disponible pour un PDL sans courbe souscrite (#211)."""
    result = await export_mp(session, [pma()])

    assert result[YESTERDAY] == ("3.32", "2026-10-27T18:42:00", "false")


async def test_repli_sur_courbe_sans_pma(session: AsyncSession) -> None:
    result = await export_mp(session, curve())

    assert result[YESTERDAY] == ("1.92", "2026-10-27T13:00:00", "false")


async def test_repli_sur_creneau_avec_secondes(session: AsyncSession) -> None:
    result = await export_mp(session, curve(peak_time="13:00:00"))

    assert result[YESTERDAY] == ("1.92", "2026-10-27T13:00:00", "false")


async def test_depassement_selon_la_pma(session: AsyncSession) -> None:
    result = await export_mp(session, [*curve(), pma()], subscribed_kva=3)

    assert result[YESTERDAY] == ("3.32", "2026-10-27T18:42:00", "true")


async def test_pas_de_depassement_selon_la_pma(session: AsyncSession) -> None:
    result = await export_mp(session, [*curve(peak_time="19:00", peak_watts=7000), pma()])

    assert result[YESTERDAY] == ("3.32", "2026-10-27T18:42:00", "false")


async def test_pma_sans_heure(session: AsyncSession) -> None:
    result = await export_mp(session, [*curve(), pma(time=None)])

    assert result[YESTERDAY] == ("3.32", "-1", "false")


async def test_repli_uniquement_les_jours_sans_pma(session: AsyncSession) -> None:
    result = await export_mp(session, [*curve(DAY_BEFORE), *curve(YESTERDAY), pma()])

    assert result[DAY_BEFORE] == ("1.92", "2026-10-26T13:00:00", "false")
    assert result[YESTERDAY] == ("3.32", "2026-10-27T18:42:00", "false")


async def test_petit_depassement_non_masque_par_l_arrondi(session: AsyncSession) -> None:
    """6 001 VA sur 6 kVA est un dépassement, même si la PMA s'affiche arrondie à 6.0 kVA."""
    result = await export_mp(session, [pma(value=6001)], subscribed_kva=6)

    assert result[YESTERDAY] == ("6.0", "2026-10-27T18:42:00", "true")


async def test_pma_pile_a_la_puissance_souscrite(session: AsyncSession) -> None:
    result = await export_mp(session, [pma(value=6000)], subscribed_kva=6)

    assert result[YESTERDAY] == ("6.0", "2026-10-27T18:42:00", "false")


async def test_heure_de_pma_hors_plage(session: AsyncSession) -> None:
    """Une heure illisible (25:61) ne produit pas d'horodatage invalide : PMA gardée, heure à -1."""
    result = await export_mp(session, [pma(time="25:61")])

    assert result[YESTERDAY] == ("3.32", "-1", "false")
