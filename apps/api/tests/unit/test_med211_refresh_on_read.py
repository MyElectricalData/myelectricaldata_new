"""Issue #272 : rafraîchir les calendriers à la lecture sans bloquer les routes."""

import asyncio
import importlib
import importlib.util
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import Base
from src.models.database import get_db
from src.models.tempo_day import TempoColor, TempoDay
from src.models.zen_flex_day import ZenFlexDay, ZenFlexDayType
from src.routers import tempo, zen_flex
from src.services.cache import cache_service
from src.services.edf_zen_flex import OFFER_START
from src.services.sync import SyncService
from tests.unit.med164_support import FauxValkey

INSTANT = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)
ROUTES = [("tempo", "/api/tempo/days"), ("zen_flex", "/api/zen-flex/days")]


def module_demande():
    return importlib.import_module("src.services.calendar_demand")


@pytest.fixture(autouse=True)
def vider_les_tentatives():
    if importlib.util.find_spec("src.services.calendar_demand") is not None:
        module_demande()._last_read_attempt.clear()
        module_demande()._running.clear()
    yield
    if importlib.util.find_spec("src.services.calendar_demand") is not None:
        module_demande()._last_read_attempt.clear()
        module_demande()._running.clear()


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def preparer_refresh(monkeypatch, sessions, kind, sync=None):
    module = module_demande()
    monkeypatch.setattr(module, "async_session_maker", sessions)
    sync = sync or AsyncMock(return_value={"created": 0, "updated": 0})
    monkeypatch.setattr(SyncService, f"sync_{kind}", sync)
    return module, sync


@pytest.mark.parametrize("kind", ["tempo", "zen_flex"])
async def test_limite_des_tentatives_a_une_par_heure(sessions, monkeypatch, kind):
    module, sync = preparer_refresh(monkeypatch, sessions, kind)
    assert module.READ_REFRESH_MIN_INTERVAL == timedelta(hours=1)
    assert await module.refresh_on_read(kind, now=INSTANT) is True
    assert sync.await_count == 1
    assert await module.refresh_on_read(kind, now=INSTANT + timedelta(minutes=10)) is False
    assert sync.await_count == 1
    assert await module.refresh_on_read(kind, now=INSTANT + timedelta(minutes=61)) is True
    assert sync.await_count == 2


@pytest.mark.parametrize("kind", ["tempo", "zen_flex"])
async def test_demain_connu_a_paris_ne_declenche_pas_de_synchro(sessions, monkeypatch, kind):
    module, sync = preparer_refresh(monkeypatch, sessions, kind)
    demain = INSTANT.astimezone(ZoneInfo("Europe/Paris")).date() + timedelta(days=1)
    async with sessions() as db:
        if kind == "tempo":
            db.add(TempoDay(id=demain.isoformat(), date=datetime.combine(demain, datetime.min.time(), tzinfo=UTC),
                            color=TempoColor.BLUE))
        else:
            # Zen Flex : à jour = demain connu ET historique complet depuis le début de l'offre
            jour = OFFER_START
            while jour <= demain:
                db.add(ZenFlexDay(id=jour.isoformat(), date=jour, day_type=ZenFlexDayType.ECO))
                jour += timedelta(days=1)
        await db.commit()
    assert await module.refresh_on_read(kind, now=INSTANT) is False
    sync.assert_not_awaited()


async def test_zen_flex_demain_connu_mais_historique_troue_declenche_la_synchro(sessions, monkeypatch):
    # Revue Codex : sans job planifié, un trou d'historique ne se comblait jamais à la lecture
    module, sync = preparer_refresh(monkeypatch, sessions, "zen_flex")
    demain = INSTANT.astimezone(ZoneInfo("Europe/Paris")).date() + timedelta(days=1)
    async with sessions() as db:
        jour = OFFER_START
        while jour <= demain:
            if jour != date(2025, 6, 1):
                db.add(ZenFlexDay(id=jour.isoformat(), date=jour, day_type=ZenFlexDayType.ECO))
            jour += timedelta(days=1)
        await db.commit()
    assert await module.refresh_on_read("zen_flex", now=INSTANT) is True
    sync.assert_awaited_once()


@pytest.mark.parametrize("kind", ["tempo", "zen_flex"])
async def test_une_exception_compte_comme_tentative(sessions, monkeypatch, kind):
    sync = AsyncMock(side_effect=RuntimeError("passerelle indisponible"))
    module, _ = preparer_refresh(monkeypatch, sessions, kind, sync)
    assert await module.refresh_on_read(kind, now=INSTANT) is True
    assert await module.refresh_on_read(kind, now=INSTANT + timedelta(minutes=10)) is False
    sync.assert_awaited_once()


