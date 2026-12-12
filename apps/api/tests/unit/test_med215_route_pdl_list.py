"""POST /sync/pdl-list (MED-215) : une liste illisible chez la passerelle répond un 502 explicite, pas un 500."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from src.adapters.myelectricaldata import RateLimitExceededError, UsagePointsUnreadableError
from src.routers import sync as sync_router
from src.services.sync import SyncService


@pytest.fixture(autouse=True)
def local_user(monkeypatch):
    monkeypatch.setattr(sync_router, "get_or_create_local_user", AsyncMock(return_value=MagicMock(id="local-user")))


async def route_avec(monkeypatch, erreur: Exception) -> HTTPException:
    monkeypatch.setattr(SyncService, "sync_pdl_list", AsyncMock(side_effect=erreur))
    with pytest.raises(HTTPException) as caught:
        await sync_router.sync_pdl_list(MagicMock())
    return caught.value


@pytest.mark.asyncio
async def test_liste_illisible_donne_502_explicite(monkeypatch):
    erreur = await route_avec(monkeypatch, UsagePointsUnreadableError("Réponse inattendue de /pdl (code INTERNAL_ERROR)"))
    assert erreur.status_code == 502
    assert "illisible" in erreur.detail and "réessayer" in erreur.detail


@pytest.mark.asyncio
async def test_quota_donne_429(monkeypatch):
    assert (await route_avec(monkeypatch, RateLimitExceededError("q"))).status_code == 429


@pytest.mark.asyncio
async def test_autre_erreur_non_masquee(monkeypatch):
    monkeypatch.setattr(SyncService, "sync_pdl_list", AsyncMock(side_effect=KeyError("data")))
    with pytest.raises(KeyError):
        await sync_router.sync_pdl_list(MagicMock())


@pytest.mark.asyncio
async def test_succes_inchange(monkeypatch):
    monkeypatch.setattr(SyncService, "sync_pdl_list", AsyncMock(return_value=[{"usage_point_id": "1", "action": "updated"}]))
    reponse = await sync_router.sync_pdl_list(MagicMock())
    assert reponse["success"] is True and len(reponse["data"]) == 1
