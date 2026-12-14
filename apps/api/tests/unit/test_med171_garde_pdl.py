"""MED-171 : réutilisation bornée de la liste des PDL."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, call

import pytest

from src import scheduler as module_scheduler
from src.adapters.myelectricaldata import RateLimitExceededError
from src.models import database
from src.services import sync as module_sync
from src.services.sync import SyncService

PDL_A = "12345678901234"
PDL_B = "12345678901235"


def liste(*identifiants):
    return {"usage_points": [{"usage_point_id": identifiant} for identifiant in identifiants]}


@pytest.fixture(autouse=True)
def cache_vide_et_quota_libre(monkeypatch):
    """Isole chaque test du cache de module et de l'état de quota."""
    monkeypatch.setattr(module_sync, "_quota_blocked_until", None)
    module_sync.invalidate_pdl_list_cache()
    yield
    module_sync.invalidate_pdl_list_cache()


@pytest.fixture
def horloge(monkeypatch):
    """Fournit une horloge UTC réglable pour mesurer l'âge du cache."""
    class DateReglable(datetime):
        instant = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)

    monkeypatch.setattr(module_sync, "datetime", DateReglable)
    return DateReglable


@pytest.fixture
def service():
    """Prépare un service isolé avec deux PDL et un repli local vide."""
    instance = SyncService.__new__(SyncService)
    instance.db = MagicMock()
    resultat = MagicMock()
    resultat.scalars.return_value.all.return_value = []
    resultat.scalar_one_or_none.return_value = None
    instance.db.execute = AsyncMock(return_value=resultat)
    instance.db.commit = AsyncMock()
    instance.db.rollback = AsyncMock()
    instance.db.refresh = AsyncMock()
    instance.adapter = MagicMock()
    instance.adapter.get_usage_points = AsyncMock(return_value=liste(PDL_A, PDL_B))
    instance._sync_one = AsyncMock()
    instance._sync_all_shared = AsyncMock()
    return instance


def verifier_pdl(service, attendus):
    assert [appel.args[0] for appel in service._sync_one.await_args_list] == attendus


async def test_deux_passages_planifies_reutilisent_la_liste(service, horloge):
    """À dix minutes, les deux PDL restent synchronisés sans nouvel appel."""
    assert module_sync.PDL_LIST_MAX_AGE == timedelta(hours=1)
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    horloge.instant += timedelta(minutes=10)
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    service.adapter.get_usage_points.assert_awaited_once_with()
    verifier_pdl(service, [PDL_A, PDL_B, PDL_A, PDL_B])


async def test_expiration_detecte_un_pdl_retire(service, horloge):
    """Après 61 minutes, une nouvelle liste remplace la précédente."""
    service.adapter.get_usage_points.side_effect = [liste(PDL_A, PDL_B), liste(PDL_A)]
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    horloge.instant += timedelta(minutes=61)
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    assert service.adapter.get_usage_points.await_count == 2
    verifier_pdl(service, [PDL_A, PDL_B, PDL_A])


async def test_passage_manuel_rafraichit_le_cache(service, horloge):
    """Le passage manuel appelle la passerelle et alimente le cache suivant."""
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    await service.sync_all()
    assert service.adapter.get_usage_points.await_count == 2
    horloge.instant += timedelta(minutes=10)
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    assert service.adapter.get_usage_points.await_count == 2
    verifier_pdl(service, [PDL_A, PDL_B] * 3)


async def test_invalidation_force_un_nouvel_appel(service, horloge):
    """Une invalidation explicite rend la prochaine lecture fraîche."""
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    module_sync.invalidate_pdl_list_cache()
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    assert service.adapter.get_usage_points.await_count == 2


@pytest.mark.parametrize("quota", [False, True], ids=["exception", "quota"])
async def test_echec_de_la_liste_n_est_pas_mis_en_cache(service, horloge, quota):
    """Une erreur ou un refus de quota ne devient pas une liste mémorisée."""
    erreur = RateLimitExceededError("quota", retry_at=horloge.instant + timedelta(minutes=1)) if quota else Exception("indisponible")
    service.adapter.get_usage_points.side_effect = [erreur, liste(PDL_A, PDL_B)]
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    if quota:
        horloge.instant += timedelta(minutes=2)
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    assert service.adapter.get_usage_points.await_count == 2
    verifier_pdl(service, [PDL_A, PDL_B])


async def test_liste_vide_n_est_pas_mise_en_cache(service, horloge):
    """get_usage_points rend une liste vide sur une réponse illisible (200 success=false) : jamais gardée."""
    service.adapter.get_usage_points.side_effect = [liste(), liste(PDL_A, PDL_B)]
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    horloge.instant += timedelta(minutes=10)
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    assert service.adapter.get_usage_points.await_count == 2
    verifier_pdl(service, [PDL_A, PDL_B])


async def test_synchronisation_de_liste_utilisateur_rafraichit_le_cache(service, horloge):
    """La liste demandée par l'utilisateur est réutilisée par le passage planifié."""
    service.adapter.get_usage_points.side_effect = [liste(PDL_A), liste(PDL_A, PDL_B)]
    service._sync_production_links = AsyncMock()
    service.refresh_shared_owners = AsyncMock()
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    await service.sync_pdl_list("utilisateur")
    await service.sync_all(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE)
    assert service.adapter.get_usage_points.await_count == 2
    verifier_pdl(service, [PDL_A, PDL_A, PDL_B])


async def test_planificateur_transmet_la_duree_maximale(monkeypatch):
    """Le passage planifié transmet explicitement la durée maximale du cache."""
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=MagicMock())
    session.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(database, "async_session_maker", lambda: session)
    sync_all = AsyncMock(return_value={"success": True, "errors": []})
    monkeypatch.setattr(SyncService, "sync_all", sync_all)
    planificateur = module_scheduler.SyncScheduler()
    monkeypatch.setattr(planificateur, "_run_scheduled_exports", AsyncMock())
    await planificateur._run_sync_locked()
    assert sync_all.await_args_list == [call(max_pdl_list_age=module_sync.PDL_LIST_MAX_AGE, morning_now=None)]
