# ruff: noqa: F811
# (fixtures importées de test_med131_quota_horaire puis reçues en argument : le motif pytest habituel)
"""MED-131 revue croisée (Codex) : cinq trouvailles vérifiées dans le code, quatre corrigées.

1. Une rafale autorisée d'un coup attend son tour dans le 5/s : une pause armée entre-temps (429) ou un
   changement d'heure doit valoir pour les appels en attente (`enedis_quota.recheck`).
2. Valkey en panne en cours d'heure : le compteur repart de la dernière valeur connue (pas de zéro) et le
   décompte local est réintégré au retour de Valkey.
3. Écartée (PARTIAL_DATA avec `retry_at` traité comme un succès côté client) : aucune mesure perdue, les plages
   manquantes sont recalculées depuis la base au passage suivant (30 min), la passerelle en pause ne rappelle pas
   Enedis ; pas de changement.
4. Une plage regroupée refusée en 400 (trou avant la mise en service) est scindée en trous séparés : le trou
   valide plus récent est de nouveau servi, comme avant MED-131.
5. Le budget des courbes épuisé (`reason: load_curve_budget`) ne suspend plus toute la synchro du client : seules
   les courbes sont reportées, les autres données et les autres PDL continuent.

Commande : `uv run --frozen python -m pytest tests/unit/test_med131_revue.py`
"""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest

from src.adapters.myelectricaldata import RateLimitExceededError
from src.routers import enedis as router
from src.services import sync as sync_module
from tests.unit import test_enedis_fin_exclue as harnais
from tests.unit.test_enedis_fin_exclue import PRM, j, raw_call, served_days
from tests.unit.test_med131_quota_horaire import (  # noqa: F401
    QUOTIDIEN,
    T0,
    FauxHttp,
    FauxValkey,
    adapter,
    appel,
    fabrique,
    horloge,
    http,
    regler,
    reponse_429,
    stockage,
)
from tests.unit.test_med131_refus_quotidien import remplir_cache
from tests.unit.test_med131_retry_at import make_sync_service
from tests.unit.test_sync_rate_limit_gateway import make_adapter

cache = harnais.cache
enedis = harnais.enedis

CLE = "mesure_synchrone_auto"


class LimiteurBloque:
    """5/s qui ne rend la main qu'à l'ouverture de la porte : toute une rafale attend dedans."""

    def __init__(self) -> None:
        self.porte = asyncio.Event()

    # Interface de RateLimiter depuis MED-176 (réservation synchrone, puis attente de son tour)
    def reserve(self, bounded: bool = True) -> None:
        pass

    def cancel(self) -> None:
        pass

    async def acquire(self, reserved: bool = False) -> None:
        await self.porte.wait()


async def laisser_courir() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


# --- 1. rafale en attente dans le 5/s ------------------------------------------------------------


async def test_une_pause_armee_pendant_l_attente_arrete_les_appels_deja_autorises(adapter, http, horloge, monkeypatch):
    from src.services import enedis_quota
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 1000)
    adapter.rate_limiter = LimiteurBloque()
    rafale = [asyncio.create_task(appel(adapter)) for _ in range(3)]
    await laisser_courir()

    # Un 429 reçu par ailleurs arme la pause alors que les trois appels attendent leur tour
    await enedis_quota._set_pause(CLE, T0 + timedelta(seconds=60), T0)
    adapter.rate_limiter.porte.set()
    resultats = await asyncio.gather(*rafale, return_exceptions=True)

    assert all(isinstance(r, EnedisRateLimited) for r in resultats), resultats
    assert http.urls == [], "aucun appel autorisé avant la pause ne doit partir pendant la pause"


async def test_un_appel_qui_part_apres_l_heure_pleine_compte_dans_la_nouvelle_heure(adapter, http, horloge, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 2)
    adapter.rate_limiter = LimiteurBloque()
    # Deux PDL distincts : deux GET identiques simultanés ne feraient qu'un appel depuis MED-174 (coalesce)
    rafale = [
        asyncio.create_task(adapter._make_request("GET", QUOTIDIEN, headers={}, params={"pointId": f"9999999999999{i}"}))
        for i in range(2)
    ]
    await laisser_courir()

    horloge.avance(minutes=46)  # 11:01 UTC : l'heure de la réservation est passée
    adapter.rate_limiter.porte.set()
    await asyncio.gather(*rafale)
    assert len(http.urls) == 2

    adapter.rate_limiter = LimiteurBloque()
    adapter.rate_limiter.porte.set()
    with pytest.raises(EnedisRateLimited):
        await appel(adapter)
    assert len(http.urls) == 2, "les deux appels partis à 11 h ont consommé le plafond de l'heure 11"


