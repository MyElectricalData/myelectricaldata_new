"""Repli local, interruption réseau et prochaine échéance de synchronisation."""

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import httpx
import pytest

from src import scheduler as module_scheduler
from src.adapters.myelectricaldata import RateLimitExceededError
from src.models import PDL
from src.models.client_mode import ConsumptionData, DataGranularity, SyncStatus, SyncStatusType
from src.services import sync as module_sync
from src.services.sync import SyncService

PRM = "12345678901234"
PLANNED = datetime(2026, 12, 5, 6, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def quota_libre(monkeypatch):
    monkeypatch.setattr(module_sync, "_quota_blocked_until", None)


@pytest.fixture
def service():
    db = MagicMock()
    resultat = MagicMock()
    resultat.fetchall.return_value = []
    resultat.scalar.return_value = "NULLS NOT DISTINCT"
    resultat.scalar_one_or_none.return_value = None
    db.execute = AsyncMock(return_value=resultat)
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()
    instance = SyncService.__new__(SyncService)
    instance.db = db
    instance.adapter = MagicMock()
    return instance


def erreur_502():
    requete = httpx.Request("GET", "https://gw.test/api/pdl")
    return httpx.HTTPStatusError("HTTP 502", request=requete, response=httpx.Response(502, request=requete))


def preparer(service, jours=21):
    statut = SyncStatus(usage_point_id=PRM, data_type="consumption", granularity=DataGranularity.DETAILED, status=SyncStatusType.PENDING)
    service._get_or_create_sync_status = AsyncMock(return_value=statut)
    service._sync_start = AsyncMock(return_value=date.today() - timedelta(days=jours))
    service._find_missing_ranges = AsyncMock(return_value=[(date.today() - timedelta(days=jours), date.today())])
    return statut


async def energie(service, fetch):
    return await service._sync_energy_data(PRM, "consumption", DataGranularity.DETAILED, 21, fetch, ConsumptionData)


async def test_timeout_liste_replie_sur_pdl_actifs_sans_purge(service):
    actifs = [PDL(usage_point_id=PRM, user_id="u", is_active=True), PDL(usage_point_id="12345678901235", user_id="u", is_active=True)]
    inactif = PDL(usage_point_id="12345678901236", user_id="u", is_active=False)
    service.db.execute.return_value.scalars.return_value.all.return_value = [p.usage_point_id for p in actifs]
    service.adapter.get_usage_points = AsyncMock(side_effect=httpx.ReadTimeout(""))
    service.sync_pdl = AsyncMock(return_value={"usage_point_id": PRM})
    service._sync_all_shared = AsyncMock()
    service.purge_pdl = AsyncMock()
    resultat = await service.sync_all()
    assert service.sync_pdl.await_args_list == [call(p.usage_point_id) for p in actifs]
    assert "is_active" in str(service.db.execute.await_args.args[0])
    erreur = next(e["error"] for e in resultat["errors"] if e["pdl"] is None)
    assert erreur and "timeout" in erreur.lower() and "repli" in erreur.lower()
    assert resultat["success"] is False
    service.db.delete.assert_not_called()
    service.purge_pdl.assert_not_awaited()
    assert all(p.is_active for p in actifs) and inactif.is_active is False


async def test_liste_nominale_ne_consulte_pas_le_repli_local(service):
    service.adapter.get_usage_points = AsyncMock(return_value={"usage_points": [{"usage_point_id": PRM}]})
    service.sync_pdl = AsyncMock(return_value={"usage_point_id": PRM})
    service._sync_all_shared = AsyncMock()
    await service.sync_all()
    service.sync_pdl.assert_awaited_once_with(PRM)
    service.db.execute.assert_not_awaited()


@pytest.mark.parametrize("erreur", [erreur_502(), httpx.ReadTimeout("")], ids=["http_502", "timeout_vide"])
async def test_erreur_reseau_arrete_les_chunks_energie(service, erreur):
    statut = preparer(service)
    fetch = AsyncMock(side_effect=erreur)
    with pytest.raises(type(erreur)):
        await energie(service, fetch)
    fetch.assert_awaited_once()
    assert statut.status == SyncStatusType.FAILED
    assert statut.error_message
    if isinstance(erreur, httpx.HTTPStatusError):
        assert "502" in statut.error_message


async def test_erreur_metier_continue_les_chunks_energie(service):
    preparer(service)
    fetch = AsyncMock(side_effect=ValueError("parse"))
    await energie(service, fetch)
    assert fetch.await_count == 3


async def test_erreur_502_arrete_les_chunks_puissance(service):
    statut = preparer(service, 800)
    service.adapter.get_consumption_max_power = AsyncMock(side_effect=erreur_502())
    with pytest.raises(httpx.HTTPStatusError):
        await service._sync_consumption_max_power(PRM)
    service.adapter.get_consumption_max_power.assert_awaited_once()
    assert statut.status == SyncStatusType.FAILED
    assert "502" in statut.error_message


@pytest.mark.parametrize("cas", ["succes", "http", "metier", "complet"])
async def test_prochaine_echeance_energie(service, monkeypatch, cas):
    statut = preparer(service)
    monkeypatch.setattr(SyncService, "_next_planned_sync_at", lambda self: PLANNED, raising=False)
    if cas == "complet":
        service._find_missing_ranges.return_value = []
    fetch = AsyncMock(return_value={"success": True, "data": []})
    if cas == "http":
        fetch.side_effect = erreur_502()
    elif cas == "metier":
        fetch.side_effect = ValueError("parse")
    if cas == "http":
        with pytest.raises(httpx.HTTPStatusError):
            await energie(service, fetch)
    else:
        await energie(service, fetch)
    assert statut.next_sync_at == PLANNED
    if cas == "metier":
        assert statut.status == SyncStatusType.PARTIAL
    if cas == "complet":
        service.db.commit.assert_awaited()
        assert statut.status == SyncStatusType.SUCCESS


@pytest.mark.parametrize("complet", [False, True], ids=["succes", "complet"])
async def test_prochaine_echeance_puissance(service, monkeypatch, complet):
    statut = preparer(service, 1)
    monkeypatch.setattr(SyncService, "_next_planned_sync_at", lambda self: PLANNED, raising=False)
    service.adapter.get_consumption_max_power = AsyncMock(return_value={"success": True, "data": []})
    if complet:
        monkeypatch.setattr(module_sync, "_missing_ranges", lambda *args: [])
    await service._sync_consumption_max_power(PRM)
    assert statut.next_sync_at == PLANNED
    if complet:
        service.db.commit.assert_awaited()
        assert statut.status == SyncStatusType.SUCCESS


async def test_quota_conserve_sa_propre_echeance(service):
    statut = preparer(service)
    retry_at = datetime.now(UTC) + timedelta(hours=2)
    with pytest.raises(RateLimitExceededError):
        await energie(service, AsyncMock(side_effect=RateLimitExceededError("quota", retry_at=retry_at)))
    assert statut.next_sync_at == retry_at


def test_prochaine_echeance_sans_planificateur_vaut_trente_minutes(service, monkeypatch):
    monkeypatch.setattr(module_scheduler.scheduler, "_scheduler", None)
    avant = datetime.now(UTC)
    resultat = getattr(service, "_next_planned_sync_at")()
    apres = datetime.now(UTC)
    assert resultat.tzinfo is not None and resultat.utcoffset() == timedelta(0)
    assert avant + timedelta(minutes=29) <= resultat <= apres + timedelta(minutes=31)


def test_prochaine_echeance_retient_le_premier_job_de_sync(service, monkeypatch):
    jobs = [SimpleNamespace(id=nom, next_run_time=PLANNED + timedelta(minutes=minutes)) for nom, minutes in [
        ("sync_all_morning", 60), ("sync_all_daytime", 120), ("sync_all_startup", 0), ("run_scheduled_exports", -60)
    ]]
    monkeypatch.setattr(module_scheduler.scheduler, "_scheduler", SimpleNamespace(get_jobs=lambda: jobs))
    assert getattr(service, "_next_planned_sync_at")() == PLANNED


async def test_complet_garde_la_memoire_courbe_non_souscrite(service, monkeypatch):
    """Le chemin « rien ne manque » ne doit pas effacer la mémoire ADAM-ERR0191 (MED-122)."""
    statut = preparer(service)
    marqueur = f"{module_sync.NO_SERVICE_MARKER}{(date.today() - timedelta(days=10)).isoformat()}"
    statut.error_message = marqueur
    statut.last_error_at = datetime.now(UTC)
    service._find_missing_ranges.return_value = []
    monkeypatch.setattr(SyncService, "_next_planned_sync_at", lambda self: PLANNED, raising=False)
    await energie(service, AsyncMock())
    assert statut.error_message == marqueur
    assert statut.status == SyncStatusType.SUCCESS
    assert statut.next_sync_at == PLANNED


async def test_rollback_releit_le_statut_avant_de_compter_les_erreurs(service):
    """Le rollback expire sync_status : sans refresh, lire error_count lèverait MissingGreenlet (revue MED-153)."""
    preparer(service)
    ordre = []
    service.db.rollback = AsyncMock(side_effect=lambda: ordre.append("rollback"))
    service.db.refresh = AsyncMock(side_effect=lambda *_: ordre.append("refresh"))
    with pytest.raises(httpx.ReadTimeout):
        await energie(service, AsyncMock(side_effect=httpx.ReadTimeout("")))
    assert ordre[:2] == ["rollback", "refresh"]


async def test_erreur_de_passerelle_donne_une_erreur_au_bilan_du_pdl(service):
    """Un 502 enregistré en FAILED ne doit pas finir en « synced 0 days » dans le bilan de sync_all."""
    service._should_refresh_metadata = AsyncMock(return_value=False)
    service._sync_consumption_daily = AsyncMock(side_effect=erreur_502())
    for nom in ("_sync_consumption_detail", "_sync_consumption_max_power"):
        setattr(service, nom, AsyncMock(return_value=0))
    resultat = await service.sync_pdl(PRM)
    assert resultat["consumption_daily"].startswith("error:")
    service.sync_pdl = AsyncMock(return_value=resultat)
    bilan = {"pdls": {}, "errors": []}
    await service._sync_one(PRM, bilan)
    assert bilan["errors"] and "consumption_daily" in bilan["errors"][0]["error"]
