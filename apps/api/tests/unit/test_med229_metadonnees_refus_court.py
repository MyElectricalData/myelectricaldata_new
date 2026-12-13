"""Un refus bref sur une métadonnée bloque actuellement toute la synchronisation du PDL.

La saturation passagère de la passerelle doit différer le contrat ou l'adresse sans
interrompre les mesures ni bloquer les autres PDL. Les quotas longs restent bloquants.
"""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.adapters.myelectricaldata import MyElectricalDataAdapter, RateLimitExceededError
from src.models import PDL
from src.models.client_mode import SyncStatus, SyncStatusType
from src.services import sync as sync_mod
from src.services.sync import SyncService

PRM = "12345678901234"
AUTRE_PRM = "12345678901235"
SUCCES = {"success": True, "data": None}


@pytest.fixture
def service():
    """Préparer les accès à la base et à la passerelle sans remplacer sync_pdl."""
    db = MagicMock()
    resultat = MagicMock()
    resultat.scalar_one_or_none.return_value = None
    resultat.fetchall.return_value = []
    db.execute = AsyncMock(return_value=resultat)
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()
    instance = SyncService.__new__(SyncService)
    instance.db = db
    instance.adapter = MagicMock()
    for nom in (
        "get_contract", "get_address", "get_consumption_daily", "get_consumption_detail",
        "get_consumption_max_power", "get_production_daily", "get_production_detail",
    ):
        setattr(instance.adapter, nom, AsyncMock(return_value=SUCCES))
    instance._should_refresh_metadata = AsyncMock(return_value=True)
    instance._daily_upsert_is_effective = AsyncMock(return_value=False)
    instance._sync_start = AsyncMock(side_effect=lambda upid, dtype, start, end: start)
    instance._find_missing_ranges = AsyncMock(return_value=[(date(2026, 1, 1), date(2026, 1, 3))])
    instance._get_or_create_sync_status = AsyncMock(
        side_effect=lambda upid, dtype, gran: SyncStatus(
            usage_point_id=upid, data_type=dtype, granularity=gran, status=SyncStatusType.PENDING
        )
    )
    return instance


def verifier_bilan_differe(resultat, cle):
    """Vérifier que le refus ne propage pas un blocage de quota."""
    assert resultat[cle].startswith("deferred:")
    assert "retry_at" not in resultat
    assert not any(isinstance(valeur, str) and valeur.startswith("rate_limited:") for valeur in resultat.values())


def verifier_consommation(adapter):
    adapter.get_consumption_daily.assert_awaited()
    adapter.get_consumption_detail.assert_awaited()
    adapter.get_consumption_max_power.assert_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["queue_full", None], ids=["file_pleine", "reprise_proche"])
async def test_contrat_refus_court_differe_et_continue(service, reason):
    reprise = datetime.now(UTC) + timedelta(seconds=2)
    service.adapter.get_contract.side_effect = RateLimitExceededError("quota", reason=reason, retry_at=reprise)

    resultat = await service.sync_pdl(PRM)

    verifier_bilan_differe(resultat, "contract")
    service.adapter.get_address.assert_awaited_once_with(PRM)
    verifier_consommation(service.adapter)


@pytest.mark.asyncio
async def test_adresse_refus_court_differe_et_continue(service):
    reprise = datetime.now(UTC) + timedelta(seconds=1)
    service.adapter.get_address.side_effect = RateLimitExceededError("quota", reason="user_inflight", retry_at=reprise)

    resultat = await service.sync_pdl(PRM)

    assert resultat["contract"] == "success"
    verifier_bilan_differe(resultat, "address")
    verifier_consommation(service.adapter)


