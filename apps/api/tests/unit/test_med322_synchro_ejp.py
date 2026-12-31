"""MED-322, calendrier EJP du client : route, besoin, synchro depuis la passerelle et planificateurs"""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config import settings
from src.models import PDL, Base, EjpDay, EnergyOffer, EnergyProvider, ExportConfig, ExportType, User, database
from src.routers import ejp
from src.scheduler import SyncScheduler
from src.services import calendar_demand, scheduler, sync
from src.services.edf_ejp import edf_ejp_service, missing_ejp_days
from src.services.sync import SyncService

TODAY = date(2026, 1, 15)
Sessions = async_sessionmaker


@pytest.fixture
async def sessions(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Sessions]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    for module in (database, calendar_demand, ejp, scheduler):
        monkeypatch.setattr(module, "async_session_maker", maker)
    monkeypatch.setattr(sync, "paris_today", lambda: TODAY)
    yield maker
    await engine.dispose()


async def fill(sessions: Sessions, *, skip: date | None = None) -> None:
    async with sessions() as db:
        for day in missing_ejp_days(set(), TODAY) - {skip}:
            db.add(EjpDay(id=day.isoformat(), date=day, is_peak=False))
        await db.commit()


def test_jours_attendus() -> None:
    """Tous les jours de saison depuis novembre 2019, aujourd'hui compris, jamais demain ni un jour d'été"""
    days = missing_ejp_days(set(), TODAY)
    assert (min(days), max(days)) == (date(2019, 11, 1), TODAY)
    assert not any(4 <= day.month <= 10 for day in days)
    assert missing_ejp_days(days, TODAY) == set()
    assert max(missing_ejp_days(set(), date(2026, 7, 15))) == date(2026, 3, 31)


@pytest.mark.parametrize(
    "option,offer_type,active,export,expected",
    [
        ("EJP", None, True, None, True),
        ("BASE", "EJP", True, None, True),
        ("EJP", "HC_HP", True, None, False),
        ("HC_HP", None, True, ExportType.HOME_ASSISTANT, False),
        ("EJP", None, False, None, False),
        # Inactif mais encore exporté : sans calendrier, son export resterait arrêté (MED-286)
        ("EJP", None, False, ExportType.HOME_ASSISTANT, True),
        ("EJP", None, False, ExportType.MQTT, True),
        ("EJP", None, False, ExportType.VICTORIAMETRICS, True),
        ("HC_HP", None, False, ExportType.VICTORIAMETRICS, False),
    ],
)
async def test_besoin(
    sessions: Sessions, option: str, offer_type: str | None, active: bool, export: ExportType | None, expected: bool
) -> None:
    async with sessions() as db:
        db.add(User(id="u", email="u@example.invalid", hashed_password="x", client_id="c", client_secret="s"))
        db.add(EnergyProvider(id="edf", name="EDF"))
        db.add(EnergyOffer(id="o", provider_id="edf", name="Offre", offer_type=offer_type or "BASE", subscription_price=1))
        db.add(PDL(usage_point_id="12345678901234", user_id="u", is_active=active, pricing_option=option,
                   selected_offer_id="o" if offer_type else None))
        if export:
            db.add(ExportConfig(name="export", export_type=export, is_enabled=True,
                                config={"export_zen_flex": False}, usage_point_ids=["12345678901234"]))
        await db.commit()
        assert await calendar_demand.ejp_needed(db) is expected


def service_for(db, response) -> SyncService:  # type: ignore[no-untyped-def]
    service = SyncService.__new__(SyncService)
    service.db = db
    service.adapter = MagicMock()
    service.adapter.get_ejp_calendar = AsyncMock(**response)
    service._update_sync_tracker = AsyncMock()  # type: ignore[method-assign]
    return service


async def test_synchro_enregistre_corrige_et_ignore(sessions: Sessions) -> None:
    async with sessions() as db:
        db.add(EjpDay(id="2025-12-02", date=date(2025, 12, 2), is_peak=False))
        await db.commit()
        service = service_for(db, {"return_value": {"success": True, "data": [
            {"date": "2025-12-02", "is_peak": True},
            {"date": "2025-12-03", "is_peak": False},
            # Statut absent ou illisible : jour laissé inconnu, jamais normal par défaut
            {"date": "2025-12-04", "is_peak": None},
            {"date": "2025-12-05"},
            {"date": "illisible", "is_peak": True},
        ]}})
        result = await service.sync_ejp()
        assert result == {"created": 1, "updated": 1, "errors": []}
        rows = (await db.execute(select(EjpDay.id, EjpDay.is_peak))).all()
        assert {day: is_peak for day, is_peak in rows} == {"2025-12-02": True, "2025-12-03": False}