@pytest.mark.parametrize("kind", ["tempo", "zen_flex"])
async def test_lectures_concurrentes_ne_font_qu_une_synchro(sessions, monkeypatch, kind):
    demarre, continuer = asyncio.Event(), asyncio.Event()

    async def lent():
        demarre.set()
        await continuer.wait()
        return {"created": 0, "updated": 0}

    module, sync = preparer_refresh(monkeypatch, sessions, kind, AsyncMock(side_effect=lent))
    taches = [asyncio.create_task(module.refresh_on_read(kind, now=INSTANT)) for _ in range(2)]
    try:
        await asyncio.wait_for(demarre.wait(), 1)
        await asyncio.sleep(0.05)
    finally:
        continuer.set()
    resultats = await asyncio.wait_for(asyncio.gather(*taches), 2)
    assert sorted(resultats) == [False, True]
    sync.assert_awaited_once()


async def test_les_calendriers_ont_des_compteurs_independants(sessions, monkeypatch):
    module, sync_tempo = preparer_refresh(monkeypatch, sessions, "tempo")
    _, sync_zen = preparer_refresh(monkeypatch, sessions, "zen_flex")
    assert await module.refresh_on_read("tempo", now=INSTANT) is True
    assert await module.refresh_on_read("zen_flex", now=INSTANT + timedelta(minutes=10)) is True
    assert await module.refresh_on_read("tempo", now=INSTANT + timedelta(minutes=10)) is False
    sync_tempo.assert_awaited_once()
    sync_zen.assert_awaited_once()


@pytest.fixture
async def client_routes(monkeypatch, sessions):
    monkeypatch.setattr(cache_service, "redis_client", FauxValkey())
    monkeypatch.setattr(tempo, "async_session_maker", sessions)
    monkeypatch.setattr(zen_flex, "async_session_maker", sessions)
    app = FastAPI()
    app.include_router(tempo.router, prefix="/api")
    app.include_router(zen_flex.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: object()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.mark.parametrize("kind,url", ROUTES)
@pytest.mark.parametrize("serveur", [False, True], ids=["client", "serveur"])
async def test_route_planifie_selon_le_mode(client_routes, monkeypatch, kind, url, serveur):
    module = module_demande()
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", serveur)
    refresh = AsyncMock(return_value=True)
    monkeypatch.setattr(module, "refresh_on_read", refresh)
    reponse = await client_routes.get(url)
    await asyncio.sleep(0)
    assert reponse.status_code == 200 and reponse.json()["success"] is True
    if serveur:
        refresh.assert_not_awaited()
    else:
        refresh.assert_awaited_once_with(kind)


@pytest.mark.parametrize("kind,url", ROUTES)
async def test_route_patiente_au_plus_le_delai_sur_le_refresh(client_routes, monkeypatch, kind, url):
    module = module_demande()
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", False)
    assert module.READ_REFRESH_WAIT <= 5
    monkeypatch.setattr(module, "READ_REFRESH_WAIT", 0.2)
    demarre, continuer = asyncio.Event(), asyncio.Event()
    appels = []

    async def bloque(categorie):
        appels.append(categorie)
        demarre.set()
        await continuer.wait()

    monkeypatch.setattr(module, "refresh_on_read", bloque)
    try:
        reponse = await asyncio.wait_for(client_routes.get(url), timeout=2)
        await asyncio.wait_for(demarre.wait(), timeout=1)
        assert reponse.status_code == 200 and reponse.json()["success"] is True
        assert appels == [kind]
    finally:
        continuer.set()
        await asyncio.sleep(0)


@pytest.mark.parametrize("kind,url", ROUTES)
async def test_exception_du_refresh_ne_casse_pas_la_route(client_routes, monkeypatch, kind, url):
    module = module_demande()
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", False)
    refresh = AsyncMock(side_effect=RuntimeError("erreur de rafraîchissement"))
    monkeypatch.setattr(module, "refresh_on_read", refresh)
    reponse = await client_routes.get(url)
    await asyncio.sleep(0)
    assert reponse.status_code == 200 and reponse.json()["success"] is True
    refresh.assert_awaited_once_with(kind)


@pytest.mark.parametrize("kind,url", ROUTES)
async def test_route_sert_le_calendrier_rattrape_dans_le_delai(client_routes, sessions, monkeypatch, kind, url):
    # Revue Codex : le Simulateur calcule une seule fois, la réponse doit porter le jour rattrapé
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", False)
    jour = datetime.now(ZoneInfo("Europe/Paris")).date() + timedelta(days=1)

    async def rattrape(self):
        async with sessions() as db:
            if kind == "tempo":
                db.add(TempoDay(id=jour.isoformat(), date=datetime.combine(jour, datetime.min.time(), tzinfo=UTC),
                                color=TempoColor.RED))
            else:
                db.add(ZenFlexDay(id=jour.isoformat(), date=jour, day_type=ZenFlexDayType.SOBRIETE))
            await db.commit()
        return {"created": 1, "updated": 0}

    preparer_refresh(monkeypatch, sessions, kind, rattrape)
    reponse = await client_routes.get(url, params={"start_date": jour.isoformat(), "end_date": jour.isoformat()})
    assert reponse.status_code == 200 and reponse.json()["success"] is True
    assert jour.isoformat() in reponse.text
