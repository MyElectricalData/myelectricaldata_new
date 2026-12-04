"""Exclusion mutuelle des synchronisations manuelles et planifiées."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import BackgroundTasks

from src import scheduler as module_scheduler
from src.routers import sync as route
from src.services.sync import SyncService


@pytest.fixture
def contexte(monkeypatch):
    verrou = asyncio.Lock()
    monkeypatch.setattr(module_scheduler.scheduler, "_sync_lock", verrou)
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=MagicMock())
    session.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(route, "async_session_maker", lambda: session)
    appel = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(SyncService, "sync_all", appel)
    return verrou, appel


async def test_verrou_occupe_refuse_le_declenchement(contexte):
    verrou, appel = contexte
    async with verrou:
        taches = BackgroundTasks()
        reponse = await route.trigger_sync(taches, MagicMock())
        await taches()
    assert reponse["status"] == "already_running"
    assert reponse["message"]
    appel.assert_not_awaited()


async def test_declenchement_libre_tient_le_verrou_pendant_la_sync(contexte):
    verrou, appel = contexte
    async def verifier():
        assert verrou.locked()
        return {"success": True}
    appel.side_effect = verifier
    taches = BackgroundTasks()
    reponse = await route.trigger_sync(taches, MagicMock())
    assert reponse["status"] == "started"
    await taches()
    appel.assert_awaited_once()
    assert not verrou.locked()


async def test_course_avant_la_tache_ne_lance_pas_deux_sync(contexte):
    verrou, appel = contexte
    taches = BackgroundTasks()
    await route.trigger_sync(taches, MagicMock())
    async with verrou:
        await taches()
    appel.assert_not_awaited()
