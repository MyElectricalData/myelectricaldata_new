"""Résilience de l'adaptateur face aux réponses illisibles de la passerelle."""

import json

import httpx
import pytest

from src.adapters.myelectricaldata import MyElectricalDataAdapter, RateLimitExceededError


@pytest.fixture
async def adaptateur():
    adapter = MyElectricalDataAdapter()
    adapter.client_secret = "secret"
    adapter.base_url = "https://gw.test/api"
    yield adapter
    await adapter.close()


def installer(adapter, handler):
    adapter._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("code,corps", [(502, b""), (504, b"<html>Gateway Timeout</html>")])
async def test_erreur_passerelle_conserve_le_statut_http(adaptateur, code, corps):
    installer(adaptateur, lambda request: httpx.Response(code, content=corps, headers={"Content-Type": "text/html"}))
    with pytest.raises(httpx.HTTPStatusError) as exc:
        await adaptateur.get_usage_points()
    assert exc.value.response.status_code == code
    assert str(code) in str(exc.value)
    assert "Expecting value" not in str(exc.value)
    assert not isinstance(exc.value, (json.JSONDecodeError, ValueError))


@pytest.mark.parametrize("corps", [b"OK", b""])
async def test_succes_http_illisible_leve_une_erreur_typee(adaptateur, corps):
    installer(adaptateur, lambda request: httpx.Response(200, content=corps))
    with pytest.raises(Exception) as exc:
        await adaptateur.get_usage_points()
    assert not isinstance(exc.value, ValueError)
    assert "HTTP 200" in str(exc.value)
    assert "Expecting value" not in str(exc.value)


async def test_timeout_vide_precise_la_methode_et_le_chemin(adaptateur):
    def handler(request):
        raise httpx.ReadTimeout("", request=request)
    installer(adaptateur, handler)
    with pytest.raises(httpx.TimeoutException) as exc:
        await adaptateur.get_usage_points()
    assert str(exc.value) and "GET" in str(exc.value) and "/pdl" in str(exc.value)


async def test_quota_conserve_le_delai_de_reprise(adaptateur):
    installer(adaptateur, lambda request: httpx.Response(429, headers={"Retry-After": "120"}))
    with pytest.raises(RateLimitExceededError) as exc:
        await adaptateur.get_usage_points()
    assert exc.value.retry_after == 120


async def test_erreur_authentification_json_conserve_son_message(adaptateur):
    installer(adaptateur, lambda request: httpx.Response(401, json={"error": "invalid_token", "error_description": "expire"}))
    with pytest.raises(ValueError, match="invalid_token: expire"):
        await adaptateur.get_usage_points()


async def test_reponse_json_valide_est_retournee(adaptateur):
    installer(adaptateur, lambda request: httpx.Response(200, json={"success": True, "data": []}))
    assert await adaptateur._make_request("GET", "/pdl") == {"success": True, "data": []}


async def test_5xx_a_corps_json_conserve_son_statut_et_compte_comme_passerelle_indisponible(adaptateur):
    from src.services.sync import _is_gateway_unavailable

    installer(adaptateur, lambda request: httpx.Response(502, json={"error": "Bad Gateway"}))
    with pytest.raises(ValueError, match="502") as exc:
        await adaptateur.get_usage_points()
    assert "Bad Gateway" in str(exc.value)
    assert _is_gateway_unavailable(exc.value)


async def test_4xx_a_corps_json_n_est_pas_une_passerelle_indisponible(adaptateur):
    from src.services.sync import _is_gateway_unavailable

    installer(adaptateur, lambda request: httpx.Response(400, json={"error": "ADAM-ERR0191", "error_description": "x"}))
    with pytest.raises(ValueError) as exc:
        await adaptateur.get_usage_points()
    assert not _is_gateway_unavailable(exc.value)
