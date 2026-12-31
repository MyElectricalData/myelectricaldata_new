"""MED-208 : compter les créations et modifications du refresh Tempo client."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.routers import tempo
from src.services import sync


@pytest.mark.parametrize(
    ("compteurs", "attendu"),
    [
        ({"created": 2, "updated": 1, "unchanged": 5, "errors": []}, 3),
        ({"created": 0, "updated": 0, "unchanged": 7, "errors": []}, 0),
    ],
)
async def test_refresh_client_compte_les_jours_crees_et_modifies(monkeypatch, compteurs, attendu):
    class FauxSyncService:
        def __init__(self, db):
            self.db = db

        async def sync_tempo(self):
            return compteurs

    invalidation = AsyncMock()
    monkeypatch.setattr(tempo.settings, "SERVER_MODE", False)
    monkeypatch.setattr(sync, "SyncService", FauxSyncService)
    monkeypatch.setattr(tempo.days_cache, "ainvalidate", invalidation)

    resultat = await tempo.refresh_tempo_cache(current_user=SimpleNamespace(id="admin", email="x@y"), db=object())

    assert resultat.success is True
    assert resultat.data["updated_count"] == attendu
    assert str(attendu) in resultat.data["message"]
    invalidation.assert_awaited_once()
