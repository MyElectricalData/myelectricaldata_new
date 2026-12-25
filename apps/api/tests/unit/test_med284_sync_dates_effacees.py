"""Synchro du catalogue client : une date effacée côté passerelle l'est aussi localement (MED-284)."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from src.models.energy_provider import EnergyOffer
from src.services.sync import SyncService

DEBUT = datetime(2025, 7, 31, 22, tzinfo=UTC)
FIN = datetime(2026, 1, 31, 22, 59, 59, tzinfo=UTC)


def synchroniser(distant):
    offre = EnergyOffer(id="o", name="Tarif Bleu", offer_type="BASE", is_active=True, valid_from=DEBUT, valid_to=FIN)
    service = SyncService.__new__(SyncService)
    service.db = AsyncMock()
    change = service._update_offer_fields(offre, {"name": "Tarif Bleu", "offer_type": "BASE", "is_active": True} | distant)
    return change, offre.valid_from, offre.valid_to


@pytest.mark.parametrize(
    ("distant", "attendu"),
    [
        pytest.param({"valid_from": None, "valid_to": None}, (True, None, None), id="dates-nulles"),
        pytest.param({"valid_to": None}, (True, DEBUT, None), id="fin-nulle"),
        # Une passerelle qui n'envoie pas le champ ne dit rien de la date : elle est gardée.
        pytest.param({}, (False, DEBUT, FIN), id="champs-absents"),
        pytest.param({"valid_from": "illisible", "valid_to": FIN.isoformat()}, (False, DEBUT, FIN), id="date-illisible"),
    ],
)
def test_date_effacee_ou_gardee(distant, attendu):
    assert synchroniser(distant) == attendu
