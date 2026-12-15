# ruff: noqa: F811
"""Statut des refus de budget portant sur un historique ancien."""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from sqlalchemy import select

from src.adapters.enedis_format import build_measure
from src.adapters.myelectricaldata import RateLimitExceededError
from src.models.client_mode import ConsumptionData, DataGranularity, MaxPowerData, SyncStatus, SyncStatusType
from src.services.sync import SyncService
from tests.unit.test_sync_debut_contrat import PRM, contract, db  # noqa: F401


async def preparer_synchronisation(db, nature, jours_manquants):
    """Créer un contrat et toutes les mesures présentes dans sa fenêtre."""
    aujourdhui = date.today()
    activation = aujourdhui - timedelta(days=40)
    granularite = DataGranularity.DETAILED if nature == "courbe" else DataGranularity.DAILY
    type_statut = "max_power" if nature == "puissance" else "consumption"
    statut = SyncStatus(
        usage_point_id=PRM,
        data_type=type_statut,
        granularity=granularite,
        status=SyncStatusType.SUCCESS,
        error_count=2,
        last_sync_at=datetime.now(UTC),
    )
    db.add_all([contract(consumption=activation), statut])
    for decalage in range(40):
        jour = activation + timedelta(days=decalage)
        if jour in jours_manquants:
            continue
        if nature == "puissance":
            db.add(MaxPowerData(usage_point_id=PRM, date=jour, value=1000))
        else:
            # La recherche des jours présents utilise les dates distinctes, même pour la courbe.
            db.add(ConsumptionData(
                usage_point_id=PRM, date=jour, granularity=granularite,
                interval_start="00:00" if nature == "courbe" else None, value=1000,
            ))
    await db.commit()
    service = SyncService.__new__(SyncService)
    service.db = db
    service.adapter = MagicMock()
    return service, statut, granularite


async def lancer_synchronisation(service, nature, granularite, fetch):
    """Exécuter la mesure choisie avec la passerelle simulée."""
    if nature == "puissance":
        service.adapter.get_consumption_max_power = fetch
        return await service._sync_consumption_max_power(PRM)
    return await service._sync_energy_data(PRM, "consumption", granularite, 1095, fetch, ConsumptionData)


@pytest.mark.parametrize(
    ("nature", "raison"),
    [("quotidien", "history_budget"), ("courbe", "history_budget"),
     ("courbe", "load_curve_budget"), ("puissance", "history_budget")],
)
async def test_budget_historique_ancien_est_differe(db, nature, raison):
    """Un unique jour ancien refusé laisse la mesure en succès et reporte sa reprise."""
    jour = date.today() - timedelta(days=30)
    service, statut, granularite = await preparer_synchronisation(db, nature, {jour})
    reprise = datetime.now(UTC) + timedelta(hours=1)
    refus = RateLimitExceededError("budget", reason=raison, retry_at=reprise)
    fetch = AsyncMock(side_effect=refus)
    # Rien ne relance la synchro à retry_at : le prochain essai est le passage planifié suivant (revue MED-243)
    planifie = datetime.now(UTC) + timedelta(hours=5)
    service._next_planned_sync_at = lambda: planifie

    with pytest.raises(RateLimitExceededError) as exception:
        await lancer_synchronisation(service, nature, granularite, fetch)

    assert exception.value is refus
    fetch.assert_awaited_once_with(PRM, jour.isoformat(), (jour + timedelta(days=1)).isoformat())
    assert statut.status == SyncStatusType.SUCCESS
    assert statut.error_message.startswith("Historique différé (budget de la passerelle)")
    assert jour.isoformat() in statut.error_message
    assert "reprise aux prochaines synchros" in statut.error_message
    assert reprise.isoformat() in statut.error_message
    assert statut.next_sync_at == planifie
    assert statut.error_count == 2


