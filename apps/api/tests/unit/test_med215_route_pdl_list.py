"""POST /sync/pdl-list (MED-215) : une liste illisible chez la passerelle répond un 502 explicite, pas un 500."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import HTTPException

from src.adapters.myelectricaldata import RateLimitExceededError, UsagePointsUnreadableError
from src.routers import sync as sync_router
from src.services.sync import GATEWAY_AUTH_REFUSED_MESSAGE, SyncService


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


def erreur_401_passerelle() -> Exception:
    """401 de la passerelle tel que l'adaptateur le propage : HTTPStatusError, ou ValueError chaînée (corps {"error": …})."""
    requete = httpx.Request("GET", "https://gw.test/api/pdl")
    http = httpx.HTTPStatusError("401", request=requete, response=httpx.Response(401, request=requete))
    metier = ValueError("invalid_client: identifiants refusés")
    metier.__cause__ = http
    return metier


@pytest.mark.asyncio
@pytest.mark.parametrize("directe", [True, False], ids=["http", "valueerror-chainee"])
async def test_401_passerelle_donne_502_avec_message_du_planificateur(monkeypatch, directe):
    """Identifiants refusés (MED-200) : message explicite, pas un 500 générique ; 502 et non 401, que l'écran lirait
    comme une session locale expirée."""
    erreur = erreur_401_passerelle()
    erreur = erreur.__cause__ if directe else erreur
    capturee = await route_avec(monkeypatch, erreur)
    assert capturee.status_code == 502
    assert capturee.detail == GATEWAY_AUTH_REFUSED_MESSAGE
    assert "MED_CLIENT_ID" in capturee.detail and "MED_CLIENT_SECRET" in capturee.detail


@pytest.mark.asyncio
async def test_5xx_passerelle_non_masque_en_401(monkeypatch):
    """Un 502 de la passerelle (page HTML du proxy) n'est pas un refus d'identifiants : 502 explicite qui garde
    le statut d'origine (MED-254), jamais le message des identifiants."""
    requete = httpx.Request("GET", "https://gw.test/api/pdl")
    erreur = httpx.HTTPStatusError("Server error '502 Bad Gateway'", request=requete, response=httpx.Response(502, request=requete))
    capturee = await route_avec(monkeypatch, erreur)
    assert capturee.status_code == 502
    assert capturee.detail != GATEWAY_AUTH_REFUSED_MESSAGE
    assert "indisponible" in capturee.detail and "502" in capturee.detail


@pytest.mark.asyncio
async def test_503_json_passerelle_donne_502_avec_message_et_delai(monkeypatch):
    """Enveloppe JSON du répondeur d'erreur de l'ingress (MED-254, issue #281) : le message de l'adaptateur
    (code, message, Retry-After) arrive à l'écran au lieu d'un INTERNAL_ERROR 500."""
    requete = httpx.Request("GET", "https://gw.test/api/pdl")
    http = httpx.HTTPStatusError("503", request=requete, response=httpx.Response(503, request=requete))
    metier = ValueError(
        "HTTP 503 sur GET /pdl : SERVICE_UNAVAILABLE: The MyElectricalData gateway is temporarily unavailable"
        " or overloaded, please retry in a moment (réessayer dans 60 s)"
    )
    metier.__cause__ = http
    capturee = await route_avec(monkeypatch, metier)
    assert capturee.status_code == 502
    assert "SERVICE_UNAVAILABLE" in capturee.detail and "réessayer dans 60 s" in capturee.detail


@pytest.mark.asyncio
async def test_passerelle_injoignable_donne_502(monkeypatch):
    """Erreur réseau ou délai dépassé vers la passerelle : 502 explicite, pas un 500 générique."""
    capturee = await route_avec(monkeypatch, httpx.ConnectError("connexion refusée"))
    assert capturee.status_code == 502 and "indisponible" in capturee.detail


@pytest.mark.asyncio
async def test_erreur_metier_400_non_masquee(monkeypatch):
    """Une erreur métier de la passerelle (4xx hors 401) n'est pas une indisponibilité : elle remonte telle quelle."""
    requete = httpx.Request("GET", "https://gw.test/api/pdl")
    http = httpx.HTTPStatusError("400", request=requete, response=httpx.Response(400, request=requete))
    metier = ValueError("invalid_request: paramètre manquant")
    metier.__cause__ = http
    monkeypatch.setattr(SyncService, "sync_pdl_list", AsyncMock(side_effect=metier))
    with pytest.raises(ValueError):
        await sync_router.sync_pdl_list(MagicMock())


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
