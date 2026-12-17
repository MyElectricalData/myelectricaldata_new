import pytest
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient, WebSocketDenialResponse
from starlette.websockets import WebSocket

from src.middleware.trusted_host import TrustedHostExceptHealthMiddleware


HOTES_SERVEUR = ["myelectricaldata.fr", "*.myelectricaldata.fr", "localhost", "127.0.0.1", "backend"]


async def websocket_ok(websocket: WebSocket) -> None:
    await websocket.accept()
    await websocket.send_text("ok")
    await websocket.close()


def application(hotes: list[str]) -> Starlette:
    app = Starlette(routes=[
        Route("/api/x", lambda request: PlainTextResponse("x")),
        Route("/ping", lambda request: PlainTextResponse("pong")),
        WebSocketRoute("/ws", websocket_ok),
    ])
    app.add_middleware(TrustedHostExceptHealthMiddleware, allowed_hosts=hotes)
    return app


@pytest.fixture
def client_serveur() -> TestClient:
    return TestClient(application(HOTES_SERVEUR))


@pytest.mark.parametrize("hote", [
    "www.v2.myelectricaldata.fr.",
    "myelectricaldata.fr.",
    "www.v2.myelectricaldata.fr.:443",
])
def test_hote_autorise_avec_point_final(client_serveur, hote):
    """MED-252 / #283 : le domaine autorisé avec point final est accepté, même avec un port."""
    assert client_serveur.get("/api/x", headers={"host": hote}).status_code == 200


def test_hote_autorise_sans_point_final(client_serveur):
    """MED-252 / #283 : le sous-domaine autorisé reste accepté sans point final."""
    assert client_serveur.get("/api/x", headers={"host": "www.v2.myelectricaldata.fr"}).status_code == 200


@pytest.mark.parametrize("hote", [
    "evil.example.com",
    "evil.example.com.",
    "myelectricaldata.fr.evil.com",
    ".",
    "..myelectricaldata.fr.",
])
def test_hote_interdit_ou_malforme(client_serveur, hote):
    """MED-252 / #283 : les hôtes étrangers ou mal formés restent refusés."""
    assert client_serveur.get("/api/x", headers={"host": hote}).status_code == 400


def test_ping_accepte_ip_du_pod(client_serveur):
    """MED-252 / #283 : la sonde de santé accepte toujours l’adresse IP du pod."""
    assert client_serveur.get("/ping", headers={"host": "10.42.0.17"}).status_code == 200


def test_mode_client_accepte_hote_local_avec_point_final():
    """MED-252 / #283 : le mode client accepte un domaine local avec point final."""
    client = TestClient(application(["*"]))
    assert client.get("/api/x", headers={"host": "med.maison.lan."}).status_code == 200


def test_websocket_accepte_hote_autorise_avec_point_final(client_serveur):
    """MED-252 / #283 : le WebSocket accepte le domaine autorisé avec point final."""
    with client_serveur.websocket_connect("/ws", headers={"host": "www.v2.myelectricaldata.fr."}) as websocket:
        assert websocket.receive_text() == "ok"


def test_websocket_refuse_hote_interdit_avec_point_final(client_serveur):
    """MED-252 / #283 : le WebSocket refuse la connexion pour un domaine étranger avec point final."""
    with pytest.raises(WebSocketDenialResponse) as refus:
        with client_serveur.websocket_connect("/ws", headers={"host": "evil.example.com."}):
            pytest.fail("La connexion WebSocket a été acceptée")
    assert refus.value.status_code == 400


def test_inscription_avec_cors_et_hote_avec_point_final():
    """MED-252 / #283 : l’inscription renvoie 201 avec un point final sur Host et Origin."""
    app = Starlette(routes=[
        Route("/api/accounts/signup", lambda request: PlainTextResponse("ok", status_code=201), methods=["POST"]),
    ])
    app.add_middleware(TrustedHostExceptHealthMiddleware, allowed_hosts=HOTES_SERVEUR)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["https://www.v2.myelectricaldata.fr"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    reponse = TestClient(app).post(
        "/api/accounts/signup",
        headers={"host": "www.v2.myelectricaldata.fr.", "origin": "https://www.v2.myelectricaldata.fr."},
    )
    assert reponse.status_code == 201
