# ruff: noqa: F811
"""MED-176 : file Enedis bornée, refus immédiat et date de reprise avec gigue.

Le refus précède la réservation du quota horaire et les routes le transmettent.
Une borne nulle ou absente conserve le comportement non borné.
Commande : cd apps/api && python -m pytest tests/unit/test_med176_attente_bornee.py -q
"""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from src.adapters.enedis import EnedisAdapter, RateLimiter
from src.config import settings
from src.routers import enedis as router
from src.services import enedis_quota
from src.services.enedis_quota import EnedisRateLimited
from tests.unit import test_enedis_fin_exclue as harnais
from tests.unit.test_med131_quota_horaire import QUOTIDIEN, adapter, horloge, http, stockage  # noqa: F401

cache = harnais.cache
enedis = harnais.enedis


def test_valeurs_par_defaut_de_la_file():
    assert settings.ENEDIS_QUEUE_MAX_WAIT == 5.0
    assert settings.ENEDIS_QUEUE_RETRY_JITTER == 30.0
    assert isinstance(settings.ENEDIS_QUEUE_MAX_WAIT, float)
    assert isinstance(settings.ENEDIS_QUEUE_RETRY_JITTER, float)


def test_adaptateur_transmet_le_budget_au_limiteur(monkeypatch):
    monkeypatch.setitem(settings.__dict__, "ENEDIS_QUEUE_MAX_WAIT", 2.5)
    assert EnedisAdapter().rate_limiter.max_wait == 2.5


async def test_rafale_refuse_immediatement_les_appels_hors_budget():
    max_calls, time_frame, max_wait = 5, 0.2, 0.5
    limiteur = RateLimiter(max_calls=max_calls, time_frame=time_frame, max_wait=max_wait)
    debut = time.monotonic()

    async def appel():
        try:
            await limiteur.acquire()
        except EnedisRateLimited as erreur:
            return erreur, time.monotonic() - debut
        return None, time.monotonic() - debut

    resultats = await asyncio.gather(*(appel() for _ in range(50)), return_exceptions=True)
    assert all(isinstance(resultat, tuple) for resultat in resultats)
    admis = [duree for erreur, duree in resultats if erreur is None]
    refuses = [(erreur, duree) for erreur, duree in resultats if erreur is not None]
    assert max_calls <= len(admis) <= max_calls * (max_wait / time_frame + 2)
    assert refuses
    assert all(erreur.reason == "queue_full" and erreur.status == 429 for erreur, _ in refuses)
    assert all(duree < 0.1 for _, duree in refuses)
    assert all(duree <= max_wait + 0.2 for duree in admis)
    assert time.monotonic() - debut < 2


async def test_reprises_des_refus_sont_utc_bornees_et_reparties(monkeypatch):
    monkeypatch.setitem(settings.__dict__, "ENEDIS_QUEUE_RETRY_JITTER", 10.0)
    max_wait, time_frame = 0.5, 0.2
    limiteur = RateLimiter(max_calls=5, time_frame=time_frame, max_wait=max_wait)
    avant = datetime.now(UTC)
    resultats = await asyncio.gather(*(limiteur.acquire() for _ in range(50)), return_exceptions=True)
    apres = datetime.now(UTC)
    refus = [r for r in resultats if isinstance(r, EnedisRateLimited)]
    assert len(refus) >= 30
    assert all(r.reason == "queue_full" and r.status == 429 for r in refus)
    reprises = [r.retry_at for r in refus]
    assert all(r.tzinfo is not None and r.utcoffset() == timedelta(0) for r in reprises)
    assert all(avant < r <= apres + timedelta(seconds=max_wait + 3 * time_frame + 10) for r in reprises)
    assert len(set(reprises)) >= 5
    assert (max(reprises) - min(reprises)).total_seconds() > 1


@pytest.mark.parametrize("max_wait", [None, 0])
async def test_file_sans_borne_accepte_tous_les_appels(max_wait):
    limiteur = RateLimiter(max_calls=5, time_frame=0.1, max_wait=max_wait)
    resultats = await asyncio.gather(*(limiteur.acquire() for _ in range(20)), return_exceptions=True)
    assert resultats == [None] * 20


