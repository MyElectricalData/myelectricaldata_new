# ruff: noqa: F811
"""Les budgets locaux et la priorité aux jours récents en mode client."""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from src.adapters.enedis_format import build_measure
from src.adapters.myelectricaldata import RateLimitExceededError
from src.models import PDL
from src.models.client_mode import ConsumptionData, DataGranularity, MaxPowerData, ProductionData
from src.services.sync import SyncService
from tests.unit.test_sync_debut_contrat import PRM, db  # noqa: F401

ETAPES = [
    ("consumption_daily", "_sync_consumption_daily"),
    ("consumption_detail", "_sync_consumption_detail"),
    ("max_power", "_sync_consumption_max_power"),
    ("production_daily", "_sync_production_daily"),
    ("production_detail", "_sync_production_detail"),
]


def service_pdl():
    """Construire un PDL ayant les cinq mesures activées."""
    service = SyncService.__new__(SyncService)
    service.db = MagicMock()
    resultat = MagicMock()
    service.db.execute = AsyncMock(return_value=resultat)
    resultat.scalar_one_or_none.return_value = PDL(
        usage_point_id=PRM, user_id="u", is_active=True, has_consumption=True, has_production=True
    )
    service._should_refresh_metadata = AsyncMock(return_value=False)
    for _, nom in ETAPES:
        setattr(service, nom, AsyncMock(return_value=0))
    return service


@pytest.mark.parametrize("raison", ["history_budget", "load_curve_budget"])
@pytest.mark.parametrize("indice", range(5), ids=[cle for cle, _ in ETAPES])
async def test_budget_local_differe_la_mesure_et_continue_le_pdl(raison, indice):
    """Un budget local ne suspend ni le PDL ni ses mesures suivantes."""
    service = service_pdl()
    cle, nom = ETAPES[indice]
    retry_at = datetime.now(UTC) + timedelta(hours=1)
    getattr(service, nom).side_effect = RateLimitExceededError("budget", reason=raison, retry_at=retry_at)

    resultat = await service.sync_pdl(PRM)

    assert resultat[cle].startswith("deferred:")
    assert "retry_at" not in resultat
    assert not any(str(valeur).startswith("rate_limited") for valeur in resultat.values())
    for _, nom_suivant in ETAPES[indice + 1:]:
        getattr(service, nom_suivant).assert_awaited_once_with(PRM)


@pytest.mark.parametrize("indice", range(5), ids=[cle for cle, _ in ETAPES])
async def test_limite_horaire_suspend_les_mesures_suivantes(indice):
    """La limite horaire globale garde son comportement de suspension."""
    service = service_pdl()
    cle, nom = ETAPES[indice]
    retry_at = datetime.now(UTC) + timedelta(hours=1)
    getattr(service, nom).side_effect = RateLimitExceededError("quota", reason="hourly_limit", retry_at=retry_at)

    resultat = await service.sync_pdl(PRM)

    assert resultat[cle].startswith("rate_limited:")
    assert resultat["retry_at"] == retry_at.isoformat()
    for _, nom_suivant in ETAPES[indice + 1:]:
        getattr(service, nom_suivant).assert_not_awaited()


@pytest.mark.parametrize("nature", ["consumption", "production", "max_power"], ids=["conso", "prod", "puissance"])
async def test_premier_bloc_quotidien_finit_aujourdhui(db, nature):
    """Le premier appel quotidien ou de puissance couvre les données les plus récentes."""
    service = SyncService.__new__(SyncService)
    service.db = db
    service.adapter = MagicMock()
    fetch = AsyncMock(return_value={"success": True, "data": None})
    if nature == "max_power":
        service.adapter.get_consumption_max_power = fetch
        await service._sync_consumption_max_power(PRM)
    else:
        modele = ConsumptionData if nature == "consumption" else ProductionData
        await service._sync_energy_data(PRM, nature, DataGranularity.DAILY, 1095, fetch, modele)

    assert fetch.await_count == 3
    assert fetch.await_args_list[0].args[2] == date.today().isoformat()
    assert [appel.args[2] for appel in fetch.await_args_list] == sorted(
        [appel.args[2] for appel in fetch.await_args_list], reverse=True
    )


@pytest.mark.parametrize("nature", ["consumption", "production", "max_power"], ids=["conso", "prod", "puissance"])
async def test_bloc_recent_enregistre_avant_refus_historique(db, nature):
    """Le bloc reçu reste en base après le refus du deuxième bloc."""
    service = SyncService.__new__(SyncService)
    service.db = db
    service.adapter = MagicMock()
    appels = []

    async def fetch(pdl, debut, fin):
        appels.append((debut, fin))
        if len(appels) == 2:
            raise RateLimitExceededError("budget", reason="history_budget", retry_at=datetime.now(UTC) + timedelta(hours=1))
        jour = (date.fromisoformat(fin) - timedelta(days=1)).isoformat()
        point = {"v": "1000", "d": f"{jour} 12:00:00" if nature == "max_power" else jour, "p": "P1D"}
        mesure = build_measure(pdl, debut, fin, [point], grandeur_metier="PROD" if nature == "production" else "CONS", grandeur_physique="PMA" if nature == "max_power" else "EA", unite="VA" if nature == "max_power" else "Wh", pas="P1D")
        return {"success": True, "data": mesure}

    modele = {"consumption": ConsumptionData, "production": ProductionData, "max_power": MaxPowerData}[nature]
    with pytest.raises(RateLimitExceededError):
        if nature == "max_power":
            service.adapter.get_consumption_max_power = fetch
            await service._sync_consumption_max_power(PRM)
        else:
            await service._sync_energy_data(PRM, nature, DataGranularity.DAILY, 1095, fetch, modele)

    lignes = (await db.execute(select(modele))).scalars().all()
    assert len(appels) == 2
    assert len(lignes) == 1
    assert lignes[0].date == date.today() - timedelta(days=1)
