"""Contrat du test de connexion VictoriaMetrics et de son routeur."""

import base64
from types import SimpleNamespace

import httpx
import pytest

from src.models.client_mode import ExportType
from src.routers.export import test_export_config as route_test_export_config
from src.services.exporters.victoriametrics import VictoriaMetricsExporter


@pytest.fixture
def mock_http(monkeypatch):
    """Installer un transport simulé et enregistrer les requêtes."""
    real_client = httpx.AsyncClient
    requests = []
    state = {"status": 204, "network_error": False}

    def handler(request):
        requests.append(request)
        if state["network_error"]:
            raise httpx.ConnectError("connexion impossible", request=request)
        return httpx.Response(state["status"])

    def client_factory(*args, **kwargs):
        return real_client(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    return state, requests


def assert_write_request(requests, database):
    """Vérifier la requête de test d'écriture unique."""
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    assert request.url.path == "/write"
    assert list(request.url.params.multi_items()) == [("db", database)]
    assert request.content == b""
    assert request.headers["content-type"] == "text/plain"


@pytest.mark.parametrize(
    ("config", "database", "status"),
    [
        ({"url": "http://victoria:8428/"}, "myelectricaldata", 204),
        ({"url": "http://victoria:8428", "database": "ma base"}, "ma base", 200),
        ({"url": "http://victoria:8428", "database": "energie"}, "energie", 202),
    ],
)
async def test_connexion_envoie_une_ecriture_vide(mock_http, config, database, status):
    """Tester les codes de succès et le nom de base."""
    state, requests = mock_http
    state["status"] = status
    assert await VictoriaMetricsExporter(config).test_connection() is True
    assert_write_request(requests, database)


@pytest.mark.parametrize(
    ("credentials", "expected"),
    [
        ({"username": "alice", "password": "secret"}, "Basic " + base64.b64encode(b"alice:secret").decode()),
        ({}, None),
        ({"username": "alice"}, None),
        ({"password": "secret"}, None),
    ],
)
async def test_authentification_basique(mock_http, credentials, expected):
    """Transmettre les identifiants seulement lorsqu'ils sont complets."""
    _, requests = mock_http
    exporter = VictoriaMetricsExporter({"url": "http://victoria:8428", **credentials})
    assert await exporter.test_connection() is True
    assert_write_request(requests, "myelectricaldata")
    assert requests[0].headers.get("authorization") == expected


@pytest.mark.parametrize("status", [401, 403])
async def test_erreur_authentification_mentionne_le_jeton(mock_http, status):
    """Expliquer les erreurs d'authentification."""
    state, requests = mock_http
    state["status"] = status
    with pytest.raises(Exception) as exc:
        await VictoriaMetricsExporter({"url": "http://victoria:8428"}).test_connection()
    assert str(status) in str(exc.value)
    assert "jeton" in str(exc.value).lower()
    assert_write_request(requests, "myelectricaldata")


async def test_base_absente_explique_la_creation(mock_http):
    """Expliquer la création de la base ou le choix du bucket."""
    state, requests = mock_http
    state["status"] = 404
    with pytest.raises(Exception) as exc:
        await VictoriaMetricsExporter({"url": "http://victoria:8428", "database": "energie"}).test_connection()
    message = str(exc.value)
    assert "404" in message
    assert "CREATE DATABASE" in message
    assert "bucket" in message.lower()
    assert "energie" in message
    # un 404 peut aussi venir d'une URL au mauvais chemin : le message le dit
    assert "URL" in message
    assert_write_request(requests, "energie")


async def test_autre_erreur_http(mock_http):
    """Conserver le code des autres erreurs HTTP."""
    state, requests = mock_http
    state["status"] = 500
    with pytest.raises(Exception) as exc:
        await VictoriaMetricsExporter({"url": "http://victoria:8428"}).test_connection()
    assert "500" in str(exc.value)
    assert_write_request(requests, "myelectricaldata")


async def test_erreur_reseau_propagee(mock_http):
    """Ne pas masquer une erreur de connexion réseau."""
    state, _ = mock_http
    state["network_error"] = True
    with pytest.raises(Exception):
        await VictoriaMetricsExporter({"url": "http://victoria:8428"}).test_connection()


class FakeSession:
    """Fournir la configuration attendue par le routeur."""

    async def execute(self, stmt):
        config = SimpleNamespace(
            name="Test VictoriaMetrics",
            export_type=ExportType.VICTORIAMETRICS,
            config={"url": "http://victoria:8428", "database": "energie"},
        )
        return SimpleNamespace(scalar_one_or_none=lambda: config)


@pytest.mark.parametrize("status", [401, 204])
async def test_routeur_restitue_le_resultat(mock_http, status):
    """Retourner le résultat et le message de l'exporteur."""
    state, requests = mock_http
    state["status"] = status
    response = await route_test_export_config("config-id", FakeSession())
    assert response["data"]["success"] is (status == 204)
    if status == 401:
        assert response["data"]["message"].startswith("Connection test failed: ")
        assert "jeton" in response["data"]["message"].lower()
    assert_write_request(requests, "energie")
