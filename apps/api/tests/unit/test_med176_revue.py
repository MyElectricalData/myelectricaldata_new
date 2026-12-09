# ruff: noqa: F811
"""MED-176, revue : effets de bord du refus immédiat de file pleine (queue_full).

1. Détection conso/prod d'un PDL (création, fetch-contract) : une sonde refusée par le quota ou la file n'est pas
   un verdict « mesure absente », la valeur enregistrée est gardée (sinon un PDL mixte perd sa production).
2. Callback OAuth : le consentement d'un usager attend son tour au lieu d'être refusé pour file pleine.
Commande : cd apps/api && python -m pytest tests/unit/test_med176_revue.py -q
"""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.adapters.enedis import EnedisAdapter, RateLimiter
from src.routers import pdl as pdl_router
from src.services import enedis_quota
from src.services.enedis_quota import EnedisRateLimited
from tests.unit.test_med131_quota_horaire import QUOTIDIEN, adapter, horloge, http, stockage  # noqa: F401

REPRISE = datetime(2026, 12, 12, 11, 0, tzinfo=UTC)
MESURE = {"grandeur": [{"mesures": []}]}


def refus_de_file() -> EnedisRateLimited:
    return EnedisRateLimited(REPRISE, reason="queue_full")


def refus_403() -> httpx.HTTPStatusError:
    requete = httpx.Request("GET", "https://enedis.test")
    return httpx.HTTPStatusError("403", request=requete, response=httpx.Response(403, request=requete))


def faux_pdl(has_consumption: bool, has_production: bool) -> SimpleNamespace:
    return SimpleNamespace(
        id="pdl-1", usage_point_id="99999999999991", subscribed_power=None, offpeak_hours=None,
        has_consumption=has_consumption, has_production=has_production, activation_date=None,
    )


def fausse_base(pdl: SimpleNamespace) -> MagicMock:
    base = MagicMock()
    base.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=pdl)))
    base.commit = AsyncMock()
    base.refresh = AsyncMock()
    return base


async def fetch_contract(monkeypatch, pdl, conso, prod):
    """fetch-contract avec des sondes conso et prod qui rendent `conso` / `prod` (dict) ou les lèvent (exception)."""
    monkeypatch.setattr(pdl_router, "get_valid_token", AsyncMock(return_value="jeton"))
    monkeypatch.setattr(pdl_router, "apply_contract_to_pdl", lambda *a, **k: None)
    sondes = {"get_consumption_daily": conso, "get_production_daily": prod}
    monkeypatch.setattr(pdl_router.enedis_adapter, "get_contract", AsyncMock(return_value={}))
    for nom, issue in sondes.items():
        mock = AsyncMock(side_effect=issue) if isinstance(issue, BaseException) else AsyncMock(return_value=issue)
        monkeypatch.setattr(pdl_router.enedis_adapter, nom, mock)
    return await pdl_router.fetch_contract_from_enedis(
        pdl_id="pdl-1", current_user=SimpleNamespace(id="u1"), db=fausse_base(pdl)
    )


async def test_pdl_mixte_garde_sa_production_quand_les_deux_sondes_sont_refusees(monkeypatch):
    pdl = faux_pdl(True, True)
    reponse = await fetch_contract(monkeypatch, pdl, refus_de_file(), refus_de_file())
    assert reponse.success
    assert (pdl.has_consumption, pdl.has_production) == (True, True)


async def test_sonde_refusee_garde_sa_valeur_et_l_autre_sonde_decide(monkeypatch):
    pdl = faux_pdl(True, True)
    await fetch_contract(monkeypatch, pdl, MESURE, refus_de_file())
    assert (pdl.has_consumption, pdl.has_production) == (True, True)

    pdl = faux_pdl(False, True)
    await fetch_contract(monkeypatch, pdl, refus_de_file(), MESURE)
    assert (pdl.has_consumption, pdl.has_production) == (False, True)


async def test_vrai_refus_d_enedis_reste_un_verdict(monkeypatch):
    """Un 403 sur la sonde production (service non souscrit) n'est pas un refus de quota : production retirée."""
    pdl = faux_pdl(True, True)
    await fetch_contract(monkeypatch, pdl, MESURE, refus_403())
    assert (pdl.has_consumption, pdl.has_production) == (True, False)


def test_reservation_hors_borne_ne_refuse_jamais():
    limiteur = RateLimiter(max_calls=5, time_frame=1.0, max_wait=0.5)
    limiteur.waiting = 500
    with pytest.raises(EnedisRateLimited):
        limiteur.reserve()
    limiteur.reserve(bounded=False)
    assert limiteur.waiting == 501


async def test_callback_oauth_passe_hors_borne():
    adaptateur = EnedisAdapter()
    adaptateur._make_request = AsyncMock(return_value={"serviceSouscrit": []})  # type: ignore[method-assign]
    await adaptateur.get_usage_points_from_authorization(42, "jeton")
    assert adaptateur._make_request.await_args.kwargs["bounded"] is False


async def test_requete_hors_borne_attend_son_tour_file_pleine(adapter, http, horloge, stockage):
    enedis_quota.reset()
    try:
        adapter.rate_limiter = RateLimiter(max_calls=1, time_frame=10.0, max_wait=0.5)
        adapter.rate_limiter.waiting = 50
        with pytest.raises(EnedisRateLimited):
            await adapter._make_request("GET", QUOTIDIEN)
        adapter.rate_limiter.waiting = 0
        await asyncio.wait_for(adapter._make_request("GET", QUOTIDIEN), timeout=2)
        adapter.rate_limiter.waiting = 50
        appel = asyncio.create_task(adapter._make_request("GET", QUOTIDIEN, bounded=False))
        await asyncio.sleep(0.05)
        assert not appel.done()  # attend son tour (fenêtre de 10 s pleine) au lieu d'être refusé
        appel.cancel()
        with pytest.raises(asyncio.CancelledError):
            await appel
        assert adapter.rate_limiter.waiting == 50
    finally:
        enedis_quota.reset()
