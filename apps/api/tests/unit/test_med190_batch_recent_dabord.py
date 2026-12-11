"""Les semaines récentes passent avant l'historique ancien sur la passerelle."""

import pytest

from src.routers import enedis as router
from tests.unit import test_enedis_fin_exclue as harnais
from tests.unit.test_enedis_fin_exclue import days, enedis_http_error, j, raw_call, served_days

enedis = harnais.enedis
cache = harnais.cache
NATURES = pytest.mark.parametrize("nature", ["consumption", "production"], ids=["conso", "prod"])


@NATURES
async def test_batch_demande_les_semaines_recentes_en_premier(enedis, cache, nature):
    """Les trois semaines consécutives sont demandées dans l'ordre décroissant."""
    await raw_call(getattr(router, f"get_{nature}_detail_batch"), j(21), j(0))

    assert [appel[1:] for appel in enedis.calls] == [(j(7), j(0)), (j(14), j(7)), (j(21), j(14))]


@NATURES
async def test_batch_refus_au_deuxieme_appel_garde_la_semaine_recente(enedis, cache, monkeypatch, nature):
    """Un refus au deuxième appel conserve les jours récents déjà reçus."""
    original = getattr(enedis, f"get_{nature}_detail")
    appels = 0

    async def refus_ensuite(pdl, start, end, token):
        nonlocal appels
        appels += 1
        if appels == 2:
            raise enedis_http_error(429, False)
        return await original(pdl, start, end, token)

    monkeypatch.setattr(enedis, f"get_{nature}_detail", refus_ensuite)
    response = await raw_call(getattr(router, f"get_{nature}_detail_batch"), j(21), j(0))

    assert appels == 2
    assert response.success and response.error.code == "PARTIAL_DATA"
    assert served_days(response.data) == days(j(7), j(0))
