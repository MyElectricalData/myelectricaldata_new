"""MED-131 étapes 5 et 7 : l'heure de reprise (`retry_at`) va d'Enedis jusqu'au client local.

Contrat posé par ces tests :

- `EnedisRateLimited(retry_at, reason="hourly_limit")` (src/services/enedis_quota.py) est reconnu comme un
  refus 429 par `enedis_refusal_status` (routers/enedis.py).
- `ErrorDetail.retry_at: Optional[datetime]` (schemas/responses.py) ; `enedis_refusal_error(status, cached_count,
  retry_at=None)` le renseigne pour ENEDIS_RATE_LIMITED et PARTIAL_DATA ; les batchs et les routes quotidiennes
  le propagent depuis l'exception qui a arrêté la requête.
- Côté client local : une réponse 200 de la passerelle portant `ENEDIS_RATE_LIMITED` lève
  `RateLimitExceededError` (jusqu'ici seul RATE_LIMIT_EXCEEDED, le quota par compte, était reconnu), avec
  `.retry_at` (aware, lu dans `error.retry_at`) ; `sync_all` suspend alors jusqu'à `retry_at` et non jusqu'à
  minuit UTC. Sans `retry_at`, minuit UTC reste la règle (quota journalier par compte). Le préfixe
  `ADAM-ERR0191` (MED-122, courbe non souscrite) n'est pas touché.

Commande : `uv run --frozen python -m pytest tests/unit/test_med131_retry_at.py`
"""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.adapters.myelectricaldata import RateLimitExceededError
from src.models.client_mode import SyncStatus, SyncStatusType
from src.routers import enedis as router
from src.schemas.responses import ErrorDetail
from src.services import sync as sync_module
from src.services.sync import SyncService, _next_midnight_utc
from tests.unit import test_enedis_fin_exclue as harnais
from tests.unit.test_enedis_fin_exclue import PRM, j, raw_call
from tests.unit.test_sync_rate_limit_gateway import make_adapter

cache = harnais.cache
enedis = harnais.enedis

REPRISE = datetime(2026, 12, 2, 11, 0, 0, tzinfo=UTC)


def test_error_detail_porte_une_heure_de_reprise_facultative() -> None:
    assert ErrorDetail(code="X", message="m").retry_at is None
    assert ErrorDetail(code="X", message="m", retry_at=REPRISE).retry_at == REPRISE


def test_enedis_refusal_error_renseigne_retry_at() -> None:
    refus = router.enedis_refusal_error(429, retry_at=REPRISE)
    assert refus.code == "ENEDIS_RATE_LIMITED"
    assert refus.retry_at == REPRISE

    partiel = router.enedis_refusal_error(429, 12, retry_at=REPRISE)
    assert partiel.code == "PARTIAL_DATA"
    assert partiel.retry_at == REPRISE

    assert router.enedis_refusal_error(403).retry_at is None


def test_le_court_circuit_local_est_un_refus_429() -> None:
    from src.services.enedis_quota import EnedisRateLimited

    assert router.enedis_refusal_status(EnedisRateLimited(REPRISE)) == 429


# --- côté passerelle : le refus local arrête la requête et dit quand revenir --------------------


