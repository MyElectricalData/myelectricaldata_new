"""Traitement du refus d'authentification passerelle lors de la synchronisation EcoWatt."""

import logging
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.services.sync import SyncService


@pytest.fixture
def service():
    """Construire un service sans connexion à une base réelle."""
    instance = SyncService.__new__(SyncService)
    instance.db = MagicMock()
    instance.db.execute = AsyncMock()
    instance.db.commit = AsyncMock()
    instance.db.rollback = AsyncMock()
    instance.db.add = MagicMock()
    instance.adapter = MagicMock()
    instance._update_sync_tracker = AsyncMock()
    return instance


def erreur_http(code):
    """Construire une erreur HTTP reconnaissable pour le statut donné."""
    requete = httpx.Request("GET", "https://gw.test/api/ecowatt")
    message = f"Client error '{code} Unauthorized'" if code == 401 else f"HTTP {code}"
    return httpx.HTTPStatusError(message, request=requete, response=httpx.Response(code, request=requete))


def erreur_chainee():
    """Construire un refus dont la cause est une erreur HTTP 401."""
    erreur = ValueError("HTTP 401: invalid credentials")
    erreur.__cause__ = erreur_http(401)
    return erreur


@pytest.mark.parametrize("chaine", [False, True], ids=["direct", "chaine"])
async def test_401_ecowatt_retourne_un_message_actionnable_sans_ecriture(service, chaine):
    """Un refus 401 produit un message EcoWatt utile sans écriture en base."""
    erreur = erreur_chainee() if chaine else erreur_http(401)
    service.adapter.get_ecowatt_forecast = AsyncMock(side_effect=erreur)

    resultat = await service.sync_ecowatt()

    assert service.adapter.get_ecowatt_forecast.await_count == 1
    service.db.add.assert_not_called()
    service.db.commit.assert_not_awaited()
    assert resultat["created"] == resultat["updated"] == 0
    assert len(resultat["errors"]) == 1
    message = resultat["errors"][0]
    assert "MED_CLIENT_ID" in message
    assert "MED_CLIENT_SECRET" in message
    assert "EcoWatt" in message
    assert "pour ce passage" not in message
    assert str(erreur) not in message
    if erreur.__cause__ is not None:
        assert str(erreur.__cause__) not in message


@pytest.mark.parametrize("chaine", [False, True], ids=["direct", "chaine"])
async def test_401_ecowatt_journalise_une_seule_erreur_actionnable(service, caplog, chaine):
    """Un refus 401 produit un seul journal ERROR qui indique le secret à vérifier."""
    service.adapter.get_ecowatt_forecast = AsyncMock(side_effect=erreur_chainee() if chaine else erreur_http(401))

    with caplog.at_level(logging.ERROR, logger="src.services.sync"):
        await service.sync_ecowatt()

    erreurs = [r for r in caplog.records if r.name == "src.services.sync" and r.levelno == logging.ERROR]
    assert len(erreurs) == 1
    assert "MED_CLIENT_SECRET" in erreurs[0].getMessage()


@pytest.mark.parametrize(
    "erreur",
    [erreur_http(500), erreur_http(403), httpx.ReadTimeout("délai")],
    ids=["500", "403", "timeout"],
)
async def test_autres_erreurs_ecowatt_conservent_le_message_initial(service, erreur):
    """Les erreurs autres qu'un refus 401 conservent leur message initial."""
    service.adapter.get_ecowatt_forecast = AsyncMock(side_effect=erreur)

    resultat = await service.sync_ecowatt()

    assert len(resultat["errors"]) == 1
    message = resultat["errors"][0]
    assert message == str(erreur)
    assert "MED_CLIENT_ID" not in message
    assert "MED_CLIENT_SECRET" not in message
