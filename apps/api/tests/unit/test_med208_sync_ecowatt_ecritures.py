"""MED-208 : limiter les écritures EcoWatt et la durée du verrou SQLite."""

import sqlite3
import threading
import time
from collections.abc import AsyncIterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from src.config.sqlite import BUSY_TIMEOUT_MS, apply_sqlite_pragmas
from src.models.base import Base
from src.models.ecowatt import EcoWatt
from src.models.refresh_tracker import RefreshTracker
from src.services.sync import SyncService

N = 4


@pytest.fixture
async def database(tmp_path: Path) -> AsyncIterator[tuple[AsyncEngine, AsyncSession, Path]]:
    path = tmp_path / "ecowatt.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    event.listen(engine.sync_engine, "connect", apply_sqlite_pragmas)
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(sync_conn, tables=[EcoWatt.__table__, RefreshTracker.__table__])
        )
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(RefreshTracker(cache_type="zen_flex_client"))
        await session.commit()
        yield engine, session, path
    await engine.dispose()


@pytest.fixture
def signals() -> list[dict[str, Any]]:
    start = datetime(2026, 12, 11, tzinfo=UTC)
    return [
        {
            "periode": (start + timedelta(days=index)).isoformat(),
            "generation_datetime": start.isoformat(),
            "dvalue": index % 3 + 1,
            "message": f"Signal {index}",
            "values": [index % 3 + 1] * 24,
            "hdebut": 0,
            "hfin": 23,
            "pas": 60,
        }
        for index in range(N)
    ]


def make_service(session: AsyncSession, signals: list[dict[str, Any]]) -> SyncService:
    service = SyncService.__new__(SyncService)
    service.db = session
    service.adapter = MagicMock()
    service.adapter.get_ecowatt_forecast = AsyncMock(return_value={"success": True, "data": signals})
    return service


async def seed(session: AsyncSession, signals: list[dict[str, Any]]) -> None:
    result = await make_service(session, signals).sync_ecowatt()
    assert result["errors"] == []


def compte_ecritures(engine: AsyncEngine) -> dict[str, int]:
    counts = {"updates": 0, "inserts": 0}

    def before_cursor_execute(
        _conn: Any, _cursor: Any, statement: str, parameters: Any, _context: Any, executemany: bool
    ) -> None:
        head = statement.lstrip().upper()
        nombre = len(parameters) if executemany else 1
        if head.startswith("INSERT") and parameters and not isinstance(parameters[0], (tuple, list, dict)):
            # insertmanyvalues : UN INSERT ... VALUES (...), (...) aux paramètres à plat, une ligne par groupe
            nombre = head.split("VALUES", 1)[1].split("RETURNING", 1)[0].count("(")
        if head.startswith("UPDATE ECOWATT"):
            counts["updates"] += nombre
        elif head.startswith("INSERT INTO ECOWATT"):
            counts["inserts"] += nombre

    event.listen(engine.sync_engine, "before_cursor_execute", before_cursor_execute)
    return counts


async def ligne(engine: AsyncEngine, periode: str) -> EcoWatt:
    date = datetime.fromisoformat(periode.replace("Z", "+00:00")).replace(tzinfo=None)
    async with async_sessionmaker(engine, expire_on_commit=False)() as check:
        return (await check.execute(select(EcoWatt).where(EcoWatt.periode == date))).scalar_one()


async def test_signaux_identiques_sans_ecriture(database, signals):
    engine, session, _ = database
    await seed(session, signals)
    before = (await ligne(engine, signals[0]["periode"])).updated_at
    counts = compte_ecritures(engine)

    result = await make_service(session, signals).sync_ecowatt()

    assert result["errors"] == []
    assert result["created"] == 0
    assert result["updated"] == 0
    assert result.get("unchanged") == N
    assert counts["updates"] == 0
    assert (await ligne(engine, signals[0]["periode"])).updated_at == before


@pytest.mark.parametrize(
    ("champ", "valeur"),
    [
        ("dvalue", 3),
        ("message", "Message modifié"),
        ("values", [2] + [1] * 23),
        ("hdebut", 1),
        ("hfin", 22),
        ("generation_datetime", "2026-12-11T01:00:00+00:00"),
    ],
)
async def test_seul_le_champ_modifie_est_ecrit(database, signals, champ, valeur):
    engine, session, _ = database
    await seed(session, signals)
    signals[0][champ] = valeur
    counts = compte_ecritures(engine)

    result = await make_service(session, signals).sync_ecowatt()

    assert result["errors"] == []
    assert counts["updates"] == 1
    assert result["updated"] == 1
    assert result.get("unchanged") == N - 1
    expected = datetime.fromisoformat(valeur).replace(tzinfo=None) if champ == "generation_datetime" else valeur
    assert getattr(await ligne(engine, signals[0]["periode"]), champ) == expected


