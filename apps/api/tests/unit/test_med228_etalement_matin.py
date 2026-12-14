"""MED-228 levier B : le premier passage du matin de chaque PDL est étalé de 6 h à 8 h 30 (heure du conteneur).

Mesure du 14/12 : à 05Z (6 h Paris), ~290 PDL démarrent ensemble leur synchro du jour et la demande récente
(~1400 appels) dépasse le plafond horaire de 1000 de la passerelle. Chaque PDL reçoit un créneau stable (hachage
de son identifiant) parmi 6 créneaux de 30 min ; les passages planifiés du matin ne le synchronisent qu'à partir
de son créneau. Démarrage, passages de la journée et passage manuel restent complets.
"""

from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from src import scheduler as module_scheduler
from src.config import settings
from src.services import sync as module_sync
from src.services.sync import SyncService

PARIS_HIVER = timezone(timedelta(hours=1))


def pdl(n: int) -> str:
    return f"{10000000000000 + n:014d}"


def a(heure: int, minute: int) -> datetime:
    return datetime(2026, 12, 14, heure, minute, tzinfo=PARIS_HIVER)


def pdl_du_creneau(creneau: int) -> str:
    return next(pdl(n) for n in range(1000) if module_sync.morning_slot(pdl(n)) == creneau)


@pytest.fixture(autouse=True)
def quota_libre(monkeypatch):
    monkeypatch.setattr(module_sync, "_quota_blocked_until", None)
    module_sync.invalidate_pdl_list_cache()
    yield
    module_sync.invalidate_pdl_list_cache()


@pytest.fixture
def service():
    instance = SyncService.__new__(SyncService)
    instance.db = MagicMock()
    instance.adapter = MagicMock()
    instance.adapter.get_usage_points = AsyncMock(
        return_value={"usage_points": [{"usage_point_id": pdl(0)}, {"usage_point_id": pdl(1)}]}
    )
    instance.sync_pdl = AsyncMock(return_value={"usage_point_id": "x", "consumption_daily": "synced 1 days"})
    instance._sync_all_shared = AsyncMock()
    return instance


def test_creneau_stable_et_borne():
    """Le créneau d'un PDL ne dépend que de son identifiant (pas du hachage salé de Python)."""
    assert module_sync.MORNING_SPREAD_SLOTS == 6
    assert module_sync.MORNING_SPREAD_STEP == timedelta(minutes=30)
    for n in range(50):
        creneau = module_sync.morning_slot(pdl(n))
        assert 0 <= creneau < 6
        assert creneau == module_sync.morning_slot(pdl(n))
    assert module_sync.morning_slot("14295224261882") == module_sync.morning_slot("14295224261882")


def test_creneaux_repartis():
    """3000 PDL se répartissent à peu près également sur les 6 créneaux."""
    compte = Counter(module_sync.morning_slot(pdl(n)) for n in range(3000))
    assert set(compte) == set(range(6))
    assert all(400 <= v <= 600 for v in compte.values()), compte


@pytest.mark.parametrize(
    "heure,minute,creneau,attendu",
    [
        (5, 59, 5, True),  # avant le matin : pas d'étalement
        (6, 0, 0, True),
        (6, 9, 1, False),
        (6, 30, 1, True),
        (6, 40, 1, True),  # passage de 6 h 30 retardé par la gigue de 10 min
        (7, 59, 4, False),
        (8, 30, 5, True),
        (9, 30, 5, True),
        (10, 0, 5, True),  # après le matin : pas d'étalement
        (18, 0, 3, True),
    ],
)
def test_morning_due(monkeypatch, heure, minute, creneau, attendu):
    """Un PDL n'est dû le matin qu'à partir de son créneau ; hors de 6 h à 10 h, toujours."""
    cible = pdl_du_creneau(creneau)
    assert module_sync.morning_due(cible, a(heure, minute)) is attendu


async def test_sync_one_differe_un_pdl_avant_son_creneau(service):
    """Avant son créneau, le PDL n'appelle pas la passerelle et le passage n'est pas en erreur."""
    tardif = pdl_du_creneau(3)
    service._morning_now = a(6, 5)
    results: dict = {"pdls": {}, "errors": []}
    await service._sync_one(tardif, results)
    service.sync_pdl.assert_not_awaited()
    assert results["pdls"][tardif] == {"skipped": "morning slot 07:30"}
    assert results["errors"] == []


async def test_sync_one_synchronise_un_pdl_du_creneau(service):
    precoce = pdl_du_creneau(0)
    service._morning_now = a(6, 5)
    results: dict = {"pdls": {}, "errors": []}
    await service._sync_one(precoce, results)
    service.sync_pdl.assert_awaited_once_with(precoce)


async def test_sync_one_sans_matin_synchronise_tout(service):
    """Sans heure du matin (démarrage, journée, manuel), aucun PDL n'est différé."""
    tardif = pdl_du_creneau(5)
    results: dict = {"pdls": {}, "errors": []}
    await service._sync_one(tardif, results)
    service.sync_pdl.assert_awaited_once_with(tardif)


async def test_sync_all_transmet_le_matin_puis_l_oublie(service):
    """sync_all porte l'heure du matin pendant le passage (PDL propres ET partagés), puis la retire."""
    vus = []

    async def note(usage_point_id, results):
        vus.append(service._morning_now)

    service._sync_one = AsyncMock(side_effect=note)

    async def partages(results, own):
        vus.append(service._morning_now)

    service._sync_all_shared = AsyncMock(side_effect=partages)
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE, morning_now=a(6, 5))
    assert vus == [a(6, 5)] * 3
    assert service._morning_now is None
    vus.clear()
    await service.sync_all()
    assert vus == [None] * 3


async def test_sync_all_retire_le_matin_apres_une_erreur(service):
    service._sync_one = AsyncMock()
    service._sync_all_shared = AsyncMock(side_effect=RuntimeError("boum"))
    with pytest.raises(RuntimeError):
        await service.sync_all(morning_now=a(6, 5))
    assert service._morning_now is None


async def test_planificateur_cable_le_matin(monkeypatch):
    """Seul le cron du matin passe l'heure locale du conteneur à sync_all."""
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    planificateur = module_scheduler.SyncScheduler()
    planificateur.start()
    try:
        jobs = {job.id: job for job in planificateur._scheduler.get_jobs()}
        assert jobs["sync_all_morning"].func == planificateur._run_morning_sync
        assert jobs["sync_all_startup"].func == planificateur._run_sync
        assert jobs["sync_all_daytime"].func == planificateur._run_sync
    finally:
        planificateur.stop()

    appels = []

    class Service:
        def __init__(self, db):
            pass

        async def sync_all(self, **kwargs):
            appels.append(kwargs)
            return {"success": True}

    class Session:
        async def __aenter__(self):
            return MagicMock()

        async def __aexit__(self, *exc):
            return False

    from src.models import database

    monkeypatch.setattr(database, "async_session_maker", lambda: Session())
    monkeypatch.setattr(module_sync, "SyncService", Service)
    monkeypatch.setattr(module_scheduler.SyncScheduler, "_run_scheduled_exports", AsyncMock())
    planificateur = module_scheduler.SyncScheduler()
    await planificateur._run_morning_sync()
    await planificateur._run_sync()
    matin, autre = appels
    assert matin["morning_now"].tzinfo is not None
    assert abs(matin["morning_now"] - datetime.now(UTC)) < timedelta(minutes=1)
    assert autre.get("morning_now") is None
