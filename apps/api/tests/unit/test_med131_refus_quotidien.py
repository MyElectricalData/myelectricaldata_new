"""MED-131 étapes 2 et 3 : routes quotidiennes face à un refus Enedis et à des trous de cache.

Les trois routes quotidiennes (`/consumption/daily`, `/production/daily`, `/consumption/max_power`)
appellent Enedis une fois PAR TROU de cache et continuent après un 429 (mesuré en prod le 2026-12-02 :
38 requêtes passerelle pour 1740 appels Enedis dont 870 refusés). Attendu :

- étape 2 : le premier refus (401, 403, 429) arrête tous les appels de la requête, comme MED-115 pour
  `/detail/batch` ; réponse PARTIAL_DATA avec les jours en cache, sinon ENEDIS_RATE_LIMITED
  (429) ou ENEDIS_ACCESS_DENIED (401, 403) ;
- étape 3 : les trous sont regroupés en UNE plage par appel (premier jour manquant jusqu'au dernier + 1),
  plafonnée à 365 jours (limite déjà utilisée par le client local pour la puissance max).

Commande : `uv run --frozen python -m pytest tests/unit/test_med131_refus_quotidien.py`
"""

import pytest

from src.routers import enedis as router
from tests.unit import test_enedis_fin_exclue as harnais
from tests.unit.test_enedis_fin_exclue import PRM, days, j, points_of, raw_call, served_days

cache = harnais.cache
enedis = harnais.enedis

ROUTES = pytest.mark.parametrize(
    "route, prefix, kind",
    [
        ("get_consumption_daily", "consumption:daily", "daily"),
        ("get_production_daily", "production:daily", "prod_daily"),
        ("get_max_power", "consumption:max_power", "power"),
    ],
    ids=["conso", "prod", "puissance"],
)

# J-10 à J-1 : cinq jours en cache, cinq trous répartis en trois plages (J-8 ; J-5 et J-4 ; J-2 et J-1)
EN_CACHE = [j(10), j(9), j(7), j(6), j(3)]
TOUS_LES_JOURS = days(j(10), j(0))


def remplir_cache(cache, prefix: str, jours: list[str]) -> None:
    for jour in jours:
        cache.store[f"{prefix}:{PRM}:{jour}"] = {"v": "1000", "d": jour, "p": "P1D"}


@ROUTES
@pytest.mark.parametrize("statut", [401, 403, 429])
@pytest.mark.parametrize("en_value_error", [False, True], ids=["http", "value_error"])
async def test_refus_arrete_les_appels_au_premier_trou(
    enedis, cache, route, prefix, kind, statut, en_value_error
):
    """Un refus Enedis au premier appel ne doit pas être suivi d'un appel par trou restant."""
    remplir_cache(cache, prefix, EN_CACHE)
    enedis.rejected_before = j(0)
    enedis.rejected_status = statut
    enedis.rejected_as_value_error = en_value_error

    response = await raw_call(getattr(router, route), j(10), j(0), True)

    assert len(enedis.calls) == 1, f"un seul appel avant l'arrêt, reçu {enedis.calls}"
    assert response.success, "les jours en cache restent servis"
    assert response.error is not None and response.error.code == "PARTIAL_DATA"
    assert served_days(response.data) == sorted(EN_CACHE)


@ROUTES
@pytest.mark.parametrize(
    "statut, code",
    [(401, "ENEDIS_ACCESS_DENIED"), (403, "ENEDIS_ACCESS_DENIED"), (429, "ENEDIS_RATE_LIMITED")],
)
async def test_refus_sans_aucune_mesure_rend_le_code_distinct(
    enedis, cache, route, prefix, kind, statut, code
):
    """Sans mesure en cache, le client doit distinguer le refus de quota du refus d'accès (et de NO_DATA)."""
    enedis.rejected_before = j(0)
    enedis.rejected_status = statut

    response = await raw_call(getattr(router, route), j(10), j(0), True)

    assert not response.success
    assert response.error is not None and response.error.code == code


@ROUTES
async def test_un_429_ne_marque_aucun_jour_comme_refuse(enedis, cache, route, prefix, kind):
    """Garde : un 429 est transitoire, il ne doit alimenter aucun cache négatif (jour refusé ou plage en erreur)."""
    remplir_cache(cache, prefix, EN_CACHE)
    enedis.rejected_before = j(0)
    enedis.rejected_status = 429

    await raw_call(getattr(router, route), j(10), j(0), True)

    assert [k for k in cache.store if ":rejected:" in k or ":error:" in k] == []


