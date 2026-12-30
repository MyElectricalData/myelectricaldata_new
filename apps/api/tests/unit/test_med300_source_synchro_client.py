# ruff: noqa: F811
"""La synchronisation du client distingue un champ absent d'une valeur nulle."""

from datetime import date
from unittest.mock import AsyncMock

import pytest

from src.models import EnergyOffer, EnergyProvider
from src.services.sync import SyncService

from .test_med298_conventions_catalogue import sessions as sessions

OFFRE = dict(id="o", provider_id="distant", name="Azur", offer_type="BASE", subscription_price=15, base_price=0.2)
SOURCE = dict(source_url="https://example.test/prix", source_read_on="2025-12-01", source_sha256="ab" * 32)
LOCALE = SOURCE | {"source_read_on": date(2025, 12, 1)}
VIDE = dict.fromkeys(SOURCE)


@pytest.mark.parametrize("champs,attendu", [(SOURCE, LOCALE), ({}, VIDE)], ids=["connue", "ancienne-passerelle"])
def test_creation_depuis_la_passerelle(champs, attendu):
    service = SyncService.__new__(SyncService)
    offre = service._create_offer_from_remote(OFFRE | champs, "local")
    assert {cle: getattr(offre, cle) for cle in SOURCE} == attendu


@pytest.mark.parametrize(("champs", "modification"), [
    pytest.param({}, {}, id="ancienne-passerelle"),
    pytest.param(SOURCE, {}, id="identique"),
    pytest.param({"source_read_on": "inconnue"}, {}, id="date-illisible"),
    pytest.param({"source_read_on": "2025-12-02"}, {"source_read_on": date(2025, 12, 2)}, id="date-seule"),
    pytest.param({"source_sha256": "cd" * 32}, {"source_sha256": "cd" * 32}, id="empreinte-seule"),
    pytest.param({"source_url": "https://example.test/b"}, {"source_url": "https://example.test/b"}, id="adresse-seule"),
    pytest.param({"source_sha256": None}, {"source_sha256": None}, id="empreinte-effacee"),
    pytest.param(VIDE, VIDE, id="tout-efface"),
])
async def test_source_et_compteurs_du_catalogue(sessions, champs, modification):
    async with sessions.begin() as db:
        db.add(EnergyProvider(id="local", name="EDF"))
        await db.flush()
        offre = EnergyOffer(**(OFFRE | {"provider_id": "local"}))
        for cle, valeur in LOCALE.items():
            setattr(offre, cle, valeur)
        db.add(offre)

    service = SyncService.__new__(SyncService)
    service.adapter = AsyncMock()
    service.adapter.get_energy_providers.return_value = {"data": [{"id": "distant", "name": "EDF"}]}
    service.adapter.get_energy_offers.return_value = {"success": True, "data": [OFFRE | champs]}
    async with sessions() as service.db:
        bilan = await service.sync_energy_offers()
    assert not bilan["errors"], bilan
    assert (bilan["updated"], bilan["unchanged"]) == ((1, 0) if modification else (0, 1))
    async with sessions() as db:
        offre = await db.get(EnergyOffer, "o")
        assert {cle: getattr(offre, cle) for cle in SOURCE} == LOCALE | modification
