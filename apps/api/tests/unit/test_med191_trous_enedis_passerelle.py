"""Trous Enedis et cache quotidien de la passerelle, fin de période exclue."""

from typing import Any

import pytest

from src.adapters.enedis_format import extract_points
from src.routers import enedis as router
from tests.unit.test_enedis_fin_exclue import (
    PRM, FakeCache, FakeEnedis, days, enedis_http_error, j, points_of, raw_call, served_days,
)


class NotFoundEnedis(FakeEnedis):
    """Simule un 404 si aucune mesure n'existe dans la plage demandée."""

    def __init__(self) -> None:
        super().__init__()
        self.not_found_as_value_error = True
        self.tokens: list[str] = []

    def _result_or_404(self, result: dict[str, Any]) -> dict[str, Any]:
        if not extract_points(result):
            raise enedis_http_error(404, as_value_error=self.not_found_as_value_error)
        return result

    async def get_max_power(self, pdl, start, end, token):
        self.tokens.append(token)
        return self._result_or_404(await super().get_max_power(pdl, start, end, token))

    async def get_production_daily(self, pdl, start, end, token):
        self.tokens.append(token)
        return self._result_or_404(await super().get_production_daily(pdl, start, end, token))

    async def get_consumption_daily(self, pdl, start, end, token):
        self.tokens.append(token)
        return self._result_or_404(await super().get_consumption_daily(pdl, start, end, token))


@pytest.fixture
def enedis(monkeypatch):
    fake = NotFoundEnedis()

    async def adapter_for_user(user):
        return fake, False

    async def valid_token(*args):
        return "token"

    async def rate_limit(*args, **kwargs):
        return True, None

    monkeypatch.setattr(router, "get_adapter_for_user", adapter_for_user)
    monkeypatch.setattr(router, "get_valid_token", valid_token)
    monkeypatch.setattr(router, "check_rate_limit", rate_limit)
    monkeypatch.setattr(router, "get_encryption_key", lambda *args: "key")
    return fake


@pytest.fixture
def cache(monkeypatch):
    fake = FakeCache()
    monkeypatch.setattr(router, "cache_service", fake)
    return fake


ROUTES = pytest.mark.parametrize(
    "handler,prefix,kind",
    [
        pytest.param(router.get_max_power, "consumption:max_power", "power", id="power"),
        pytest.param(router.get_production_daily, "production:daily", "prod_daily", id="production"),
        pytest.param(router.get_consumption_daily, "consumption:daily", "daily", id="consommation"),
    ],
)
FORMES_404 = pytest.mark.parametrize("as_value_error", [True, False], ids=["value-error", "http-error"])


def key(prefix, day):
    return f"{prefix}:{PRM}:{day}"


def point(kind, day):
    if kind == "power":
        return {"v": "5000", "d": f"{day} 12:00:00"}
    return {"v": "1000", "d": day, "p": "P1D"}


def assert_vide(response):
    assert response.success is True
    assert response.error is None
    assert points_of(response.data) == []


@ROUTES
@FORMES_404
async def test_404_ancien_succes_vide_et_cache_sept_jours(enedis, cache, handler, prefix, kind, as_value_error):
    enedis.not_found_as_value_error = as_value_error
    enedis.holes = set(days(j(40), j(10)))

    response = await raw_call(handler, j(40), j(10), use_cache=True)

    assert_vide(response)
    for day in days(j(40), j(10)):
        assert cache.store[key(prefix, day)] == router.EMPTY_DAY
        assert cache.ttls[key(prefix, day)] == 7 * 86400


@ROUTES
@FORMES_404
async def test_404_ancien_deuxieme_appel_sans_enedis(enedis, cache, handler, prefix, kind, as_value_error):
    enedis.not_found_as_value_error = as_value_error
    enedis.holes = set(days(j(40), j(10)))
    first = await raw_call(handler, j(40), j(10), use_cache=True)
    count = len(enedis.calls)
    assert count > 0

    second = await raw_call(handler, j(40), j(10), use_cache=True)

    assert len(enedis.calls) == count
    assert_vide(first)
    assert_vide(second)
    assert second.data == first.data


@ROUTES
@FORMES_404
async def test_404_fenetre_glissante_demande_seulement_le_jour_neuf(enedis, cache, handler, prefix, kind, as_value_error):
    enedis.not_found_as_value_error = as_value_error
    enedis.holes = set(days(j(40), j(9)))
    await raw_call(handler, j(40), j(10), use_cache=True)
    count = len(enedis.calls)

    response = await raw_call(handler, j(39), j(9), use_cache=True)

    new_calls = enedis.calls[count:]
    assert new_calls
    assert all(call_kind == kind and j(10) <= start < end <= j(9) for call_kind, start, end in new_calls)
    assert_vide(response)
    assert cache.store[key(prefix, j(10))] == router.EMPTY_DAY


@ROUTES
@FORMES_404
async def test_404_jours_recents_redemandes_sans_cache(enedis, cache, handler, prefix, kind, as_value_error):
    enedis.not_found_as_value_error = as_value_error
    enedis.holes = set(days(j(6), j(0)))
    first = await raw_call(handler, j(6), j(0), use_cache=True)
    count = len(enedis.calls)
    second = await raw_call(handler, j(6), j(0), use_cache=True)

    new_calls = enedis.calls[count:]
    assert new_calls
    assert all(call_kind == kind and j(2) <= start < end <= j(0) for call_kind, start, end in new_calls)
    assert_vide(first)
    assert_vide(second)
    for day in days(j(6), j(2)):
        assert cache.store[key(prefix, day)] == router.EMPTY_DAY
    for day in (j(2), j(1)):
        assert key(prefix, day) not in cache.store


