"""Régression #263 / MED-194 : éviter les écritures Tempo inutiles et le verrou SQLite.

La synchronisation du calendrier complet ne doit pas bloquer un autre écrivain
pendant la lecture et la comparaison des jours reçus de la passerelle.
"""

import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from src.config.sqlite import apply_sqlite_pragmas
from src.models.base import Base
from src.models.refresh_tracker import RefreshTracker
from src.models.tempo_day import TempoColor, TempoDay
from src.services.sync import SyncService

DAY_COUNT = 4016
START = datetime(2015, 9, 1, tzinfo=UTC)
COLORS = (TempoColor.BLUE, TempoColor.WHITE, TempoColor.RED)


@pytest.fixture
async def database(tmp_path: Path) -> AsyncIterator[tuple[AsyncEngine, AsyncSession, Path]]:
    path = tmp_path / "tempo.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    event.listen(engine.sync_engine, "connect", apply_sqlite_pragmas)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(sync_conn, tables=[TempoDay.__table__, RefreshTracker.__table__])
        )
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(RefreshTracker(cache_type="zen_flex_client"))
        await session.commit()
        yield engine, session, path
    await engine.dispose()


@pytest.fixture
def calendar() -> list[dict[str, str]]:
    days = []
    for index in range(DAY_COUNT):
        day = START + timedelta(days=index)
        rte_updated = day - timedelta(days=1) + timedelta(hours=10, minutes=40)
        days.append(
            {
                "date": day.date().isoformat(),
                "color": COLORS[index % len(COLORS)].value,
                "updated_at": rte_updated.isoformat(),
                "rte_updated_date": rte_updated.isoformat(),
            }
        )
    return days


async def seed_days(session: AsyncSession, calendar: list[dict[str, str]]) -> None:
    session.add_all(
        [
            TempoDay(
                id=day["date"],
                date=datetime.fromisoformat(day["date"]).replace(tzinfo=UTC),
                color=TempoColor(day["color"]),
                rte_updated_date=datetime.fromisoformat(day["rte_updated_date"]),
            )
            for day in calendar
        ]
    )
    await session.commit()


def make_service(session: AsyncSession, calendar: list[dict[str, str]]) -> SyncService:
    service = SyncService.__new__(SyncService)
    service.db = session
    service.adapter = MagicMock()
    service.adapter.get_tempo_calendar = AsyncMock(return_value={"success": True, "data": calendar})
    return service


def count_tempo_updates(engine: AsyncEngine) -> list[int]:
    count = [0]

    def before_cursor_execute(
        _conn: Any, _cursor: Any, statement: str, parameters: Any, _context: Any, executemany: bool
    ) -> None:
        if statement.lstrip().upper().startswith("UPDATE TEMPO_DAYS"):
            count[0] += len(parameters) if executemany else 1

    event.listen(engine.sync_engine, "before_cursor_execute", before_cursor_execute)
    return count


async def test_calendrier_identique_sans_ecriture(
    database: tuple[AsyncEngine, AsyncSession, Path], calendar: list[dict[str, str]]
) -> None:
    engine, session, _ = database
    await seed_days(session, calendar)
    before = (await session.get(TempoDay, calendar[0]["date"])).updated_at
    updates = count_tempo_updates(engine)

    result = await make_service(session, calendar).sync_tempo()

    assert result["errors"] == []
    assert result["created"] == 0
    assert result["updated"] == 0
    assert result.get("unchanged") == DAY_COUNT
    assert updates[0] == 0
    async with async_sessionmaker(engine, expire_on_commit=False)() as check:
        assert (await check.get(TempoDay, calendar[0]["date"])).updated_at == before


async def test_seule_la_couleur_modifiee_est_ecrite(
    database: tuple[AsyncEngine, AsyncSession, Path], calendar: list[dict[str, str]]
) -> None:
    engine, session, _ = database
    await seed_days(session, calendar)
    calendar[0]["color"] = "RED"
    updates = count_tempo_updates(engine)

    result = await make_service(session, calendar).sync_tempo()

    assert result["errors"] == []
    assert updates[0] == 1
    assert result["updated"] == 1
    async with async_sessionmaker(engine, expire_on_commit=False)() as check:
        assert (await check.get(TempoDay, calendar[0]["date"])).color == TempoColor.RED