async def test_jour_recent_recu_avant_budget_historique_differe(db):
    """La réception récente suivie d'un report ancien reste un succès."""
    ancien = date.today() - timedelta(days=30)
    recent = date.today() - timedelta(days=1)
    service, statut, granularite = await preparer_synchronisation(db, "quotidien", {ancien, recent})
    reprise = datetime.now(UTC) + timedelta(hours=1)
    refus = RateLimitExceededError("budget", reason="history_budget", retry_at=reprise)
    mesure = build_measure(
        PRM, recent.isoformat(), date.today().isoformat(),
        [{"v": "1000", "d": recent.isoformat(), "p": "P1D"}],
        grandeur_metier="CONS", grandeur_physique="EA", unite="Wh", pas="P1D",
    )
    fetch = AsyncMock(side_effect=[{"success": True, "data": mesure}, refus])
    planifie = datetime.now(UTC) + timedelta(hours=5)
    service._next_planned_sync_at = lambda: planifie

    with pytest.raises(RateLimitExceededError) as exception:
        await lancer_synchronisation(service, "quotidien", granularite, fetch)

    assert exception.value is refus
    assert fetch.await_args_list == [
        call(PRM, recent.isoformat(), date.today().isoformat()),
        call(PRM, ancien.isoformat(), (ancien + timedelta(days=1)).isoformat()),
    ]
    assert (await db.execute(select(ConsumptionData).where(ConsumptionData.date == recent))).scalar_one().value == 1000
    assert statut.status == SyncStatusType.SUCCESS
    assert statut.error_message.startswith("Historique différé (budget de la passerelle)")
    assert ancien.isoformat() in statut.error_message
    assert "reprise aux prochaines synchros" in statut.error_message
    assert reprise.isoformat() in statut.error_message
    assert statut.next_sync_at == planifie
    assert statut.error_count == 2


@pytest.mark.parametrize("nature", ["quotidien", "puissance"])
@pytest.mark.parametrize("raison", [None, "hourly_limit"])
async def test_quota_global_sur_jour_ancien_reste_en_echec(db, nature, raison):
    """Un quota global reste un échec même si le seul trou est ancien."""
    jour = date.today() - timedelta(days=30)
    service, statut, granularite = await preparer_synchronisation(db, nature, {jour})
    refus = RateLimitExceededError("quota", reason=raison, retry_at=datetime.now(UTC) + timedelta(hours=1))
    fetch = AsyncMock(side_effect=refus)

    with pytest.raises(RateLimitExceededError) as exception:
        await lancer_synchronisation(service, nature, granularite, fetch)

    assert exception.value is refus
    fetch.assert_awaited_once_with(PRM, jour.isoformat(), (jour + timedelta(days=1)).isoformat())
    assert statut.status == SyncStatusType.FAILED


@pytest.mark.parametrize("nature", ["quotidien", "courbe", "puissance"])
@pytest.mark.parametrize("raison", ["history_budget", "load_curve_budget"])
async def test_budget_sur_jour_recent_reste_en_echec(db, nature, raison):
    """Un refus de budget sur J-1 reste un échec et se propage (heures de pointe MED-228 : courbe récente refusée)."""
    jour = date.today() - timedelta(days=1)
    service, statut, granularite = await preparer_synchronisation(db, nature, {jour})
    refus = RateLimitExceededError("budget", reason=raison, retry_at=datetime.now(UTC) + timedelta(hours=1))
    fetch = AsyncMock(side_effect=refus)

    with pytest.raises(RateLimitExceededError) as exception:
        await lancer_synchronisation(service, nature, granularite, fetch)

    assert exception.value is refus
    fetch.assert_awaited_once_with(PRM, jour.isoformat(), (jour + timedelta(days=1)).isoformat())
    assert statut.status == SyncStatusType.FAILED


@pytest.mark.parametrize(
    ("recul", "attendu"),
    [(4, SyncStatusType.SUCCESS), (3, SyncStatusType.FAILED)],
    ids=["fin-J-3-ancien", "fin-J-2-recent"],
)
async def test_frontiere_j3_du_report_historique(db, recul, attendu):
    """Ancien = fin exclue <= aujourd'hui - 3 (classe de la passerelle, ENEDIS_RECENT_DAYS) ; au-delà, échec."""
    jour = date.today() - timedelta(days=recul)
    service, statut, granularite = await preparer_synchronisation(db, "quotidien", {jour})
    refus = RateLimitExceededError("budget", reason="history_budget", retry_at=datetime.now(UTC) + timedelta(hours=1))
    fetch = AsyncMock(side_effect=refus)

    with pytest.raises(RateLimitExceededError):
        await lancer_synchronisation(service, "quotidien", granularite, fetch)

    fetch.assert_awaited_once_with(PRM, jour.isoformat(), (jour + timedelta(days=1)).isoformat())
    assert statut.status == attendu
