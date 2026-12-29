"""Champs de la mesure tempo_days publiée par VictoriaMetrics et InfluxDB."""

from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models.tempo_day import TempoColor, TempoDay
from src.services.exporters import victoriametrics


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(TempoDay.__table__.create)
    async with async_sessionmaker(engine)() as session:
        yield session
    await engine.dispose()


@pytest.mark.parametrize(
    ("today", "color", "total", "remaining", "quota"),
    [
        pytest.param(date(2026, 10, 5), TempoColor.WHITE, 1, 41, 43, id="demain-deja-annonce"),
        pytest.param(date(2027, 10, 5), TempoColor.BLUE, 1, 299, 301, id="saison-bissextile"),
        pytest.param(date(2027, 8, 31), TempoColor.WHITE, 1, 42, 43, id="fin-de-saison"),
    ],
)
async def test_tempo_days(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, today: date, color: TempoColor,
    total: int, remaining: int, quota: int,
) -> None:
    class FrozenDate(date):
        @classmethod
        def today(cls) -> date:
            return today

    monkeypatch.setattr(victoriametrics, "date", FrozenDate)
    for day in (today, today + timedelta(days=1)):
        db.add(TempoDay(id=day.isoformat(), date=datetime.combine(day, datetime.min.time()), color=color))
    await db.commit()

    exporter = victoriametrics.VictoriaMetricsExporter({"url": "http://localhost:8428"})
    lines = await exporter._build_tempo_global_lines(db, now_ns=123)
    [fields] = [line.split()[1] for line in lines if line.startswith(f"tempo_days,color={color.value} ")]
    values = dict(field.split("=") for field in fields.split(","))
    assert values["total"] == f"{total}i"
    assert values["quota"] == f"{quota}i"
    assert values["remaining"] == f"{remaining}i"
