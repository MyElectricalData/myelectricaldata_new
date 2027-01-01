"""Issue #234 (MED-143) : la synchro d'un PDL production seule ne demande pas la consommation

Un PDL production seule porte has_consumption=False. `SyncService.sync_pdl` lançait pourtant la
consommation quotidienne, la courbe de charge et la puissance maximale (environ 10 requêtes Enedis
inutiles par synchro, trois ans de consommation redemandés), alors que la production, elle, était déjà
conditionnée à has_production. La consommation suit désormais has_consumption.

Un PDL absent de la base reste synchronisé en consommation : c'est le défaut du modèle (True) et de
`sync.py` (`remote.get("has_consumption", True)`), et le cas du test de quota de la passerelle.

Les étapes `_sync_*` sont des doublures : le test porte sur la décision de `sync_pdl` (quoi lancer),
pas sur ce que chaque étape fait d'Enedis. Le PDL est lu par les vraies requêtes de `sync_pdl`.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.services.sync import SyncService

PRM = "12345678901234"
CONSUMPTION_STEPS = ("_sync_consumption_daily", "_sync_consumption_detail", "_sync_consumption_max_power")
PRODUCTION_STEPS = ("_sync_production_daily", "_sync_production_detail")


def pdl_row(consumption: bool, production: bool, active: bool = True) -> SimpleNamespace:
    """PDL tel que le rend la base, avec les drapeaux demandés"""
    return SimpleNamespace(
        usage_point_id=PRM, is_active=active, shared_owner_id=None, has_consumption=consumption, has_production=production
    )


def make_service(pdl: SimpleNamespace | None) -> SyncService:
    """Service dont la base rend `pdl` (None = PDL absent) à chaque lecture, étapes de synchro en doublures"""
    result = MagicMock()
    result.scalar_one_or_none.return_value = pdl
    db = MagicMock()
    db.execute = AsyncMock(return_value=result)

    service = SyncService.__new__(SyncService)
    service.db = db
    service.adapter = MagicMock()
    service._should_refresh_metadata = AsyncMock(return_value=False)  # type: ignore[method-assign]
    for step in CONSUMPTION_STEPS + PRODUCTION_STEPS:
        setattr(service, step, AsyncMock(return_value=3))
    return service


def awaited(service: SyncService, steps: tuple[str, ...]) -> list[str]:
    return [step for step in steps if getattr(service, step).await_count > 0]


@pytest.mark.asyncio
async def test_pdl_production_seule_ne_demande_aucune_consommation() -> None:
    service = make_service(pdl_row(consumption=False, production=True))

    result = await service.sync_pdl(PRM)

    assert awaited(service, CONSUMPTION_STEPS) == []
    assert result["consumption_daily"] == "skipped (no consumption)"
    assert result["consumption_detail"] == "skipped (no consumption)"
    assert result["max_power"] == "skipped (no consumption)"


@pytest.mark.asyncio
async def test_pdl_production_seule_synchronise_toujours_sa_production() -> None:
    """Garde-fou : couper la consommation ne doit pas couper la production du même PDL"""
    service = make_service(pdl_row(consumption=False, production=True))

    result = await service.sync_pdl(PRM)

    assert awaited(service, PRODUCTION_STEPS) == list(PRODUCTION_STEPS)
    assert result["production_daily"] == "synced 3 days"
    assert result["production_detail"] == "synced 3 intervals"


@pytest.mark.asyncio
async def test_pdl_consommation_seule_reste_synchronise_en_consommation() -> None:
    """Témoin : has_consumption=True, la consommation est demandée comme avant, la production non"""
    service = make_service(pdl_row(consumption=True, production=False))

    result = await service.sync_pdl(PRM)

    assert awaited(service, CONSUMPTION_STEPS) == list(CONSUMPTION_STEPS)
    assert awaited(service, PRODUCTION_STEPS) == []
    assert result["consumption_daily"] == "synced 3 days"
    assert result["consumption_detail"] == "synced 3 intervals"
    assert result["max_power"] == "synced 3 days"
    assert result["production_daily"] == "skipped (no production)"


@pytest.mark.asyncio
async def test_pdl_consommation_et_production_demande_les_deux() -> None:
    service = make_service(pdl_row(consumption=True, production=True))

    await service.sync_pdl(PRM)

    assert awaited(service, CONSUMPTION_STEPS) == list(CONSUMPTION_STEPS)
    assert awaited(service, PRODUCTION_STEPS) == list(PRODUCTION_STEPS)


@pytest.mark.asyncio
async def test_pdl_absent_de_la_base_reste_synchronise_en_consommation() -> None:
    """Témoin : sans ligne PDL, la consommation est active par défaut (défaut du modèle, de sync.py et du test de quota)"""
    service = make_service(None)

    result = await service.sync_pdl(PRM)

    assert awaited(service, CONSUMPTION_STEPS) == list(CONSUMPTION_STEPS)
    assert result["consumption_daily"] == "synced 3 days"
    assert result["production_daily"] == "skipped (no production)"


@pytest.mark.asyncio
async def test_pdl_inactif_garde_son_motif_d_abandon() -> None:
    """Témoin : un PDL inactif sans consommation reste « inactif », la garde has_consumption ne masque pas ce motif"""
    service = make_service(pdl_row(consumption=False, production=True, active=False))

    result = await service.sync_pdl(PRM)

    assert result["consumption_daily"] == "skipped (inactive PDL)"
    assert awaited(service, CONSUMPTION_STEPS + PRODUCTION_STEPS) == []