# --- 2. panne de Valkey en cours d'heure ---------------------------------------------------------


async def test_panne_valkey_en_cours_d_heure_repart_de_la_derniere_valeur_connue(http, horloge, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    valkey = FauxValkey()
    monkeypatch.setattr("src.services.cache.cache_service.redis_client", valkey)
    regler(monkeypatch, 5)
    adapter = fabrique(http)
    for _ in range(3):
        await appel(adapter)

    valkey.en_panne = True
    await appel(adapter)
    await appel(adapter)
    with pytest.raises(EnedisRateLimited):
        await appel(adapter)
    assert len(http.urls) == 5, "la panne n'ouvre pas un second plafond complet"


async def test_les_appels_faits_pendant_la_panne_sont_reintegres_dans_valkey(http, horloge, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    valkey = FauxValkey()
    monkeypatch.setattr("src.services.cache.cache_service.redis_client", valkey)
    regler(monkeypatch, 5)
    adapter = fabrique(http)
    for _ in range(3):
        await appel(adapter)
    valkey.en_panne = True
    await appel(adapter)
    await appel(adapter)

    valkey.en_panne = False
    with pytest.raises(EnedisRateLimited):
        await appel(adapter)

    # Valkey avait 3 : les 2 appels de la panne y sont réintégrés ; le refus qui suit est compensé (MED-190)
    assert int(valkey.valeurs["enedis:quota:2026120210:mesure_synchrone_auto"]) == 5
    assert len(http.urls) == 5


async def test_sans_panne_un_compteur_en_avance_sur_valkey_n_est_pas_reintegre(http, horloge, monkeypatch):
    """Garde : un autre processus qui a incrémenté entre-temps ne déclenche aucune réintégration."""
    valkey = FauxValkey()
    monkeypatch.setattr("src.services.cache.cache_service.redis_client", valkey)
    regler(monkeypatch, 50)
    adapter = fabrique(http)
    await appel(adapter)
    valkey.valeurs["enedis:quota:2026120210:mesure_synchrone_auto"] = 20  # autre processus
    await appel(adapter)

    assert int(valkey.valeurs["enedis:quota:2026120210:mesure_synchrone_auto"]) == 21


# --- 4. plage regroupée refusée : chaque trou est redemandé seul --------------------------------

ROUTES_400 = pytest.mark.parametrize(
    "route, prefix",
    [
        ("get_consumption_daily", "consumption:daily"),
        ("get_production_daily", "production:daily"),
        ("get_max_power", "consumption:max_power"),
    ],
    ids=["conso", "prod", "puissance"],
)


@ROUTES_400
async def test_un_trou_avant_la_limite_d_historique_ne_masque_pas_le_trou_recent(enedis, cache, route, prefix):
    """Trou ancien refusé en 400, jours en cache, puis trou récent valide : le récent doit être servi."""
    remplir_cache(cache, prefix, harnais.days(j(10), j(3)))
    enedis.rejected_before = j(10)

    response = await raw_call(getattr(router, route), j(12), j(0), True)

    assert response.success
    assert {j(3), j(2), j(1)} <= set(served_days(response.data)), served_days(response.data)
    assert any(start == j(3) for _, start, _ in enedis.calls), f"le trou récent est redemandé seul : {enedis.calls}"


async def test_erreur_metier_avant_la_mise_en_service_ne_masque_pas_le_trou_recent(enedis, cache):
    """ADAM-ERR0123 rendu en dict pour la plage regroupée : même scission en trous séparés."""
    remplir_cache(cache, "production:daily", harnais.days(j(10), j(3)))
    enedis.activation = j(10)

    response = await raw_call(router.get_production_daily, j(12), j(0), True)

    assert response.success
    assert {j(3), j(2), j(1)} <= set(served_days(response.data)), served_days(response.data)


async def test_une_panne_serveur_ne_multiplie_pas_les_appels(enedis, cache):
    """Garde : seul un 400 scinde la plage ; un 5xx ne démultiplie pas les appels pendant une panne Enedis."""
    remplir_cache(cache, "consumption:daily", harnais.days(j(10), j(3)))
    enedis.failing = True

    await raw_call(router.get_consumption_daily, j(12), j(0), True)

    assert len(enedis.calls) == 1, enedis.calls


def test_split_grouped_range_ne_scinde_qu_un_trou_multiple() -> None:
    manquants = {j(12), j(11), j(3), j(2)}
    assert router.split_grouped_range(j(12), j(1), manquants) == [(j(12), j(10)), (j(3), j(1))]
    assert router.split_grouped_range(j(3), j(1), {j(3), j(2)}) == []


# --- 5. budget des courbes épuisé : le reste de la synchro continue ------------------------------


def test_refus_local_du_budget_courbes_porte_sa_raison() -> None:
    from src.services.enedis_quota import EnedisRateLimited

    reprise = T0 + timedelta(minutes=45)
    detail = router.refusal_detail(EnedisRateLimited(reprise, reason="load_curve_budget"))

    assert detail.code == "ENEDIS_RATE_LIMITED"
    assert detail.reason == "load_curve_budget"
    assert detail.retry_at == reprise


def test_un_429_d_enedis_n_a_pas_de_raison_locale() -> None:
    requete = httpx.Request("GET", "https://gw.ext.prod.api.enedis.fr/x")
    refus = httpx.HTTPStatusError("429", request=requete, response=httpx.Response(429, request=requete))

    assert router.refusal_detail(refus).reason is None
    assert router.refusal_detail(refus, 12).reason is None
    assert router.enedis_refusal_error(403, reason="hourly_limit").reason is None


async def test_batch_courbe_arrete_par_le_budget_porte_sa_raison(enedis, cache, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    async def plafonne(pdl, start, end, token):
        raise EnedisRateLimited(T0 + timedelta(minutes=45), reason="load_curve_budget")

    monkeypatch.setattr(enedis, "get_consumption_detail", plafonne)

    response = await raw_call(router.get_consumption_detail_batch, j(28), j(7), True)

    assert response.error.reason == "load_curve_budget"


async def test_adaptateur_client_lit_la_raison_du_refus() -> None:
    corps = {
        "success": False,
        "data": None,
        "error": {
            "code": "ENEDIS_RATE_LIMITED",
            "message": "Enedis rate limit reached (HTTP 429). Try again later.",
            "retry_at": (T0 + timedelta(minutes=45)).isoformat(),
            "reason": "load_curve_budget",
        },
    }
    adapter = make_adapter(200, corps)

    with pytest.raises(RateLimitExceededError) as erreur:
        await adapter._make_request("GET", f"/enedis/consumption/detail/{PRM}")

    assert erreur.value.reason == "load_curve_budget"


async def test_budget_courbes_epuise_ne_suspend_pas_les_autres_donnees_ni_les_autres_pdl(monkeypatch) -> None:
    monkeypatch.setattr(sync_module, "_quota_blocked_until", None)
    reprise = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=20)
    service = make_sync_service(RateLimitExceededError("x"))
    service.adapter.get_consumption_daily = AsyncMock(return_value={"success": True, "data": None})
    service.adapter.get_consumption_detail = AsyncMock(
        side_effect=RateLimitExceededError("budget", retry_at=reprise, reason="load_curve_budget")
    )
    resultats: dict = {"pdls": {}, "errors": []}

    await service._sync_one(PRM, resultats)

    bilan = resultats["pdls"][PRM]
    assert bilan["consumption_detail"].startswith("deferred:"), bilan
    assert bilan["max_power"].startswith("synced"), "les autres données du PDL continuent"
    assert sync_module._quota_blocked() is False, "les autres PDL ne sont pas suspendus"
    assert resultats["errors"] == []


async def test_garde_le_plafond_de_la_passerelle_suspend_toujours_tout(monkeypatch) -> None:
    monkeypatch.setattr(sync_module, "_quota_blocked_until", None)
    reprise = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=20)
    service = make_sync_service(RateLimitExceededError("x"))
    service.adapter.get_consumption_daily = AsyncMock(return_value={"success": True, "data": None})
    service.adapter.get_consumption_detail = AsyncMock(
        side_effect=RateLimitExceededError("plafond", retry_at=reprise, reason="hourly_limit")
    )

    await service._sync_one(PRM, {"pdls": {}, "errors": []})

    assert sync_module._quota_blocked_until == reprise