async def test_table_vide_cree_tous_les_signaux(database, signals):
    engine, session, _ = database
    counts = compte_ecritures(engine)
    result = await make_service(session, signals).sync_ecowatt()

    assert result["errors"] == []
    assert result["created"] == N
    assert counts == {"updates": 0, "inserts": N}
    async with async_sessionmaker(engine)() as check:
        assert await check.scalar(select(func.count()).select_from(EcoWatt)) == N


async def test_periode_repetee_ne_cree_qu_une_ligne(database, signals):
    engine, session, _ = database
    doublon = {**signals[0], "dvalue": 3}
    counts = compte_ecritures(engine)
    result = await make_service(session, [signals[0], doublon]).sync_ecowatt()

    assert result["errors"] == []
    assert counts["inserts"] == 1
    async with async_sessionmaker(engine)() as check:
        assert await check.scalar(select(func.count()).select_from(EcoWatt)) == 1


async def test_periode_avec_fuseau_conserve_heure_locale(database, signals):
    engine, session, _ = database
    signals = [signals[0]]
    signals[0]["periode"] = "2026-12-11T00:00:00+01:00"
    await seed(session, signals)
    assert (await ligne(engine, signals[0]["periode"])).periode == datetime(2026, 12, 11)


async def test_periode_avec_fuseau_identique_sans_ecriture(database, signals):
    engine, session, _ = database
    signals = [signals[0]]
    signals[0]["periode"] = "2026-12-11T00:00:00+01:00"
    await seed(session, signals)
    assert (await ligne(engine, signals[0]["periode"])).periode == datetime(2026, 12, 11)
    counts = compte_ecritures(engine)

    result = await make_service(session, signals).sync_ecowatt()

    assert result["errors"] == []
    assert counts == {"updates": 0, "inserts": 0}
    assert result.get("unchanged") == 1


async def test_generation_absente_conserve_la_valeur_existante(database, signals):
    engine, session, _ = database
    await seed(session, signals)
    before = (await ligne(engine, signals[0]["periode"])).generation_datetime
    del signals[0]["generation_datetime"]
    counts = compte_ecritures(engine)

    result = await make_service(session, signals).sync_ecowatt()

    assert result["errors"] == []
    assert counts["updates"] == 0
    assert result.get("unchanged") == N
    assert (await ligne(engine, signals[0]["periode"])).generation_datetime == before


@pytest.mark.parametrize("scenario", ["table-vide", "tout-modifie"])
async def test_ecrivain_concurrent_pendant_ecriture_et_commit(database, signals, scenario):
    engine, session, path = database
    if scenario == "tout-modifie":
        await seed(session, signals)
        for signal in signals:
            signal["dvalue"] = signal["dvalue"] % 3 + 1
    budget_s = BUSY_TIMEOUT_MS / 1000 / 6
    first_write: list[float] = []

    def before_cursor_execute(_conn, _cursor, statement, _parameters, _context, _executemany):
        if not first_write and statement.lstrip().upper().startswith(("INSERT INTO ECOWATT", "UPDATE ECOWATT")):
            first_write.append(time.perf_counter())

    stop = threading.Event()
    writes: list[float] = []
    errors: list[str] = []

    def writer() -> None:
        with closing(sqlite3.connect(path, timeout=budget_s)) as other:
            while not stop.is_set():
                started = time.perf_counter()
                try:
                    other.execute(
                        "UPDATE refresh_tracker SET last_refresh = ? WHERE cache_type = 'zen_flex_client'",
                        (datetime.now(UTC).isoformat(),),
                    )
                    other.commit()
                except sqlite3.OperationalError as exc:
                    errors.append(str(exc))
                writes.append(time.perf_counter() - started)
                time.sleep(0.002)

    event.listen(engine.sync_engine, "before_cursor_execute", before_cursor_execute)
    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    try:
        result = await make_service(session, signals).sync_ecowatt()
        lock_s = time.perf_counter() - first_write[0] if first_write else 0.0
    finally:
        stop.set()
        thread.join(timeout=budget_s + 5)

    assert result["errors"] == []
    assert result["created" if scenario == "table-vide" else "updated"] == N
    assert first_write, "aucune écriture EcoWatt observée"
    assert writes, "le second écrivain n'a rien tenté"
    assert errors == [], f"Second écrivain en échec : {errors}"
    assert lock_s < 1.0, f"écriture jusqu'à la fin de synchro : {lock_s:.2f} s"