@ROUTES
@FORMES_404
async def test_404_preserve_point_deja_en_cache(enedis, cache, handler, prefix, kind, as_value_error):
    enedis.not_found_as_value_error = as_value_error
    enedis.holes = set(days(j(35), j(25)))
    cached_point = point(kind, j(30))
    cache.store[key(prefix, j(30))] = cached_point.copy()

    response = await raw_call(handler, j(35), j(25), use_cache=True)

    assert response.success is True
    assert response.error is None
    assert cache.store[key(prefix, j(30))] == cached_point
    assert points_of(response.data) == [cached_point]
    for day in set(days(j(35), j(25))) - {j(30)}:
        assert cache.store[key(prefix, day)] == router.EMPTY_DAY


@ROUTES
async def test_200_avec_trous_cache_sept_jours_et_reutilisation(enedis, cache, handler, prefix, kind):
    holes = {j(30), j(29), j(28)}
    enedis.holes = holes
    first = await raw_call(handler, j(35), j(25), use_cache=True)
    count = len(enedis.calls)
    second = await raw_call(handler, j(35), j(25), use_cache=True)

    assert first.success and second.success
    assert served_days(first.data) == sorted(set(days(j(35), j(25))) - holes)
    assert points_of(second.data) == points_of(first.data)
    for day in holes:
        assert cache.store[key(prefix, day)] == router.EMPTY_DAY
        assert cache.ttls[key(prefix, day)] == 7 * 86400
    for day in set(days(j(35), j(25))) - holes:
        assert cache.store[key(prefix, day)] in points_of(first.data)
    assert count > 0 and len(enedis.calls) == count


@pytest.mark.parametrize("mixed", [False, True], ids=["vides", "melange"])
async def test_consommation_lit_marqueurs_et_unite_du_cache(enedis, cache, mixed):
    requested = days(j(20), j(10))
    real_days = {j(18), j(13)} if mixed else set()
    for day in requested:
        cache.store[key("consumption:daily", day)] = point("daily", day) if day in real_days else router.EMPTY_DAY.copy()
    cache.store[f"consumption:reading_type:{PRM}"] = {"unit": "Wh"}

    response = await raw_call(router.get_consumption_daily, j(20), j(10), use_cache=True)

    assert response.success is True
    assert response.error is None
    assert points_of(response.data) == [point("daily", day) for day in sorted(real_days)]
    assert served_days(response.data) == sorted(real_days)
    assert response.data["grandeur"][0]["unite"] == "Wh"
    assert enedis.calls == []


@ROUTES
@FORMES_404
async def test_sans_cache_404_reste_une_erreur(enedis, cache, handler, prefix, kind, as_value_error):
    enedis.not_found_as_value_error = as_value_error
    enedis.holes = set(days(j(40), j(10)))

    response = await raw_call(handler, j(40), j(10), use_cache=False)

    assert response.success is False
    assert response.error.code == "ENEDIS_ERROR"
    assert enedis.calls == [(kind, j(40), j(10))]
    assert cache.store == {}


@ROUTES
@pytest.mark.parametrize("status,code", [(403, "ENEDIS_ACCESS_DENIED"), (429, "ENEDIS_RATE_LIMITED")])
@pytest.mark.parametrize("as_value_error", [True, False], ids=["value-error", "http-error"])
async def test_refus_arrete_les_appels_sans_marqueur(enedis, cache, handler, prefix, kind, status, code, as_value_error):
    enedis.rejected_before = j(0)
    enedis.rejected_status = status
    enedis.rejected_as_value_error = as_value_error

    response = await raw_call(handler, j(400), j(10), use_cache=True)

    assert response.success is False
    assert response.error.code == code
    assert len(enedis.calls) == 1
    assert enedis.calls[0][0] == kind
    assert router.EMPTY_DAY not in cache.store.values()


@ROUTES
async def test_erreur_serveur_ne_cree_pas_de_marqueur(enedis, cache, handler, prefix, kind):
    enedis.failing = True

    response = await raw_call(handler, j(35), j(25), use_cache=True)

    assert response.success is False
    assert response.error.code == "ENEDIS_ERROR"
    assert enedis.calls == [(kind, j(35), j(25))]
    assert router.EMPTY_DAY not in cache.store.values()


async def test_demo_consommation_transmet_la_cle_de_chiffrement(enedis, cache, monkeypatch):
    async def demo_adapter(user):
        return enedis, True

    monkeypatch.setattr(router, "get_adapter_for_user", demo_adapter)
    response = await raw_call(router.get_consumption_daily, j(20), j(10), use_cache=True)

    assert response.success is True
    assert served_days(response.data) == days(j(20), j(10))
    assert enedis.tokens == ["key"]
    assert "token" not in enedis.tokens


@ROUTES
async def test_donnees_normales_mises_en_cache_et_reutilisees(enedis, cache, handler, prefix, kind):
    first = await raw_call(handler, j(20), j(10), use_cache=True)
    count = len(enedis.calls)
    second = await raw_call(handler, j(20), j(10), use_cache=True)

    assert first.success and second.success
    assert served_days(first.data) == days(j(20), j(10))
    assert points_of(second.data) == points_of(first.data)
    assert count > 0 and len(enedis.calls) == count
    for day in days(j(20), j(10)):
        assert cache.store[key(prefix, day)] in points_of(first.data)
