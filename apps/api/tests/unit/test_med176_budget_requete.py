# ruff: noqa: F811
"""MED-176 : budget PAR REQUÊTE devant la file Enedis.

La borne de file (ENEDIS_QUEUE_MAX_WAIT) ne voit que l'attente dans la file : une requête qui a déjà passé
4 s à attendre une connexion PG puis 6 s dans la file finissait à plus de 10 s (verify du 09/12). L'heure
d'arrivée de la requête est posée par un middleware ASGI pur dans une ContextVar ; reserve() refuse
(queue_full) si temps écoulé + attente estimée + un bloc de la fenêtre dépasse ENEDIS_REQUEST_BUDGET.
Hors requête HTTP (planificateur, jobs), aucun budget : seule la borne de file s'applique.
Commande : cd apps/api && python -m pytest tests/unit/test_med176_budget_requete.py -q
"""

import asyncio
import time
from unittest.mock import AsyncMock

import httpx
import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Route

from src.adapters.enedis import RateLimiter
from src.config import settings
from src.routers import enedis as router
from src.services import request_budget
from src.services.enedis_quota import EnedisRateLimited
from tests.unit import test_enedis_fin_exclue as harnais

cache = harnais.cache
enedis = harnais.enedis


@pytest.fixture
def budget(monkeypatch):
    monkeypatch.setitem(settings.__dict__, "ENEDIS_REQUEST_BUDGET", 6.0)
    return 6.0


def arrivee_il_y_a(secondes: float):
    """Pose l'heure d'arrivée de la requête courante `secondes` plus tôt ; rend le jeton de remise à zéro."""
    return request_budget.mark_request_start(time.monotonic() - secondes)


def test_valeur_par_defaut_du_budget():
    assert settings.ENEDIS_REQUEST_BUDGET == 6.0
    assert isinstance(settings.ENEDIS_REQUEST_BUDGET, float)


def test_requete_ancienne_refusee_meme_file_vide(budget):
    limiteur = RateLimiter(max_calls=5, time_frame=1.0, max_wait=5.0)
    jeton = arrivee_il_y_a(5.5)
    try:
        with pytest.raises(EnedisRateLimited) as refus:
            limiteur.reserve()
        assert refus.value.reason == "queue_full"
        assert limiteur.waiting == 0  # aucune place prise par un refus
    finally:
        request_budget.reset_request_start(jeton)


def test_budget_compte_le_temps_deja_passe_et_l_attente(budget):
    # 15 en attente / 5 par seconde = 3 s estimées, sous la borne de file (5 s)
    limiteur = RateLimiter(max_calls=5, time_frame=1.0, max_wait=5.0)
    limiteur.waiting = 15
    jeton = arrivee_il_y_a(1.5)  # 1,5 + 3 + 1 = 5,5 <= 6 : admis
    try:
        limiteur.reserve()
    finally:
        request_budget.reset_request_start(jeton)
    assert limiteur.waiting == 16

    limiteur.waiting = 15
    jeton = arrivee_il_y_a(2.5)  # 2,5 + 3 + 1 = 6,5 > 6 : refusé, alors que la borne de file aurait admis
    try:
        with pytest.raises(EnedisRateLimited):
            limiteur.reserve()
    finally:
        request_budget.reset_request_start(jeton)
    assert limiteur.waiting == 15


def test_hors_requete_seule_la_borne_de_file_s_applique(budget):
    assert request_budget.request_elapsed() is None
    limiteur = RateLimiter(max_calls=5, time_frame=1.0, max_wait=5.0)
    limiteur.reserve()  # pas de requête HTTP (planificateur) : pas de budget
    limiteur.waiting = 500
    with pytest.raises(EnedisRateLimited):
        limiteur.reserve()


def test_hors_borne_ignore_aussi_le_budget(budget):
    limiteur = RateLimiter(max_calls=5, time_frame=1.0, max_wait=5.0)
    jeton = arrivee_il_y_a(30)
    try:
        limiteur.reserve(bounded=False)  # callback OAuth : attend son tour quoi qu'il arrive
    finally:
        request_budget.reset_request_start(jeton)
    assert limiteur.waiting == 1


def test_budget_nul_desactive(monkeypatch):
    monkeypatch.setitem(settings.__dict__, "ENEDIS_REQUEST_BUDGET", 0.0)
    limiteur = RateLimiter(max_calls=5, time_frame=1.0, max_wait=5.0)
    jeton = arrivee_il_y_a(30)
    try:
        limiteur.reserve()
    finally:
        request_budget.reset_request_start(jeton)
    assert limiteur.waiting == 1


async def test_deux_requetes_concurrentes_ont_chacune_leur_budget(budget):
    limiteur = RateLimiter(max_calls=5, time_frame=1.0, max_wait=5.0)

    async def requete(age: float) -> str:
        request_budget.mark_request_start(time.monotonic() - age)  # contexte propre à la tâche
        await asyncio.sleep(0)
        try:
            limiteur.reserve()
        except EnedisRateLimited:
            return "refus"
        return "admis"

    assert await asyncio.gather(requete(0.1), requete(5.5), requete(0.2)) == ["admis", "refus", "admis"]
    assert request_budget.request_elapsed() is None  # rien ne fuit dans le contexte appelant


async def test_middleware_pose_l_arrivee_a_travers_un_basehttpmiddleware():
    vus: list[float | None] = []

    async def route(request):
        vus.append(request_budget.request_elapsed())
        return JSONResponse({"ok": True})

    class Interne(BaseHTTPMiddleware):  # comme fix_redirect_urls de main.py
        async def dispatch(self, request, call_next):
            return await call_next(request)

    app = Starlette(
        routes=[Route("/x", route)],
        middleware=[Middleware(request_budget.RequestStartMiddleware), Middleware(Interne)],
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        assert (await client.get("/x")).status_code == 200
    assert vus and vus[0] is not None and 0 <= vus[0] < 1
    assert request_budget.request_elapsed() is None


def test_middleware_monte_en_plus_externe_de_l_application():
    from src.main import app

    assert app.user_middleware[0].cls is request_budget.RequestStartMiddleware


async def test_refus_au_deuxieme_appel_d_une_route_multi_appels(enedis, cache, monkeypatch):
    """Deux plages manquantes : la 1re servie, la 2e refusée par le budget = données partielles, pas de 500."""
    await harnais.raw_call(router.get_consumption_detail, harnais.j(6), harnais.j(4), True)  # trou au milieu
    reel = enedis.get_consumption_detail
    reprise = harnais.datetime(2026, 12, 12, 11, 0, tzinfo=harnais.ZoneInfo("UTC"))
    appels = AsyncMock(side_effect=[None, EnedisRateLimited(reprise, reason="queue_full")])

    async def deux_appels(*args, **kwargs):
        if await appels(*args, **kwargs) is None and appels.await_count == 1:
            return await reel(*args, **kwargs)
        raise AssertionError("inatteignable")

    monkeypatch.setattr(enedis, "get_consumption_detail", deux_appels)
    reponse = await harnais.raw_call(router.get_consumption_detail, harnais.j(10), harnais.j(0), True)
    assert appels.await_count == 2
    assert reponse.data
    assert reponse.error.code == "PARTIAL_DATA"
    assert reponse.error.retry_at == reprise