async def test_refus_de_file_ne_reserve_pas_le_quota_horaire(adapter, http, horloge, stockage):
    enedis_quota.reset()
    try:
        adapter.rate_limiter = RateLimiter(max_calls=1, time_frame=10.0, max_wait=0.5)
        resultats = await asyncio.wait_for(
            asyncio.gather(
                *(adapter._make_request("GET", QUOTIDIEN, params={"pointId": str(i)}) for i in range(5)),
                return_exceptions=True,
            ),
            timeout=2,
        )
        refus = [r for r in resultats if isinstance(r, EnedisRateLimited)]
        assert len(http.urls) == 1
        assert len(refus) == 4 and all(r.reason == "queue_full" for r in refus)
        assert sum(isinstance(r, dict) for r in resultats) == 1
        cle = "enedis:quota:2026120210:mesure_synchrone_auto"
        compteur = stockage.valeurs if stockage is not None else enedis_quota._counts
        assert int(compteur[cle]) == 1
    finally:
        enedis_quota.reset()


REPRISE = datetime(2026, 12, 12, 11, 0, tzinfo=UTC)


@pytest.mark.parametrize("route", ["get_consumption_detail", "get_max_power"])
async def test_route_mesure_transmet_le_refus_de_file(enedis, cache, monkeypatch, route):
    monkeypatch.setattr(enedis, route, AsyncMock(side_effect=EnedisRateLimited(REPRISE, reason="queue_full")))
    reponse = await harnais.raw_call(getattr(router, route), harnais.j(10), harnais.j(0), True)
    assert not reponse.success
    assert reponse.error.code == "ENEDIS_RATE_LIMITED"
    assert reponse.error.retry_at == REPRISE


@pytest.mark.parametrize("route", ["get_contract", "get_address"])
async def test_route_donnees_client_transmet_le_refus_de_file(enedis, cache, monkeypatch, route):
    monkeypatch.setattr(enedis, route, AsyncMock(side_effect=EnedisRateLimited(REPRISE, reason="queue_full")), raising=False)
    reponse = await getattr(router, route)(
        request=harnais.REQUEST, usage_point_id=harnais.PRM, use_cache=True,
        current_user=harnais.USER, impersonated_user=None, db=None,
    )
    assert not reponse.success
    assert reponse.error.code == "ENEDIS_RATE_LIMITED"
    assert reponse.error.retry_at == REPRISE


async def test_detail_avec_cache_partiel_transmet_la_date_de_reprise(enedis, cache, monkeypatch):
    await harnais.raw_call(router.get_consumption_detail, harnais.j(10), harnais.j(5), True)
    monkeypatch.setattr(
        enedis, "get_consumption_detail", AsyncMock(side_effect=EnedisRateLimited(REPRISE, reason="queue_full"))
    )
    reponse = await harnais.raw_call(router.get_consumption_detail, harnais.j(10), harnais.j(0), True)
    assert reponse.data
    assert reponse.error.code == "PARTIAL_DATA"
    assert reponse.error.retry_at == REPRISE


async def test_place_rendue_quand_l_appel_est_annule_pendant_l_attente():
    """Une réservation qui fuit réduirait la file pour toujours : queue_full permanent jusqu'au redémarrage."""
    limiteur = RateLimiter(max_calls=1, time_frame=0.3, max_wait=0.5)
    await limiteur.acquire()
    en_attente = asyncio.create_task(limiteur.acquire())
    await asyncio.sleep(0.05)
    assert limiteur.waiting == 1
    en_attente.cancel()
    with pytest.raises(asyncio.CancelledError):
        await en_attente
    assert limiteur.waiting == 0
    await asyncio.sleep(0.3)
    await asyncio.wait_for(limiteur.acquire(), timeout=0.5)
    assert limiteur.waiting == 0


async def test_place_rendue_quand_le_quota_horaire_refuse(adapter, http, horloge, stockage, monkeypatch):
    """Refus du plafond horaire (ou annulation) après la réservation dans la file : la place est rendue."""
    adapter.rate_limiter = RateLimiter(max_calls=5, time_frame=1.0, max_wait=0.5)
    monkeypatch.setattr(enedis_quota, "acquire", AsyncMock(side_effect=EnedisRateLimited(REPRISE)))
    # Chaque appel prend un créneau partagé avant le comptage (MED-174) : le repli mémoire ne doit pas le refuser
    monkeypatch.setitem(settings.__dict__, "ENEDIS_FALLBACK_RATE", 1000)
    for _ in range(20):
        with pytest.raises(EnedisRateLimited) as refus:
            await adapter._make_request("GET", QUOTIDIEN)
        assert refus.value.reason == "hourly_limit"
    assert adapter.rate_limiter.waiting == 0
    assert http.urls == []
