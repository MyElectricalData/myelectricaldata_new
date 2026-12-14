"""Un refus bref sur une mesure doit permettre un unique réessai par passage.

Les quotas et budgets restent traités comme auparavant, sans attente supplémentaire.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.adapters.myelectricaldata import RateLimitExceededError
from src.config import settings
from src.models import PDL
from src.models.client_mode import SyncStatus, SyncStatusType
from src.services import sync as sync_mod
from src.services.sync import SyncService

PRM = "12345678901234"
AUTRE_PRM = "12345678901235"
SUCCES = {"success": True, "data": None}


@pytest.fixture(autouse=True)
def quota_reinitialise(monkeypatch):
    monkeypatch.setattr(sync_mod, "_quota_blocked_until", None)


@pytest.fixture
def service():
    """Préparer les accès à la base et à la passerelle sans remplacer sync_pdl."""
    db = MagicMock()
    resultat = MagicMock()
    resultat.scalar_one_or_none.return_value = None
    resultat.fetchall.return_value = []
    db.execute = AsyncMock(return_value=resultat)
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()
    instance = SyncService.__new__(SyncService)
    instance.db = db
    instance.adapter = MagicMock()
    for nom in (
        "get_contract", "get_address", "get_consumption_daily", "get_consumption_detail",
        "get_consumption_max_power", "get_production_daily", "get_production_detail",
    ):
        setattr(instance.adapter, nom, AsyncMock(return_value=SUCCES))
    instance._should_refresh_metadata = AsyncMock(return_value=True)
    instance._daily_upsert_is_effective = AsyncMock(return_value=False)
    instance._sync_start = AsyncMock(side_effect=lambda upid, dtype, start, end: start)
    instance._find_missing_ranges = AsyncMock(return_value=[(date(2026, 1, 1), date(2026, 1, 3))])
    instance.statuts_crees = []

    def creer_statut(upid, dtype, gran):
        statut = SyncStatus(usage_point_id=upid, data_type=dtype, granularity=gran, status=SyncStatusType.PENDING)
        instance.statuts_crees.append(statut)
        return statut

    instance._get_or_create_sync_status = AsyncMock(side_effect=creer_statut)
    return instance


@pytest.fixture
def attente(monkeypatch):
    monkeypatch.setattr(sync_mod, "_short_refusal_retry_enabled", lambda: True, raising=False)
    sommeil = AsyncMock()
    monkeypatch.setattr(sync_mod, "_short_refusal_sleep", sommeil, raising=False)
    return sommeil


def refus(reason="queue_full", secondes=5):
    reprise = None if secondes is None else datetime.now(UTC) + timedelta(seconds=secondes)
    return RateLimitExceededError("quota", reason=reason, retry_at=reprise)


def activer_production(service):
    service.db.execute.return_value.scalar_one_or_none.return_value = PDL(
        usage_point_id=PRM, user_id="u", is_active=True, has_consumption=True, has_production=True
    )


def preparer_sync_all(service, points=(PRM,)):
    service.adapter.get_usage_points = AsyncMock(
        return_value={"usage_points": [{"usage_point_id": point} for point in points]}
    )
    service._sync_all_shared = AsyncMock()


def verifier_bilan(bilan, point, mesure, reason, outcome):
    assert isinstance(bilan["short_refusal_retry"], list)
    assert len(bilan["short_refusal_retry"]) == 1
    entree = bilan["short_refusal_retry"][0]
    assert {cle: entree[cle] for cle in ("usage_point_id", "data_type", "reason", "outcome")} == {
        "usage_point_id": point, "data_type": mesure, "reason": reason, "outcome": outcome,
    }


@pytest.mark.parametrize(
    "mesure,fonction,reason,dtype,granularite",
    [
        ("consumption_daily", "get_consumption_daily", "queue_full", "consumption", "daily"),
        ("consumption_detail", "get_consumption_detail", "queue_full", "consumption", "detailed"),
        ("max_power", "get_consumption_max_power", "user_inflight", "max_power", "daily"),
        ("production_daily", "get_production_daily", "queue_full", "production", "daily"),
        ("production_detail", "get_production_detail", "queue_full", "production", "detailed"),
    ],
)
async def test_mesure_refus_bref_puis_succes(service, attente, mesure, fonction, reason, dtype, granularite):
    activer_production(service)
    # Une seule plage pour la puissance maximale, indépendamment de la date du test.
    service._sync_start.side_effect = lambda upid, type_, start, end: end - timedelta(days=2)
    fetch = getattr(service.adapter, fonction)
    fetch.side_effect = [refus(reason), SUCCES]

    resultat = await service.sync_pdl(PRM)

    attente.assert_awaited_once()
    delai = attente.await_args.args[0]
    assert 3.5 <= delai <= 7.5
    assert 0 <= delai <= 62
    assert fetch.await_count == 2
    assert fetch.await_args_list[0] == fetch.await_args_list[1]
    assert resultat[mesure].startswith("synced ")
    assert "retry_at" not in resultat
    statut = next(s for s in service.statuts_crees if s.data_type == dtype and s.granularity.value == granularite)
    assert statut.status == SyncStatusType.SUCCESS
    assert (statut.error_count or 0) == 0


async def test_reprise_deja_passee_attente_non_negative(service, attente):
    service.adapter.get_consumption_daily.side_effect = [refus(secondes=-5), SUCCES]

    resultat = await service.sync_pdl(PRM)

    attente.assert_awaited_once()
    assert 0 <= attente.await_args.args[0] <= 2
    assert resultat["consumption_daily"].startswith("synced ")


@pytest.mark.parametrize(
    "reason,secondes,report",
    [("hourly_limit", 5, False), ("enedis_429", 5, False),
     ("load_curve_budget", 5, True), ("history_budget", 5, True),
     (None, None, False), ("queue_full", None, False), ("queue_full", 90, False)],
)
async def test_refus_non_eligible_sans_reessai(service, attente, reason, secondes, report):
    service.adapter.get_consumption_daily.side_effect = refus(reason, secondes)

    resultat = await service.sync_pdl(PRM)

    attente.assert_not_awaited()
    service.adapter.get_consumption_daily.assert_awaited_once()
    assert resultat["consumption_daily"].startswith("deferred:" if report else "rate_limited:")


async def test_interrupteur_desactive(service, attente, monkeypatch):
    monkeypatch.setattr(sync_mod, "_short_refusal_retry_enabled", lambda: False, raising=False)
    service.adapter.get_consumption_daily.side_effect = refus()

    resultat = await service.sync_pdl(PRM)

    attente.assert_not_awaited()
    service.adapter.get_consumption_daily.assert_awaited_once()
    assert resultat["consumption_daily"].startswith("rate_limited:")


def test_interrupteur_suit_le_reglage(monkeypatch):
    monkeypatch.setattr(settings, "SYNC_SHORT_REFUSAL_RETRY", False)
    assert sync_mod._short_refusal_retry_enabled() is False
    monkeypatch.setattr(settings, "SYNC_SHORT_REFUSAL_RETRY", True)
    assert sync_mod._short_refusal_retry_enabled() is True


async def test_un_seul_reessai_pour_tous_les_pdl(service, attente):
    preparer_sync_all(service, (PRM, AUTRE_PRM))
    appels = {}

    async def fetch(upid, *args):
        appels[upid] = appels.get(upid, 0) + 1
        if appels[upid] == 1:
            raise refus()
        return SUCCES

    service.adapter.get_consumption_daily.side_effect = fetch
    resultat = await service.sync_all()

    attente.assert_awaited_once()
    assert appels == {PRM: 2, AUTRE_PRM: 1}
    assert resultat["pdls"][PRM]["consumption_daily"].startswith("synced ")
    assert resultat["pdls"][AUTRE_PRM]["consumption_daily"].startswith("rate_limited:")
    verifier_bilan(resultat, PRM, "consumption_daily", "queue_full", "success")


async def test_passages_manuels_reinitialisent_le_budget(service, attente):
    service.adapter.get_consumption_daily.side_effect = [refus(), SUCCES, refus(), SUCCES]

    premier = await service.sync_pdl(PRM)
    second = await service.sync_pdl(PRM)

    assert attente.await_count == 2
    assert service.adapter.get_consumption_daily.await_count == 4
    assert premier["consumption_daily"].startswith("synced ")
    assert second["consumption_daily"].startswith("synced ")


async def test_second_refus_conserve_son_retry_at_et_arrete_la_suite(service, attente):
    preparer_sync_all(service)
    second_refus = refus(secondes=10)
    service.adapter.get_consumption_daily.side_effect = [refus(), second_refus]

    resultat = await service.sync_all()

    attente.assert_awaited_once()
    assert service.adapter.get_consumption_daily.await_count == 2
    pdl = resultat["pdls"][PRM]
    assert pdl["consumption_daily"].startswith("rate_limited:")
    assert pdl["consumption_detail"] == "skipped (rate limited)"
    service.adapter.get_consumption_detail.assert_not_awaited()
    assert pdl["retry_at"] == second_refus.retry_at.isoformat()
    verifier_bilan(resultat, PRM, "consumption_daily", "queue_full", "refused")


async def test_attente_apres_rollback_et_avant_nouveau_fetch(service, attente):
    evenements = []
    service.db.rollback.side_effect = lambda: evenements.append("rollback")
    service.db.commit.side_effect = lambda: evenements.append("commit")
    attente.side_effect = lambda seconds: evenements.append("sleep")

    async def fetch(*args):
        evenements.append("fetch")
        if evenements.count("fetch") == 1:
            raise refus()
        return SUCCES

    service.adapter.get_consumption_daily.side_effect = fetch
    resultat = await service.sync_pdl(PRM)

    assert resultat["consumption_daily"].startswith("synced ")
    position = evenements.index("sleep")
    assert evenements[position - 1] == "rollback"
    assert evenements[position + 1] == "fetch"


async def test_bilan_vide_sans_reessai(service, attente):
    preparer_sync_all(service)
    resultat = await service.sync_all()
    attente.assert_not_awaited()
    assert resultat["short_refusal_retry"] == []


async def test_succes_sync_all_ne_bloque_pas_le_quota_et_journalise(service, attente, caplog):
    preparer_sync_all(service)
    service.adapter.get_consumption_daily.side_effect = [refus(), SUCCES]

    with caplog.at_level(logging.INFO, logger="src.services.sync"):
        resultat = await service.sync_all()

    attente.assert_awaited_once()
    assert resultat["pdls"][PRM]["consumption_daily"].startswith("synced ")
    assert not sync_mod._quota_blocked()
    verifier_bilan(resultat, PRM, "consumption_daily", "queue_full", "success")
    assert any("Refus bref" in ligne.message and "réessai unique" in ligne.message for ligne in caplog.records)


def test_reessai_desactive_par_defaut(monkeypatch):
    """Porte MED-228 (capture du 14/12, 04-07 h UTC) : queue_full > 65 % des appels admis et plafond horaire atteint,
    le réessai est coupé par défaut et ne s'allume qu'avec SYNC_SHORT_REFUSAL_RETRY=true."""
    from src.config.settings import Settings

    monkeypatch.delenv("SYNC_SHORT_REFUSAL_RETRY", raising=False)
    assert Settings.model_fields["SYNC_SHORT_REFUSAL_RETRY"].default is False
    assert Settings().SYNC_SHORT_REFUSAL_RETRY is False
    monkeypatch.setenv("SYNC_SHORT_REFUSAL_RETRY", "true")
    assert Settings().SYNC_SHORT_REFUSAL_RETRY is True


async def test_defaut_sans_reessai_comportement_2_42(service, monkeypatch):
    """Sans réglage, un queue_full sur une mesure garde le comportement d'avant : aucun sommeil, rate_limited."""
    monkeypatch.setattr(settings, "SYNC_SHORT_REFUSAL_RETRY", False)
    sommeil = AsyncMock()
    monkeypatch.setattr(sync_mod, "_short_refusal_sleep", sommeil)
    service.adapter.get_consumption_daily.side_effect = [refus(), SUCCES]

    resultat = await service.sync_pdl(PRM)

    sommeil.assert_not_awaited()
    service.adapter.get_consumption_daily.assert_awaited_once()
    assert resultat["consumption_daily"].startswith("rate_limited:")
