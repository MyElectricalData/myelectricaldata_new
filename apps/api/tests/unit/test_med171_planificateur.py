"""MED-171 : dispersion au démarrage et comportement manuel."""

import asyncio
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import BackgroundTasks
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

from src import scheduler as module_scheduler
from src.config import settings
from src.routers import sync as route_sync

DEMARRAGES = (
    "sync_all_startup", "sync_tempo_startup", "sync_zen_flex", "sync_ejp",
    "sync_ecowatt_fallback", "sync_consumption_france_startup",
    "sync_generation_forecast_startup",
)


@pytest.fixture
async def planificateur_reel(monkeypatch):
    """Démarre réellement APScheduler avec des tâches sans effet."""
    monkeypatch.setattr(settings, "SERVER_MODE", False)

    async def sans_effet(*args, **kwargs):
        pass

    for nom in (
        "_run_sync", "_run_tempo_sync", "_run_zen_flex_sync", "_run_ejp_sync", "_run_ecowatt_sync",
        "_run_ecowatt_sync_if_incomplete", "_run_consumption_france_sync",
        "_run_generation_forecast_sync", "_run_scheduled_exports",
    ):
        monkeypatch.setattr(module_scheduler.SyncScheduler, nom, sans_effet)
    planificateur = module_scheduler.SyncScheduler()
    planificateur.start()
    try:
        yield planificateur
    finally:
        planificateur.stop()


def test_borne_de_version_apscheduler():
    """La dépendance accepte APScheduler 3 et exclut toute version 4, même préliminaire."""
    chemin = Path(__file__).resolve().parents[2] / "pyproject.toml"
    with chemin.open("rb") as fichier:
        dependances = tomllib.load(fichier)["project"]["dependencies"]
    dependance = next(Requirement(texte) for texte in dependances if Requirement(texte).name.lower() == "apscheduler")
    spec = SpecifierSet(str(dependance.specifier))
    for version in ("3.10.0", "3.11.2", "3.11.3"):
        assert spec.contains(version, prereleases=True), version
    for version in ("4.0.0", "4.0.0a6", "4.1.0"):
        assert not spec.contains(version, prereleases=True), version


async def test_gigue_des_crons_sur_le_vrai_planificateur(planificateur_reel):
    """Les prochaines échéances des crons réels incluent une gigue bornée."""
    maintenant = datetime.now(UTC)
    for nom in ("sync_all_daytime", "sync_tempo", "sync_generation_forecast", "sync_ecowatt_daily"):
        job = planificateur_reel._scheduler.get_job(nom)
        trigger = job.trigger
        champs = {champ.name: str(champ) for champ in trigger.fields}
        sans_gigue = CronTrigger(**champs, timezone=trigger.timezone)
        base = sans_gigue.get_next_fire_time(None, maintenant)
        ecart = (job.next_run_time - base).total_seconds()
        assert 0 <= ecart <= module_scheduler.GATEWAY_JITTER_SECONDS, (nom, ecart)


async def test_delais_de_demarrage_sont_bornes_et_disperses(monkeypatch):
    """Chaque tâche initiale est retardée aléatoirement sans perdre sa gigue périodique."""
    plafond = module_scheduler.STARTUP_JITTER_SECONDS
    assert 60 <= plafond <= 600
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    monkeypatch.setattr(AsyncIOScheduler, "start", lambda self, *args, **kwargs: None)
    delais = {nom: [] for nom in DEMARRAGES}
    for _ in range(60):
        planificateur = module_scheduler.SyncScheduler()
        avant = datetime.now(UTC)
        planificateur.start()
        jobs = {job.id: job for job in planificateur._scheduler.get_jobs()}
        for nom in DEMARRAGES:
            delai = (jobs[nom].next_run_time - avant).total_seconds()
            assert 0 <= delai <= plafond + 1, (nom, delai)
            delais[nom].append(delai)
        for nom in ("sync_zen_flex", "sync_ecowatt_fallback"):
            assert jobs[nom].trigger.jitter
    for nom, tirages in delais.items():
        assert max(tirages) - min(tirages) >= 0.5 * plafond, nom


async def test_synchronisation_manuelle_sans_delai_ni_argument(monkeypatch):
    """La route manuelle lance une synchronisation fraîche immédiatement."""
    planificateur = module_scheduler.SyncScheduler()
    monkeypatch.setattr(module_scheduler, "scheduler", planificateur)
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=MagicMock())
    session.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(route_sync, "async_session_maker", lambda: session)
    sync_all = AsyncMock(return_value={})
    monkeypatch.setattr(route_sync.SyncService, "sync_all", sync_all)
    sommeil = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sommeil)
    taches = BackgroundTasks()
    resultat = await route_sync.trigger_sync(taches, db=MagicMock())
    assert resultat["status"] == "started"
    assert len(taches.tasks) == 1
    await taches()
    assert sync_all.await_args_list == [call()]
    sommeil.assert_not_awaited()