@ROUTES
async def test_trous_regroupes_en_un_seul_appel(enedis, cache, route, prefix, kind):
    """Trois plages manquantes : un appel de J-8 à J-0 (exclu), sans doublon dans la réponse."""
    remplir_cache(cache, prefix, EN_CACHE)

    response = await raw_call(getattr(router, route), j(10), j(0), True)

    assert response.success, response.error
    assert enedis.calls == [(kind, j(8), j(0))]
    assert served_days(response.data) == sorted(TOUS_LES_JOURS)
    assert len(points_of(response.data)) == len(TOUS_LES_JOURS), "un jour déjà en cache ne doit pas être servi deux fois"


@ROUTES
async def test_regroupement_plafonne_a_365_jours_par_appel(enedis, cache, route, prefix, kind):
    """Deux trous distants de plus de 365 jours : pas de plage unique de 500 jours, mais des appels bornés."""
    debut = 500
    jours = days(j(debut), j(0))
    remplir_cache(cache, prefix, [d for d in jours if d not in (j(debut), j(2))])

    response = await raw_call(getattr(router, route), j(debut), j(0), True)

    assert response.success, response.error
    assert len(enedis.calls) >= 2
    from datetime import date

    for _, appel_debut, appel_fin in enedis.calls:
        assert (date.fromisoformat(appel_fin) - date.fromisoformat(appel_debut)).days <= 365
    demandes = {d for _, appel_debut, appel_fin in enedis.calls for d in days(appel_debut, appel_fin)}
    assert {j(debut), j(2)} <= demandes, "les deux jours manquants doivent tous deux être demandés"
    assert served_days(response.data) == sorted(jours)


@ROUTES
async def test_regroupement_n_ecrase_pas_les_jours_deja_en_cache(enedis, cache, route, prefix, kind):
    """Une plage regroupée couvre des jours en cache : ni marqueur vide ni réécriture, la requête suivante
    ne rappelle pas Enedis et sert tout."""
    remplir_cache(cache, prefix, EN_CACHE)
    avant = {d: cache.store[f"{prefix}:{PRM}:{d}"] for d in EN_CACHE}

    await raw_call(getattr(router, route), j(10), j(0), True)
    if kind != "daily":  # /consumption/daily réécrit les jours renvoyés par Enedis (même valeur), sans perte
        assert {d: cache.store[f"{prefix}:{PRM}:{d}"] for d in EN_CACHE} == avant
    enedis.calls.clear()
    response = await raw_call(getattr(router, route), j(10), j(0), True)

    assert enedis.calls == []
    assert served_days(response.data) == sorted(TOUS_LES_JOURS)


@pytest.mark.parametrize(
    "route, kind", [("get_consumption_detail", "detail"), ("get_production_detail", "prod_detail")], ids=["conso", "prod"]
)
@pytest.mark.parametrize("statut, code", [(429, "ENEDIS_RATE_LIMITED"), (403, "ENEDIS_ACCESS_DENIED")])
async def test_routes_courbe_du_client_rendent_le_code_de_refus(enedis, cache, route, kind, statut, code):
    """Le client local lit /consumption/detail et /production/detail : un refus doit y porter son code,
    pas ENEDIS_ERROR, pour qu'il suspende (MED-131)."""
    enedis.rejected_before = j(0)
    enedis.rejected_status = statut

    response = await raw_call(getattr(router, route), j(7), j(0), True)

    assert not response.success
    assert response.error is not None and response.error.code == code
    assert len(enedis.calls) == 1


async def test_retry_at_d_un_vrai_429_retrouve_sous_le_value_error():
    """L'adaptateur annote le HTTPStatusError d'un 429 Enedis (`retry_at`) ; le routeur la retrouve même
    sous le ValueError « code: description »."""
    from datetime import UTC, datetime

    from tests.unit.test_enedis_fin_exclue import enedis_http_error

    reprise = datetime(2026, 12, 2, 11, 0, tzinfo=UTC)
    erreur = enedis_http_error(429, True)
    erreur.__cause__.retry_at = reprise  # type: ignore[union-attr]

    assert router.enedis_refusal_status(erreur) == 429
    assert router.enedis_refusal_retry_at(erreur) == reprise
    assert router.refusal_detail(erreur).retry_at == reprise


@pytest.mark.parametrize("route", ["get_max_power", "get_production_daily", "get_production_detail"])
async def test_sans_cache_un_refus_garde_son_code(enedis, cache, route):
    """use_cache=false : un 429 (ou le plafond local) rend ENEDIS_RATE_LIMITED, pas ENEDIS_ERROR."""
    enedis.rejected_before = j(0)
    enedis.rejected_status = 429

    response = await raw_call(getattr(router, route), j(7), j(0), False)

    assert not response.success
    assert response.error is not None and response.error.code == "ENEDIS_RATE_LIMITED"