@pytest.mark.asyncio
async def test_refus_court_passerelle_http_200_continue_la_consommation(service):
    reprise = datetime.now(UTC) + timedelta(seconds=2)
    refus = {
        "success": False,
        "error": {
            "code": "ENEDIS_RATE_LIMITED",
            "message": "Enedis rate limit reached (HTTP 429). Try again later.",
            "reason": "queue_full",
            "retry_at": reprise.isoformat(),
        },
    }
    adapter = MyElectricalDataAdapter()
    adapter._ensure_authenticated = AsyncMock(return_value="token")
    client = AsyncMock()

    async def repondre(**kwargs):
        reponse = MagicMock()
        reponse.status_code = 200
        reponse.raise_for_status = MagicMock()
        reponse.json.return_value = refus if kwargs["url"].endswith(f"/enedis/contract/{PRM}") else SUCCES
        return reponse

    client.request = AsyncMock(side_effect=repondre)
    adapter.get_client = AsyncMock(return_value=client)
    service.adapter = adapter

    resultat = await service.sync_pdl(PRM)

    verifier_bilan_differe(resultat, "contract")
    urls = [appel.kwargs["url"] for appel in client.request.await_args_list]
    assert any(url.endswith(f"/enedis/consumption/daily/{PRM}") for url in urls)


@pytest.mark.asyncio
async def test_contrat_refus_court_continue_la_production(service):
    service.db.execute.return_value.scalar_one_or_none.return_value = PDL(
        usage_point_id=PRM, user_id="u", is_active=True, has_consumption=True, has_production=True
    )
    reprise = datetime.now(UTC) + timedelta(seconds=2)
    service.adapter.get_contract.side_effect = RateLimitExceededError("quota", reason="queue_full", retry_at=reprise)

    resultat = await service.sync_pdl(PRM)

    service.adapter.get_production_daily.assert_awaited()
    verifier_bilan_differe(resultat, "contract")
    verifier_consommation(service.adapter)


@pytest.mark.asyncio
async def test_sync_all_refus_court_ne_bloque_pas_le_second_pdl(service):
    reprise = datetime.now(UTC) + timedelta(seconds=2)

    async def contrat(upid):
        if upid == PRM:
            raise RateLimitExceededError("quota", reason="queue_full", retry_at=reprise)
        return SUCCES

    service.adapter.get_contract.side_effect = contrat
    service.adapter.get_usage_points = AsyncMock(
        return_value={"usage_points": [{"usage_point_id": PRM}, {"usage_point_id": AUTRE_PRM}]}
    )
    service._sync_all_shared = AsyncMock()

    resultat = await service.sync_all()

    assert not sync_mod._quota_blocked()
    verifier_bilan_differe(resultat["pdls"][PRM], "contract")
    assert resultat["pdls"][AUTRE_PRM]["contract"] == "success"
    assert any(appel.args[0] == AUTRE_PRM for appel in service.adapter.get_consumption_daily.await_args_list)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", [None, "hourly_limit", "enedis_429"], ids=["quotidien", "horaire", "enedis"])
async def test_contrat_refus_long_bloque_la_consommation(service, reason):
    reprise = None if reason is None else datetime.now(UTC) + timedelta(minutes=30)
    erreur = RateLimitExceededError(
        "Rate limit exceeded: Daily rate limit exceeded", reason=reason, retry_at=reprise
    )
    service.adapter.get_contract.side_effect = erreur

    resultat = await service.sync_pdl(PRM)

    assert resultat["contract"].startswith("rate_limited:")
    service.adapter.get_consumption_daily.assert_not_awaited()
    assert resultat["consumption_daily"] == "skipped (rate limited)"
    if reprise is not None:
        assert resultat["retry_at"] == reprise.isoformat()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["hourly_limit", "enedis_429"], ids=["horaire", "enedis"])
async def test_contrat_quota_explicite_proche_de_l_echeance_bloque(service, reason):
    """Une raison de quota explicite l'emporte sur une reprise proche (plafond horaire reçu à hh:59:30)."""
    reprise = datetime.now(UTC) + timedelta(seconds=30)
    service.adapter.get_contract.side_effect = RateLimitExceededError("quota", reason=reason, retry_at=reprise)

    resultat = await service.sync_pdl(PRM)

    assert resultat["contract"].startswith("rate_limited:")
    service.adapter.get_consumption_daily.assert_not_awaited()
    assert resultat["retry_at"] == reprise.isoformat()