async def test_synchro_complete_ne_relit_que_les_derniers_jours(sessions: Sessions) -> None:
    await fill(sessions)
    async with sessions() as db:
        service = service_for(db, {"return_value": {"success": True, "data": []}})
        await service.sync_ejp()
        service.adapter.get_ejp_calendar.assert_awaited_once_with(start="2026-01-08")


async def test_synchro_avec_un_trou_relit_tout(sessions: Sessions) -> None:
    await fill(sessions, skip=date(2021, 2, 3))
    async with sessions() as db:
        service = service_for(db, {"return_value": {"success": True, "data": []}})
        await service.sync_ejp()
        service.adapter.get_ejp_calendar.assert_awaited_once_with(start=None)


@pytest.mark.parametrize("status,errors", [(404, 0), (500, 1)], ids=["passerelle plus ancienne", "passerelle en panne"])
async def test_synchro_erreur_http(sessions: Sessions, status: int, errors: int) -> None:
    request = httpx.Request("GET", "https://example.invalid/api/ejp/days")
    error = httpx.HTTPStatusError("refus", request=request, response=httpx.Response(status, request=request))
    async with sessions() as db:
        assert len((await service_for(db, {"side_effect": error}).sync_ejp())["errors"]) == errors


@pytest.mark.parametrize("needed,known,calls", [(False, False, 0), (True, False, 1), (True, True, 0)])
async def test_planificateur_client(sessions: Sessions, monkeypatch: pytest.MonkeyPatch, needed: bool, known: bool, calls: int) -> None:
    monkeypatch.setattr("src.services.edf_zen_flex.paris_today", lambda: TODAY)
    monkeypatch.setattr(calendar_demand, "ejp_needed", AsyncMock(return_value=needed))
    sync_ejp = AsyncMock(return_value={"created": 0, "updated": 0, "errors": []})
    monkeypatch.setattr(SyncService, "sync_ejp", sync_ejp)
    if known:
        await fill(sessions)
    await SyncScheduler()._run_ejp_sync()
    assert sync_ejp.await_count == calls


async def test_rafraichissement_a_la_lecture(sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    """Un calendrier incomplet est demandé à la passerelle, la bonne synchro, une fois par heure ; complet : aucun appel"""
    monkeypatch.setattr(calendar_demand, "_last_read_attempt", {})
    syncs = {name: AsyncMock(return_value={"errors": []}) for name in ("sync_ejp", "sync_zen_flex", "sync_tempo")}
    for name, mock in syncs.items():
        monkeypatch.setattr(SyncService, name, mock)
    now = datetime(2026, 1, 15, 12, tzinfo=UTC)
    assert await calendar_demand.refresh_on_read("ejp", now=now) is True
    assert await calendar_demand.refresh_on_read("ejp", now=now + timedelta(minutes=5)) is False
    await fill(sessions)
    assert await calendar_demand.refresh_on_read("ejp", now=now + timedelta(hours=2)) is False
    assert [mock.await_count for mock in syncs.values()] == [1, 0, 0]


@pytest.mark.parametrize("server_mode", [True, False])
async def test_route(sessions: Sessions, monkeypatch: pytest.MonkeyPatch, server_mode: bool) -> None:
    monkeypatch.setattr(settings, "SERVER_MODE", server_mode)
    refresh = AsyncMock()
    monkeypatch.setattr(calendar_demand, "refresh_for_read", refresh)
    async with sessions() as db:
        db.add(EjpDay(id="2025-12-02", date=date(2025, 12, 2), is_peak=True))
        db.add(EjpDay(id="2025-12-03", date=date(2025, 12, 3), is_peak=False))
        await db.commit()
    app = FastAPI()
    app.include_router(ejp.router, prefix="/api")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        body = (await client.get("/api/ejp/days", params={"start": "2025-12-01", "end": "2025-12-03"})).json()
        assert [(day["date"], day["is_peak"]) for day in body["data"]] == [("2025-12-02", True), ("2025-12-03", False)]
        assert (await client.get("/api/ejp/days", params={"start": "hier"})).json()["error"]["code"] == "INVALID_DATE"
    assert refresh.await_count == (0 if server_mode else 1)


async def test_passerelle_refusee_par_edf_attend_une_heure(sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    """EDF refuse l'adresse du serveur : une passe, puis plus rien avant une heure (pas de boucle)"""
    update = AsyncMock(return_value={"created": 0, "updated": 0, "errors": ["HTTP 403"]})
    monkeypatch.setattr(edf_ejp_service, "update_ejp_cache", update)
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 3:
            raise InterruptedError

    monkeypatch.setattr(scheduler.asyncio, "sleep", sleep)
    with pytest.raises(InterruptedError):
        await scheduler.refresh_ejp_cache_task()
    assert update.await_count == 1