async def test_date_rte_modifiee_est_ecrite(
    database: tuple[AsyncEngine, AsyncSession, Path], calendar: list[dict[str, str]]
) -> None:
    engine, session, _ = database
    await seed_days(session, calendar)
    changed = datetime.fromisoformat(calendar[0]["rte_updated_date"]) + timedelta(hours=1)
    calendar[0]["rte_updated_date"] = changed.isoformat()
    updates = count_tempo_updates(engine)

    result = await make_service(session, calendar).sync_tempo()

    assert result["errors"] == []
    assert result["updated"] == 1
    assert updates[0] == 1
    async with async_sessionmaker(engine, expire_on_commit=False)() as check:
        assert (await check.get(TempoDay, calendar[0]["date"])).rte_updated_date == changed


async def test_meme_instant_rte_avec_autre_fuseau_est_inchange(
    database: tuple[AsyncEngine, AsyncSession, Path], calendar: list[dict[str, str]]
) -> None:
    engine, session, _ = database
    await seed_days(session, calendar)
    instant = datetime.fromisoformat(calendar[0]["rte_updated_date"])
    calendar[0]["rte_updated_date"] = instant.astimezone(timezone(timedelta(hours=1))).isoformat()
    updates = count_tempo_updates(engine)

    result = await make_service(session, calendar).sync_tempo()

    assert result["errors"] == []
    assert result["updated"] == 0
    assert result.get("unchanged") == DAY_COUNT
    assert updates[0] == 0


async def test_table_vide_cree_tous_les_jours(
    database: tuple[AsyncEngine, AsyncSession, Path], calendar: list[dict[str, str]]
) -> None:
    engine, session, _ = database
    updates = count_tempo_updates(engine)
    result = await make_service(session, calendar).sync_tempo()

    assert result["errors"] == []
    assert result["created"] == DAY_COUNT
    assert updates[0] == 0
    async with async_sessionmaker(engine, expire_on_commit=False)() as check:
        assert await check.scalar(select(func.count()).select_from(TempoDay)) == DAY_COUNT


@pytest.mark.parametrize("existing_days", [True, False], ids=["calendrier-identique", "table-vide"])
async def test_synchronisation_ne_verrouille_pas_autre_ecrivain(
    database: tuple[AsyncEngine, AsyncSession, Path], calendar: list[dict[str, str]], existing_days: bool
) -> None:
    engine, session, path = database
    if existing_days:
        await seed_days(session, calendar)
    probes = 0
    queries = 0
    errors: list[str] = []

    def before_cursor_execute(
        _conn: Any, _cursor: Any, statement: str, _parameters: Any, _context: Any, _executemany: bool
    ) -> None:
        nonlocal queries, probes
        if "tempo_days" not in statement.lower():
            return
        queries += 1
        if (queries - 1) % 500:
            return
        probes += 1
        try:
            with closing(sqlite3.connect(path, timeout=0.05)) as other:
                other.execute(
                    "UPDATE refresh_tracker SET last_refresh = ? WHERE cache_type = 'zen_flex_client'",
                    (datetime.now(UTC).isoformat(),),
                )
                other.commit()
        except sqlite3.OperationalError as exc:
            errors.append(str(exc))

    # Actuellement, le premier UPDATE ou INSERT autoflushé garde le verrou jusqu'au
    # commit final : une sonde ultérieure échoue. Après correction, aucune requête
    # tempo_days ne sépare la première écriture du commit. Le listener est appelé
    # synchroniquement dans le thread d'aiosqlite, ce qui rend la sonde déterministe.
    event.listen(engine.sync_engine, "before_cursor_execute", before_cursor_execute)
    result = await make_service(session, calendar).sync_tempo()

    assert result["errors"] == []
    assert probes > 0
    # Toute erreur compte, pas seulement « database is locked » : une sonde cassée ne doit pas passer pour verte.
    assert errors == [], f"Sondes en échec : {errors}"