async def test_route_quotidienne_arretee_par_le_plafond_local_donne_l_heure_de_reprise(enedis, cache, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    async def plafonne(pdl, start, end, token):
        enedis.calls.append(("daily", start, end))
        raise EnedisRateLimited(REPRISE)

    monkeypatch.setattr(enedis, "get_consumption_daily", plafonne)

    response = await raw_call(router.get_consumption_daily, j(10), j(0), True)

    assert len(enedis.calls) == 1
    assert not response.success
    assert response.error.code == "ENEDIS_RATE_LIMITED"
    assert response.error.retry_at == REPRISE


@pytest.mark.parametrize("nature", ["consumption", "production"])
async def test_batch_arrete_par_le_plafond_local_donne_l_heure_de_reprise(enedis, cache, monkeypatch, nature):
    from src.services.enedis_quota import EnedisRateLimited

    async def plafonne(pdl, start, end, token):
        enedis.calls.append((nature, start, end))
        raise EnedisRateLimited(REPRISE, reason="load_curve_budget")

    monkeypatch.setattr(enedis, f"get_{nature}_detail", plafonne)

    response = await raw_call(getattr(router, f"get_{nature}_detail_batch"), j(28), j(7), True)

    assert len(enedis.calls) == 1, "le budget épuisé arrête aussi les semaines suivantes"
    assert not response.success
    assert response.error.code == "ENEDIS_RATE_LIMITED"
    assert response.error.retry_at == REPRISE


# --- côté client local ------------------------------------------------------------------------


def corps_enedis_rate_limited(retry_at: str | None) -> dict:
    erreur = {"code": "ENEDIS_RATE_LIMITED", "message": "Enedis rate limit reached (HTTP 429). Try again later."}
    if retry_at:
        erreur["retry_at"] = retry_at
    return {"success": False, "data": None, "error": erreur}


async def test_adaptateur_client_leve_sur_enedis_rate_limited_avec_l_heure_de_reprise() -> None:
    adapter = make_adapter(200, corps_enedis_rate_limited(REPRISE.isoformat()))

    with pytest.raises(RateLimitExceededError) as erreur:
        await adapter._make_request("GET", f"/enedis/consumption/detail/{PRM}")

    assert erreur.value.retry_at == REPRISE


async def test_adaptateur_client_leve_sur_enedis_rate_limited_sans_heure() -> None:
    adapter = make_adapter(200, corps_enedis_rate_limited(None))

    with pytest.raises(RateLimitExceededError) as erreur:
        await adapter._make_request("GET", f"/enedis/consumption/detail/{PRM}")

    # Passerelle d'avant MED-131 : pas d'heure annoncee, le client reprend a l'heure pleine (quota horaire
    # d'Enedis) et non a minuit UTC (revue verify)
    retry_at = erreur.value.retry_at
    assert retry_at is not None
    assert retry_at.minute == 0 and retry_at.second == 0
    assert 0 < (retry_at - datetime.now(UTC)).total_seconds() <= 3600


def make_sync_service(erreur: RateLimitExceededError) -> SyncService:
    db = MagicMock()
    exec_result = MagicMock()
    exec_result.scalar_one_or_none.return_value = None
    exec_result.fetchall.return_value = []
    db.execute = AsyncMock(return_value=exec_result)
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()

    service = SyncService.__new__(SyncService)
    service.db = db
    service.adapter = MagicMock()
    service._should_refresh_metadata = AsyncMock(return_value=False)
    service._daily_upsert_is_effective = AsyncMock(return_value=False)
    service._find_missing_ranges = AsyncMock(return_value=[(date(2026, 1, 1), date(2026, 1, 3))])
    service._get_or_create_sync_status = AsyncMock(
        side_effect=lambda upid, dtype, gran: SyncStatus(
            usage_point_id=upid, data_type=dtype, granularity=gran, status=SyncStatusType.PENDING
        )
    )
    service.adapter.get_consumption_daily = AsyncMock(side_effect=erreur)
    service.adapter.get_consumption_detail = AsyncMock(return_value={"success": True, "data": None})
    service.adapter.get_consumption_max_power = AsyncMock(return_value={"success": True, "data": None})
    return service


async def test_sync_suspendue_jusqu_a_l_heure_de_reprise_et_non_jusqu_a_minuit(monkeypatch) -> None:
    monkeypatch.setattr(sync_module, "_quota_blocked_until", None)
    reprise = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=31)
    service = make_sync_service(RateLimitExceededError("ENEDIS_RATE_LIMITED", retry_at=reprise))

    await service._sync_one(PRM, {"pdls": {}, "errors": []})

    assert sync_module._quota_blocked_until == reprise
    assert sync_module._quota_blocked() is True


async def test_garde_quota_par_compte_sans_heure_reste_bloque_jusqu_a_minuit_utc(monkeypatch) -> None:
    """Garde : le quota journalier de la passerelle (RATE_LIMIT_EXCEEDED) n'a pas d'heure de reprise."""
    monkeypatch.setattr(sync_module, "_quota_blocked_until", None)
    service = make_sync_service(RateLimitExceededError("quota"))

    await service._sync_one(PRM, {"pdls": {}, "errors": []})

    assert sync_module._quota_blocked_until == _next_midnight_utc()
