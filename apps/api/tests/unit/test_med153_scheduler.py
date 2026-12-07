"""Planification et bilan de la synchronisation."""

import asyncio
from unittest.mock import AsyncMock, MagicMock
from types import SimpleNamespace

import pytest

from src import scheduler as module_scheduler
from src.models import database
from src.services.sync import SyncService


@pytest.mark.parametrize("nom_job", ["sync_all_morning", "sync_all_daytime"])
async def test_jobs_sync_rattrapent_un_retard_raisonnable(monkeypatch, nom_job):
    monkeypatch.setattr(module_scheduler, "settings", SimpleNamespace(CLIENT_MODE=True))
    async def sans_effet(*args, **kwargs):
        pass
    for nom in ("_run_sync", "_run_tempo_sync", "_run_zen_flex_sync", "_run_ecowatt_sync_if_incomplete", "_run_consumption_france_sync", "_run_generation_forecast_sync"):
        monkeypatch.setattr(module_scheduler.SyncScheduler, nom, sans_effet)
    scheduler = module_scheduler.SyncScheduler()
    try:
        scheduler.start()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        job = scheduler._scheduler.get_job(nom_job)
        assert job.coalesce is True
        assert 600 <= job.misfire_grace_time <= 1800
    finally:
        scheduler.stop()


@pytest.mark.parametrize("resultat,erreur,attendu", [
    ({"success": False, "errors": [{"pdl": None, "error": "x"}]}, None, False),
    (None, RuntimeError("boom"), False),
    ({"success": True, "errors": []}, None, True),
], ids=["bilan_en_erreur", "exception", "succes"])
async def test_bilan_derniere_synchronisation(monkeypatch, resultat, erreur, attendu):
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=MagicMock())
    session.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(database, "async_session_maker", lambda: session)
    monkeypatch.setattr(SyncService, "sync_all", AsyncMock(return_value=resultat, side_effect=erreur))
    scheduler = module_scheduler.SyncScheduler()
    monkeypatch.setattr(scheduler, "_run_scheduled_exports", AsyncMock())
    await scheduler._run_sync_locked()
    bilan = scheduler.last_sync_run
    assert bilan["started_at"] and bilan["finished_at"]
    assert bilan["success"] is attendu
    if erreur:
        assert "boom" in bilan["error"]
    elif not attendu:
        assert bilan["error"]
    else:
        assert bilan["error"] is None
