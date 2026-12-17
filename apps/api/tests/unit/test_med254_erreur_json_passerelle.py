import re
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from src.adapters.myelectricaldata import RateLimitExceededError
from src.models.client_mode import SyncStatusType
from src.services.sync import SyncService, _is_gateway_unavailable

from . import test_med153_adapter_5xx as _adapter_5xx, test_med153_sync_resilience as _sync_resilience
from .test_med153_adapter_5xx import installer
from .test_med153_sync_resilience import PLANNED, energie, preparer

# Fixtures partagées : réexposées au niveau du module pour que pytest les trouve
adaptateur = _adapter_5xx.adaptateur
quota_libre = _sync_resilience.quota_libre
service = _sync_resilience.service


MESSAGE_SATURATION = "La passerelle est temporairement saturee, reessayez dans un instant"


def installer_enveloppe(adaptateur, statut, code, message, retry_after=None):
    corps = {"success": False, "error": {"code": code, "message": message}}
    entetes = {} if retry_after is None else {"Retry-After": retry_after}
    installer(adaptateur, lambda request: httpx.Response(statut, json=corps, headers=entetes))


@pytest.mark.parametrize("statut", [502, 503, 504])
async def test_saturation_indique_le_delai_de_reprise(adaptateur, statut):
    installer_enveloppe(adaptateur, statut, "SERVICE_UNAVAILABLE", MESSAGE_SATURATION, "60")
    with pytest.raises(ValueError) as exc:
        await adaptateur.get_usage_points()
    assert _is_gateway_unavailable(exc.value)
    assert str(exc.value) == f"HTTP {statut} sur GET /pdl : SERVICE_UNAVAILABLE: {MESSAGE_SATURATION} (réessayer dans 60 s)"


async def test_erreur_interne_conserve_le_statut_et_le_message(adaptateur):
    installer_enveloppe(adaptateur, 500, "INTERNAL_ERROR", "An internal error occurred")
    with pytest.raises(ValueError) as exc:
        await adaptateur.get_usage_points()
    assert _is_gateway_unavailable(exc.value)
    assert str(exc.value) == "HTTP 500 sur GET /pdl : INTERNAL_ERROR: An internal error occurred"


@pytest.mark.parametrize("retry_after", [None, "Wed, 21 Oct 2026 07:28:00 GMT"], ids=["absent", "date_http"])
async def test_saturation_sans_delai_entier_conserve_le_message(adaptateur, retry_after):
    installer_enveloppe(adaptateur, 503, "SERVICE_UNAVAILABLE", MESSAGE_SATURATION, retry_after)
    with pytest.raises(ValueError) as exc:
        await adaptateur.get_usage_points()
    assert str(exc.value) == f"HTTP 503 sur GET /pdl : SERVICE_UNAVAILABLE: {MESSAGE_SATURATION}"


async def test_requete_invalide_conserve_le_message_metier(adaptateur):
    installer_enveloppe(adaptateur, 400, "BAD_REQUEST", "pdl invalide")
    with pytest.raises(ValueError) as exc:
        await adaptateur.get_usage_points()
    assert not _is_gateway_unavailable(exc.value)
    assert str(exc.value) == "BAD_REQUEST: pdl invalide"


async def test_quota_conserve_le_delai_de_reprise(adaptateur):
    installer_enveloppe(adaptateur, 429, "RATE_LIMIT_EXCEEDED", "Quota atteint", "120")
    with pytest.raises(RateLimitExceededError) as exc:
        await adaptateur.get_usage_points()
    assert exc.value.retry_after == 120


@pytest.mark.usefixtures("quota_libre")
async def test_saturation_arrete_les_chunks_energie(adaptateur, service, monkeypatch):
    installer_enveloppe(adaptateur, 503, "SERVICE_UNAVAILABLE", MESSAGE_SATURATION, "60")
    with pytest.raises(ValueError) as exc:
        await adaptateur.get_usage_points()

    statut = preparer(service)
    monkeypatch.setattr(SyncService, "_next_planned_sync_at", lambda self: PLANNED)
    fetch = AsyncMock(side_effect=exc.value)
    with pytest.raises(ValueError):
        await energie(service, fetch)
    fetch.assert_awaited_once()
    assert statut.status == SyncStatusType.FAILED
    assert statut.next_sync_at == PLANNED
    assert "503" in statut.error_message
    assert "SERVICE_UNAVAILABLE" in statut.error_message
    assert "{'code'" not in statut.error_message


def test_api_reserve_les_statuts_passerelle_au_mode_client():
    src = Path(__file__).resolve().parents[2] / "src"
    motif = re.compile(r"status_code\s*=\s*50[234]\b|HTTP_50[234]_|HTTPException\(\s*50[234]\b")
    fichiers = {
        chemin.relative_to(src).as_posix()
        for chemin in src.rglob("*.py")
        if motif.search(chemin.read_text(encoding="utf-8"))
    }
    fautifs = fichiers - {"routers/sync.py", "routers/accounts_client.py"}
    assert not fautifs, (
        f"{', '.join(sorted(fautifs))} : un 502/503/504 émis par l'API serait masqué "
        "par custom-http-errors de l'ingress (MED-254)"
    )
