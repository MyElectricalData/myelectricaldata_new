# ruff: noqa: F811
# (fixtures importées du harnais de test_enedis_fin_exclue puis reçues en argument : le motif pytest habituel)
"""MED-228 revue croisée (Codex) : un trou ancien refusé en pointe ne doit pas masquer J-1.

Les routes de courbe non-batch (`/consumption/detail`, `/production/detail`) parcouraient les plages manquantes du
plus ancien au plus récent et s'arrêtaient au premier refus de quota. En pointe, l'historique est TOUJOURS refusé
(levier A) : une requête qui couvre un vieux trou, des jours en cache et J-1 manquant n'aurait jamais demandé J-1.
Comme le quotidien (`cached_daily_points`) et les routes batch, elles partent désormais du plus récent.

Commande : `python -m pytest tests/unit/test_med228_revue.py`
"""

from datetime import UTC, datetime

import pytest

from src.routers import enedis as router
from src.services.enedis_quota import EnedisRateLimited
from tests.unit import test_enedis_fin_exclue as harnais
from tests.unit.test_enedis_fin_exclue import j, raw_call, served_days

cache = harnais.cache
enedis = harnais.enedis

FIN_POINTE = datetime(2026, 12, 14, 8, tzinfo=UTC)
ROUTES = pytest.mark.parametrize(
    "route,methode",
    [("get_consumption_detail", "get_consumption_detail"), ("get_production_detail", "get_production_detail")],
    ids=["conso", "prod"],
)


@ROUTES
async def test_un_trou_ancien_refuse_en_pointe_ne_masque_pas_j_1(enedis, cache, monkeypatch, route, methode):
    """Vieux trou refusé (load_curve_budget), jours en cache, J-1 manquant : J-1 est demandé et servi."""
    handler = getattr(router, route)
    await raw_call(handler, j(10), j(3), True)  # jours intermédiaires mis en cache
    enedis.calls.clear()
    vraie = getattr(enedis, methode)

    async def pointe(pdl, start, end, token):
        if start < j(4):  # historique (fin exclue avant J-3) : refusé localement en pointe
            raise EnedisRateLimited(FIN_POINTE, reason="load_curve_budget")
        return await vraie(pdl, start, end, token)

    monkeypatch.setattr(enedis, methode, pointe)

    response = await raw_call(handler, j(14), j(0), True)

    assert j(1) in served_days(response.data), served_days(response.data)
    assert response.error is not None and response.error.reason == "load_curve_budget"
