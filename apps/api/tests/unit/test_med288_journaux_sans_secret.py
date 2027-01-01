"""MED-288 : conserver les diagnostics de la passerelle sans divulguer les secrets des requêtes.

Depuis apps/api : python -m pytest tests/unit/test_med288_journaux_sans_secret.py -q
"""

import ast
import asyncio
import base64
import json
import logging
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpx
import pytest
import uvicorn
import websockets
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from src import logging_config
from src.adapters.enedis import EnedisAdapter
from src.config import settings
from src.models import EmailVerificationToken, PasswordResetToken, User
from src.models.database import Base, get_db, make_engine
from src.routers import accounts, enedis, oauth
from src.services import enedis_admission, enedis_quota, slack
from src.services.exporters import victoriametrics

from .postgres_reel import postgres_url  # noqa: F401

RACINE = Path(__file__).resolve().parents[4]
COURRIEL = "lectrice@example.com"
MOT_DE_PASSE = "K9m2Zx-valide!"
CLIENT_HTTP = httpx.AsyncClient


class Journaux:
    """Collecte le fichier et les deux flux, y compris après plusieurs lectures de capsys."""

    def __init__(self, fichier, capture):
        self.fichier = fichier
        self.capture = capture
        self.sortie = ""
        self.erreurs = ""

    def tout(self):
        flux = self.capture.readouterr()
        self.sortie += flux.out
        self.erreurs += flux.err
        return "\n".join((self.fichier.read_text(), self.sortie, self.erreurs))


@pytest.fixture
def journalisation(monkeypatch, tmp_path, capsys):
    fichier = tmp_path / "app.log"
    monkeypatch.setattr(logging_config, "LOG_FILE", fichier)
    monkeypatch.setattr(logging_config, "LOG_DIR", tmp_path)

    # Pytest ferme son flux de préparation avant le corps du test. Le handler doit continuer
    # à écrire sur le stdout courant de capsys.
    sortie = SimpleNamespace(write=lambda texte: sys.stdout.write(texte), flush=lambda: sys.stdout.flush())
    monkeypatch.setattr(logging_config, "sys", SimpleNamespace(stdout=sortie))

    def tous_les_loggers():
        return {
            logging.getLogger(),
            *(j for j in logging.Logger.manager.loggerDict.values() if isinstance(j, logging.Logger)),
        }

    états = {j: (j.level, j.handlers[:], j.filters[:], j.propagate, j.disabled) for j in tous_les_loggers()}
    anciens = {h for _, handlers, *_ in états.values() for h in handlers}
    try:
        logging_config.setup_logging(debug_sql=False)
        yield Journaux(fichier, capsys)
    finally:
        nouveaux = {h for j in tous_les_loggers() for h in j.handlers} - anciens
        for j in tous_les_loggers():
            niveau, handlers, filtres, j.propagate, j.disabled = états.get(j, (0, [], [], True, False))
            j.setLevel(niveau)
            j.handlers[:] = handlers
            j.filters[:] = filtres
        for handler in nouveaux:
            handler.close()


def sans_fuite(journal, **témoins):
    """Signale une ligne par témoin et par émetteur, même pour une valeur tronquée ou encodée."""
    fuites = {}
    for ligne in journal.splitlines():
        for nom, valeur in témoins.items():
            assert len(valeur) >= 6
            if valeur[:6] in unquote(ligne):
                champs = ligne.split(" - ", 3)
                fuites.setdefault((nom, champs[2] if len(champs) == 4 else ""), ligne)
    assert not fuites, "\n" + "\n".join(f"{nom} : {ligne}" for (nom, _), ligne in fuites.items())


def ligne_utile(journal, *fragments):
    assert any(all(f in ligne for f in fragments) for ligne in journal.splitlines()), fragments


def accès(chemin, statut=200):
    logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:42", "GET", chemin, "1.1", statut)


@pytest.fixture
async def moteur(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DEBUG_SQL", False)
    base = make_engine(f"sqlite+aiosqlite:///{tmp_path}/essai.db")
    try:
        async with base.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        yield base
    finally:
        await base.dispose()


@pytest.fixture
async def api(moteur, monkeypatch):
    sessions = async_sessionmaker(moteur, expire_on_commit=False)
    app = FastAPI()
    app.include_router(accounts.router)
    app.include_router(oauth.router)

    async def ouvrir():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = ouvrir
    mail = AsyncMock(spec=accounts.email_service)
    monkeypatch.setattr(accounts, "email_service", mail)
    monkeypatch.setattr(accounts.cache_service, "redis_client", None)
    async with CLIENT_HTTP(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        async with sessions() as session:
            yield SimpleNamespace(client=client, db=session, mail=mail)


@pytest.fixture
async def utilisateur(api):
    compte = User(
        email=COURRIEL,
        hashed_password=accounts.get_password_hash(MOT_DE_PASSE),
        client_id="lectrice",
        client_secret="identifiant-interne",
        email_verified=False,
    )
    api.db.add(compte)
    await api.db.commit()
    return compte


def échéance():
    return datetime.now(UTC) + timedelta(hours=1)


def simuler_http(monkeypatch, module, répondre):
    """Conserve le client et le logger de httpx, remplace uniquement son transport sortant."""

    def client(**options):
        return CLIENT_HTTP(transport=httpx.MockTransport(répondre), **options)

    monkeypatch.setattr(module, "httpx", SimpleNamespace(**(vars(httpx) | {"AsyncClient": client})))


async def test_mot_de_passe_oublié(api, utilisateur, journalisation):
    réponse = await api.client.post("/accounts/forgot-password", json={"email": COURRIEL})
    assert réponse.json()["success"]
    jeton = (await api.db.scalars(select(PasswordResetToken.token))).one()
    api.mail.send_password_reset_email.assert_awaited_once_with(
        COURRIEL, f"{settings.FRONTEND_URL}/reset-password?token={jeton}"
    )
    journal = journalisation.tout()
    ligne_utile(journal, "[FORGOT_PASSWORD]")
    sans_fuite(journal, réinitialisation=jeton)


async def test_réinitialisation(api, utilisateur, journalisation):
    valide, inconnu, nouveau = "V4r2Mk-valide", "J7t9Pq-inconnu", "N8p5Vs-nouveau!"
    api.db.add(PasswordResetToken(user_id=utilisateur.id, token=valide, expires_at=échéance()))
    await api.db.commit()
    for jeton in (valide, inconnu):
        réponse = await api.client.post("/accounts/reset-password", json={"token": jeton, "new_password": nouveau})
        assert réponse.json()["success"] is (jeton == valide)
    assert réponse.json()["error"]["code"] == "INVALID_TOKEN"
    await api.db.refresh(utilisateur)
    assert accounts.verify_password(nouveau, utilisateur.hashed_password)
    assert not (await api.db.scalars(select(PasswordResetToken))).all()
    journal = journalisation.tout()
    ligne_utile(journal, "[RESET_PASSWORD]")
    sans_fuite(journal, valide=valide, inconnu=inconnu, nouveau=nouveau)


async def test_inscription_avec_captcha(api, journalisation, monkeypatch):
    captcha, clé = "C3w9Xt-épreuve", "S4k7Zp-cloudflare"
    monkeypatch.setattr(settings, "REQUIRE_CAPTCHA", True)
    monkeypatch.setattr(settings, "TURNSTILE_SECRET_KEY", clé)
    appels = []

    def répondre(requête):
        appels.append((requête.url.host, json.loads(requête.content)))
        return httpx.Response(200, json={"success": True})

    simuler_http(monkeypatch, accounts, répondre)
    réponse = await api.client.post(
        "/accounts/signup",
        json={
            "email": COURRIEL,
            "password": MOT_DE_PASSE,
            "turnstile_token": captcha,
        },
    )
    assert appels == [("challenges.cloudflare.com", {"secret": clé, "response": captcha})]
    assert réponse.status_code == 201 and réponse.json()["success"]
    jeton = (await api.db.scalars(select(EmailVerificationToken.token))).one()
    api.mail.send_verification_email.assert_awaited_once_with(
        COURRIEL, f"{settings.FRONTEND_URL}/verify-email?token={jeton}"
    )
    journal = journalisation.tout()
    ligne_utile(journal, "[SIGNUP]")
    sans_fuite(
        journal,
        captcha=captcha,
        clé=clé,
        passe=MOT_DE_PASSE,
        vérification=jeton,
        secret=réponse.json()["data"]["client_secret"],
    )


async def test_vérification_du_mail(api, utilisateur, journalisation):
    jeton = "M8v4Fw-courriel"
    api.db.add(EmailVerificationToken(user_id=utilisateur.id, token=jeton, expires_at=échéance()))
    await api.db.commit()
    chemin = f"/accounts/verify-email?token={jeton}"
    réponse = await api.client.get(chemin)
    assert réponse.json()["success"]
    await api.db.refresh(utilisateur)
    assert utilisateur.email_verified
    accès(chemin, réponse.status_code)
    journal = journalisation.tout()
    ligne_utile(journal, "uvicorn.access", "GET", "/accounts/verify-email", "200")
    sans_fuite(journal, vérification=jeton)


async def test_connexion(api, utilisateur, journalisation):
    réponse = await api.client.post("/accounts/login", json={"email": COURRIEL, "password": MOT_DE_PASSE})
    assert réponse.json()["success"]
    jeton = réponse.cookies["access_token"]
    assert len(jeton.split(".")) == 3
    journal = journalisation.tout()
    ligne_utile(journal, "POST", "/accounts/login", "200")
    sans_fuite(journal, passe=MOT_DE_PASSE, jwt=jeton)


@pytest.mark.parametrize("connecté", [False, True])
async def test_callback_oauth(api, utilisateur, journalisation, monkeypatch, connecté):
    monkeypatch.setattr(oauth, "get_current_user_optional", AsyncMock(return_value=utilisateur if connecté else None))
    paramètres = {"code": "X5b2Rd-code", "state": "U4d6Mz-état", "access_token": "Z9a3Wk-accès"}
    réponse = await api.client.get("/oauth/callback", params=paramètres)
    assert réponse.status_code == 307
    cible = urlsplit(réponse.headers["location"])
    if connecté:
        assert cible.path == "/dashboard" and parse_qs(cible.query) == {"consent_error": ["no_usage_point_id"]}
    else:
        retour = urlsplit(parse_qs(cible.query)["redirect"][0])
        assert cible.path == "/login" and retour.path == "/oauth/callback"
        assert parse_qs(retour.query) == {"code": [paramètres["code"]]}
    accès(réponse.request.url.raw_path.decode(), réponse.status_code)
    journal = journalisation.tout()
    ligne_utile(journal, "[OAUTH CALLBACK]")
    ligne_utile(journal, "uvicorn.access", "GET", "/oauth/callback", "307")
    sans_fuite(journal, **paramètres)


async def test_appels_enedis(journalisation, monkeypatch):
    adaptateur = EnedisAdapter()
    adaptateur.client_id = "application-fictive"
    adaptateur.client_secret = "E7s4Hx-confidentiel"
    adaptateur.base_url = "https://enedis.test"
    monkeypatch.setattr(settings, "DEBUG", True)
    monkeypatch.setattr(accounts.cache_service, "redis_client", None)
    monkeypatch.setattr(enedis_admission, "reserve_slot", AsyncMock(return_value=0))
    monkeypatch.setattr(enedis_quota, "precheck", AsyncMock())
    monkeypatch.setattr(enedis_quota, "acquire", AsyncMock(return_value=None))
    basic = base64.b64encode(f"{adaptateur.client_id}:{adaptateur.client_secret}".encode()).decode()
    porteur, renouvellement, biscuit = "A8w2Vj-acces", "R6z4Kt-refresh", "D3g7Qx-session"
    appels = []

    def répondre(requête):
        appels.append(requête)
        if requête.url.path == "/erreur":
            return httpx.Response(400, headers={"Set-Cookie": f"session={biscuit}"}, json={"rappel": porteur})
        return httpx.Response(200, json={"access_token": porteur})

    async with CLIENT_HTTP(transport=httpx.MockTransport(répondre)) as client:
        adaptateur._client = client
        assert (await adaptateur.get_client_credentials_token())["access_token"] == porteur
        assert (await adaptateur.refresh_access_token(renouvellement))["access_token"] == porteur
        entêtes = {"Authorization": f"Bearer {porteur}"}
        assert await adaptateur._make_request("GET", "https://enedis.test/mesure", headers=entêtes)
        with pytest.raises(httpx.HTTPStatusError) as erreur:
            await adaptateur._make_request("GET", "https://enedis.test/erreur", headers=entêtes)
    assert erreur.value.response.status_code == 400
    assert appels[0].headers["Authorization"] == f"Basic {basic}"
    formulaire = parse_qs(appels[1].content.decode())
    assert formulaire["refresh_token"] == [renouvellement] and formulaire["client_secret"] == [adaptateur.client_secret]
    assert all(r.headers["Authorization"] == entêtes["Authorization"] for r in appels[2:])
    journal = journalisation.tout()
    for méthode, chemin in (("POST", "/oauth2/v3/token"), ("GET", "/mesure"), ("GET", "/erreur")):
        ligne_utile(journal, méthode, adaptateur.base_url + chemin)
    ligne_utile(journal, "GET", "/erreur", "400")
    for nom in ("authorization", "set-cookie"):
        ligne_utile(journal.lower(), nom)
    sans_fuite(
        journal,
        secret=adaptateur.client_secret,
        basic=basic,
        renouvellement=renouvellement,
        porteur=porteur,
        biscuit=biscuit,
    )


def test_échange_de_code_supprimé():
    assert not hasattr(EnedisAdapter, "exchange_authorization_code"), "L’ancienne méthode divulgue le code et le secret"


@pytest.mark.parametrize("statut", [200, 500, None], ids=["succès", "erreur-http", "connexion"])
async def test_webhook_slack(statut, journalisation, monkeypatch):
    segments = {"équipe": "T7w3Gt-équipe", "canal": "B9h4Fq-canal", "clé": "Y3p6Zn-signature"}
    url = "https://hooks.slack.com/services/" + "/".join(segments.values())
    service = slack.SlackService()
    service.webhook_url, service.enabled = url, True
    appels = []

    def répondre(requête):
        appels.append((requête.url, json.loads(requête.content)))
        if statut is None:
            raise httpx.ConnectError(f"Connexion impossible à {requête.url}", request=requête)
        return httpx.Response(statut, text="ok" if statut == 200 else "no_service")

    simuler_http(monkeypatch, slack, répondre)
    assert await service.send_notification("essai") is (statut == 200)
    assert appels == [(httpx.URL(url), {"text": "essai"})]
    journal = journalisation.tout()
    ligne_utile(journal, "[SLACK]")
    if statut:
        ligne_utile(journal, "hooks.slack.com", str(statut))
    if statut == 500:
        ligne_utile(journal, "[SLACK]", "500", "no_service")
    sans_fuite(journal, **segments)


@pytest.mark.parametrize("hôte", ["hooks.slack-gov.com", "mattermost.test:8443"])
async def test_webhook_autre_hôte(hôte, journalisation, monkeypatch):
    """SLACK_WEBHOOK_URL accepte GovSlack et tout service compatible : leur chemin est un secret aussi."""
    signature = "Y3p6Zn-signature"
    url = f"https://{hôte}/hooks/{signature}"
    monkeypatch.setattr(settings, "SLACK_WEBHOOK_URL", url)
    service = slack.SlackService()
    service.enabled = True
    simuler_http(monkeypatch, slack, lambda r: httpx.Response(200))
    assert await service.send_notification("essai")
    journal = journalisation.tout()
    ligne_utile(journal, "httpx", "POST", hôte, "200")
    sans_fuite(journal, signature=signature)


@pytest.mark.parametrize("émetteur", ["httpx", "uvicorn.access"])
@pytest.mark.parametrize("clé", ["access_token", "token", "code", "state", "client_secret", "email"])
@pytest.mark.parametrize("encodé", [False, True], ids=["premier", "second-encodé"])
async def test_paramètre_sensible(émetteur, clé, encodé, journalisation):
    valeur = "H9v2Qa-confidentiel"
    banal = "start=2026-12-01"
    if encodé:
        valeur_url = "".join(f"%{ord(c):02X}" for c in valeur)
        clé_url = f"%{ord(clé[0]):02X}{clé[1:]}"
        paramètres = f"{banal}&{clé_url}={valeur_url}"
    else:
        paramètres = f"{clé}={valeur}&{banal}"
    chemin = "/mesures?" + paramètres
    if émetteur == "uvicorn.access":
        accès(chemin)
    else:
        async with CLIENT_HTTP(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
            réponse = await client.get("https://hote.test" + chemin)
        assert parse_qs(réponse.request.url.query.decode())[clé] == [valeur]
    journal = journalisation.tout()
    ligne_utile(journal, émetteur, "GET", "/mesures", banal, "200")
    sans_fuite(journal, **{clé: valeur})


@pytest.mark.parametrize("tours", [0, 1, 2], ids=["brut", "encodé", "encodé-deux-fois"])
def test_url_imbriquée(tours, journalisation):
    """/login?redirect=/oauth/callback?code=… : la clé visible est « redirect », pas « code »."""
    code, retour = "K2w8Bd-code", "/oauth/callback?code=K2w8Bd-code"
    for _ in range(tours):
        retour = quote(retour, safe="")
    accès(f"/login?lang=fr&redirect={retour}")
    journal = journalisation.tout()
    ligne_utile(journal, "uvicorn.access", "/login?lang=fr&redirect=")
    assert code[:6] not in unquote(unquote(journal))


def test_url_hostile_sans_exception():
    """Une exception ou un temps quadratique dans le filtre toucherait la requête en cours."""
    for motif in ("?a=", "%3F", "%25", "%2525", "&token=", "://"):
        début = perf_counter()
        logging_config.redact_url("/x?" + motif * 20_000)
        assert perf_counter() - début < 1, motif


@pytest.mark.parametrize("clé,valeur", [("postcode", "59000"), ("status_code", "7")])
async def test_paramètre_public(clé, valeur, journalisation):
    chemin = f"/mesures?{clé}={valeur}"
    accès(chemin)
    async with CLIENT_HTTP(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        await client.get("https://hote.test" + chemin)
    journal = journalisation.tout()
    for émetteur in ("httpx", "uvicorn.access"):
        ligne_utile(journal, émetteur, chemin, "GET", "200")


async def test_identifiants_url(journalisation):
    passe = "F6d2Np-confidentiel"
    async with CLIENT_HTTP(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        réponse = await client.get(f"https://utilisateur:{passe}@hote.test/")
    assert réponse.request.url.password == passe
    journal = journalisation.tout()
    ligne_utile(journal, "httpx", "GET", "hote.test/", "200")
    sans_fuite(journal, passe=passe)


@pytest.mark.parametrize("statut", [204, 401])
async def test_identifiants_url_exporteur(statut, journalisation, monkeypatch):
    """L'adresse VictoriaMetrics peut porter ses identifiants ; httpx la recopie dans le message de ses erreurs."""
    passe = "T4n8Kd-métriques"
    exporteur = victoriametrics.VictoriaMetricsExporter({"url": f"http://lecteur:{passe}@vm.test:8428"})
    simuler_http(monkeypatch, victoriametrics, lambda r: httpx.Response(statut))
    if statut == 204:
        assert await exporteur.test_connection()
    try:
        await exporteur._send_lines(["mesure valeur=1"])
    except httpx.HTTPStatusError as e:
        assert passe[:6] in str(e)
        logging.getLogger("src.scheduler").error(f"[VM] Failed to send metrics: {e}", exc_info=True)
    journal = journalisation.tout()
    ligne_utile(journal, "[VM]", "vm.test:8428")
    assert ("Traceback" in journal) is (statut == 401)
    sans_fuite(journal, passe=passe)


def test_identifiants_url_vers_valkey(monkeypatch):
    """La page admin lit les WARNING et ERROR depuis Valkey, sans passer par le formateur du fichier."""
    passe, écrits = "V7f3Hs-base", []
    monkeypatch.setattr(logging_config, "store_log_entry", lambda client, niveau, entrée: écrits.append(entrée))
    handler = logging_config.RedisLogHandler(SimpleNamespace(redis_client=object()), "redis://valkey.test:6379/0")
    try:
        raise ValueError(f"refus de http://lecteur:{passe}@vm.test/write")
    except ValueError as e:
        handler.emit(logging.LogRecord("src", logging.ERROR, __file__, 1, f"échec : {e}", None, sys.exc_info()))
    handler.flush()
    handler.close()
    (entrée,) = map(json.loads, écrits)
    assert "vm.test/write" in entrée["message"] and "vm.test/write" in entrée["exception"]
    sans_fuite("\n".join(écrits), passe=passe)


@pytest.mark.parametrize("texte", ["contact a@b.test, voir https://hote.test/page", "http://hote.test/?mail=a@b.test"])
def test_arobase_sans_identifiants(texte, journalisation):
    logging.getLogger("src").info(texte)
    ligne_utile(journalisation.tout(), texte)


async def test_entêtes_de_réponse_httpcore(journalisation):
    """Un vrai aller-retour HTTP : MockTransport contourne httpcore, qui écrit les en-têtes reçus à DEBUG."""
    biscuit = "W5c8Rn-session"

    async def servir(lecteur, sortie):
        await lecteur.readuntil(b"\r\n\r\n")
        sortie.write(f"HTTP/1.1 200 OK\r\nSet-Cookie: s={biscuit}\r\nContent-Length: 0\r\n\r\n".encode())
        await sortie.drain()
        sortie.close()

    async with await asyncio.start_server(servir, "127.0.0.1", 0) as serveur:
        async with CLIENT_HTTP(trust_env=False) as client:
            réponse = await client.get(f"http://127.0.0.1:{serveur.sockets[0].getsockname()[1]}/")
    assert réponse.cookies["s"] == biscuit
    journal = journalisation.tout()
    ligne_utile(journal, "httpx", "GET", "200")
    sans_fuite(journal, biscuit=biscuit)


async def test_jeton_home_assistant_websocket(journalisation):
    """L'export Home Assistant envoie son jeton longue durée dans une trame, écrite à DEBUG par websockets."""
    jeton, reçus = "G6j3Yb-longue-durée", []

    async def recevoir(ws):
        reçus.append(json.loads(await ws.recv()))

    async with websockets.serve(recevoir, "127.0.0.1", 0) as serveur:
        async with websockets.connect(f"ws://127.0.0.1:{serveur.sockets[0].getsockname()[1]}/") as ws:
            await ws.send(json.dumps({"type": "auth", "access_token": jeton}))
            await ws.wait_closed()
    assert reçus == [{"type": "auth", "access_token": jeton}]
    sans_fuite(journalisation.tout(), jeton=jeton)


async def test_websocket_entrant_uvicorn(journalisation):
    """uvicorn écrit la poignée de main (cookies à DEBUG, URL à INFO) sur uvicorn.error, même s'il la refuse."""
    biscuit, jeton = "N5t9Wq-session", "C8r3Jm-accès"
    serveur = uvicorn.Server(uvicorn.Config(FastAPI(), port=0, lifespan="off", log_config=None))
    tâche = asyncio.create_task(serveur.serve())
    try:
        async with asyncio.timeout(5):
            while not serveur.started:
                await asyncio.sleep(0.01)
        port = serveur.servers[0].sockets[0].getsockname()[1]
        with pytest.raises(websockets.InvalidStatus):
            await websockets.connect(
                f"ws://127.0.0.1:{port}/flux?access_token={jeton}",
                additional_headers={"Cookie": f"access_token={biscuit}"},
            )
    finally:
        serveur.should_exit = True
        await tâche
    journal = journalisation.tout()
    ligne_utile(journal, "uvicorn.error", "WebSocket /flux", "403")
    sans_fuite(journal, biscuit=biscuit, jeton=jeton)


def test_debug_réservé_à_l_application(journalisation):
    assert logging.getLogger("src.services.sync").isEnabledFor(logging.DEBUG)
    for tiers in ("aiosqlite", "uvicorn.error", "httpcore.http11", "websockets.client", "bibliothèque.inconnue"):
        assert not logging.getLogger(tiers).isEnabledFor(logging.DEBUG), tiers
        assert logging.getLogger(tiers).isEnabledFor(logging.WARNING), tiers


async def test_redirection_vers_la_connexion(journalisation, monkeypatch):
    """Le middleware de redirection voit passer /login?redirect=/oauth/callback?code=…"""
    from src import main

    monkeypatch.setattr(settings, "DEBUG", True)
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://front.test")
    code = "P3s7Lx-code"
    cible = f"/login?redirect=%2Foauth%2Fcallback%3Fcode%3D{code}"
    réponse = await main.fix_redirect_urls(
        SimpleNamespace(), AsyncMock(return_value=RedirectResponse(url=cible))
    )
    assert réponse.headers["location"] == "https://front.test" + cible
    journal = journalisation.tout()
    ligne_utile(journal, "[REDIRECT MIDDLEWARE]", "https://front.test/login")
    sans_fuite(journal, code=code)


def test_configuration_rejouée(journalisation):
    logging_config.setup_logging(debug_sql=False)
    for nom in ("uvicorn.access", "uvicorn.error", "httpx"):
        assert len(logging.getLogger(nom).filters) == 1, nom


@pytest.mark.parametrize("arguments", [None, ("bref",)])
def test_accès_atypique(arguments, journalisation):
    message = "Accès atypique" if arguments is None else "Accès atypique %s"
    émetteur = logging.getLogger("uvicorn.access")
    émetteur.handle(émetteur.makeRecord(émetteur.name, logging.INFO, __file__, 1, message, arguments, None))
    ligne_utile(journalisation.tout(), "uvicorn.access", "Accès atypique")


async def test_exception_sql(moteur, journalisation):
    témoin = "Q2v5Lt-paramètre"
    async with moteur.connect() as connexion:
        try:
            await connexion.execute(text("SELECT * FROM table_absente WHERE id = :id"), {"id": témoin})
        except DBAPIError:
            logging.getLogger("src").error("Lecture impossible", exc_info=True)
        else:
            pytest.fail("La requête aurait dû échouer")
    journal = journalisation.tout()
    ligne_utile(journal, "Lecture impossible")
    ligne_utile(journal, "[SQL:", "SELECT * FROM table_absente")
    sans_fuite(journal, paramètre=témoin)
    assert moteur.sync_engine.hide_parameters


async def test_paramètres_postgresql():
    moteur = make_engine("postgresql+asyncpg://localhost/essai")
    try:
        assert moteur.sync_engine.hide_parameters, "PostgreSQL inclut les paramètres dans les exceptions"
    finally:
        await moteur.dispose()


async def test_détail_postgresql(postgres_url, journalisation, monkeypatch):  # noqa: F811
    """Le serveur recopie la ligne refusée dans DETAIL, que hide_parameters ne voit pas."""
    secret, écrits = "D9k4Vx-client", []
    monkeypatch.setattr(logging_config, "store_log_entry", lambda client, niveau, entrée: écrits.append(entrée))
    valkey = logging_config.RedisLogHandler(SimpleNamespace(redis_client=object()), "redis://valkey.test:6379/0")
    logging.getLogger().addHandler(valkey)
    moteur = make_engine(postgres_url)
    try:
        async with moteur.connect() as connexion:
            await connexion.execute(text("CREATE TEMP TABLE compte (secret text UNIQUE, email text NOT NULL)"))
            await connexion.execute(text("INSERT INTO compte VALUES (:s, 'a')"), {"s": secret})
            await connexion.commit()
            for email, contrainte in ((None, "email"), ("b", "compte_secret_key")):
                with pytest.raises(DBAPIError) as erreur:
                    await connexion.execute(text("INSERT INTO compte VALUES (:s, :e)"), {"s": secret, "e": email})
                await connexion.rollback()
                assert secret in str(erreur.value)
                logging.getLogger("src").error(f"Refus {contrainte} : {erreur.value}", exc_info=erreur.value)
                logging.getLogger("src").error(f"Refus répr : {erreur.value.orig!r}")
    finally:
        await moteur.dispose()
        valkey.flush()
    journal = journalisation.tout()
    ligne_utile(journal, "Refus", "compte_secret_key")
    ligne_utile(journal, "violates not-null constraint")
    ligne_utile(journal, "[SQL:", "INSERT INTO compte")
    assert écrits
    sans_fuite(journal + "\n" + "\n".join(écrits), secret=secret)


@pytest.mark.parametrize("en_lot", [False, True], ids=["unitaire", "executemany"])
async def test_valeur_refusée_par_asyncpg(postgres_url, journalisation, monkeypatch, en_lot):  # noqa: F811
    """asyncpg cite la valeur d'un autre type que prévu dans son message, que hide_parameters ne voit pas (MED-331)."""
    témoin, écrits = "capucine@edelweiss.test", []
    monkeypatch.setattr(logging_config, "store_log_entry", lambda client, niveau, entrée: écrits.append(entrée))
    valkey = logging_config.RedisLogHandler(SimpleNamespace(redis_client=object()), "redis://valkey.test:6379/0")
    logging.getLogger().addHandler(valkey)
    valeurs = {"e": [témoin]}
    moteur = make_engine(postgres_url)
    try:
        async with moteur.connect() as connexion:
            await connexion.execute(text("CREATE TEMP TABLE compte (email text)"))
            with pytest.raises(DBAPIError) as erreur:
                await connexion.execute(text("INSERT INTO compte VALUES (:e)"), [valeurs, valeurs] if en_lot else valeurs)
            assert témoin in str(erreur.value)
            logging.getLogger("src").error(f"Refus : {erreur.value}", exc_info=erreur.value)
            logging.getLogger("src").error(f"Refus répr : {erreur.value.orig!r}")
    finally:
        await moteur.dispose()
        valkey.flush()
    journal = journalisation.tout()
    ligne_utile(journal, "Refus", "invalid input for query argument $1", "***")
    ligne_utile(journal, "[SQL:", "INSERT INTO compte")
    assert écrits
    sans_fuite(journal + "\n" + "\n".join(écrits), adresse=témoin)


async def test_requête_sqlite_réussie(moteur, journalisation):
    témoin = "L3b7Xt-paramètre"
    async with moteur.connect() as connexion:
        résultat = await connexion.scalar(text("SELECT :valeur"), {"valeur": témoin})
    assert résultat == témoin
    logging.getLogger("src").info("Lecture SQLite réussie")
    ligne_utile(journalisation.fichier.read_text(), "Lecture SQLite réussie")
    sans_fuite(journalisation.tout(), paramètre=témoin)


async def test_renouvellement_en_échec(journalisation):
    async def échouer():
        raise RuntimeError("renouvellement indisponible")

    résultat = await enedis._await_global_token_renewal(asyncio.create_task(échouer()), leader=True)
    assert résultat == enedis.TokenError.ENEDIS_UNAVAILABLE
    journalisation.tout()
    fichier = journalisation.fichier.read_text()
    ligne_utile(fichier, "[TOKEN ERROR]")
    assert not journalisation.erreurs, journalisation.erreurs
    assert "Traceback" in fichier and "RuntimeError: renouvellement indisponible" in fichier


def test_format_nginx():
    config = (RACINE / "apps/web/nginx.conf").read_text()
    config = re.sub(r"(?m)\s*#.*$", "", config)
    formats = dict(re.findall(r"\blog_format\s+(\w+)\s+([^;]+);", config))
    assert formats, "nginx utilise le format implicite qui inclut la requête complète et le referer"
    directives = [d.split() for d in re.findall(r"\baccess_log\s+([^;]+);", config) if d.split() != ["off"]]
    assert directives, "Sans access_log, celui de l’image (format main, URL entière) s’applique"
    assert all(len(d) > 1 and d[1] in formats for d in directives), "Un access_log garde le format implicite"
    interdits = {"request", "request_uri", "args", "query_string", "is_args", "http_referer", "request_body"}
    interdits |= {"http_cookie", "http_authorization"}
    # Le chemin demandé, coupé au « ? » par une map : $uri vaut /index.html après le try_files de la SPA
    chemins = set(re.findall(r"\bmap\s+\$request_uri\s+\$(\w+)", config))
    assert chemins, "Le chemin demandé sans ses paramètres doit venir d’une map sur $request_uri"
    for _, nom, *_ in directives:
        variables = set(re.findall(r"\$\{?(\w+)", formats[nom]))
        assert not variables & interdits, variables & interdits
        assert not [v for v in variables if v.startswith(("arg_", "cookie_"))]
        assert {"request_method", "status"} <= variables and variables & chemins


def test_erreurs_du_proxy_nginx():
    """nginx cite la requête et le Referer entiers dans ses erreurs de proxy (niveau error), sans format réglable."""
    script = (RACINE / "apps/web/runtime-config.sh").read_text()
    bloc = re.search(r"(?ms)^location /api/ \{(.*?)^\}", script)
    assert bloc and re.search(r"(?m)^\s*error_log\s+/var/log/nginx/error\.log\s+crit;", bloc[1])


def test_cause_dun_backend_muet_au_journal_dacces():
    """La cause n'étant plus au journal d'erreurs, le journal d'accès la porte, en fin de ligne et sans valeur sensible."""
    config = re.sub(r"(?m)\s*#.*$", "", (RACINE / "apps/web/nginx.conf").read_text())
    format_acces = re.search(r"\blog_format\s+med_sans_parametres\s+([^;]+);", config)
    assert format_acces
    ligne = "".join(re.findall(r"'([^']*)'", format_acces[1]))
    champs = ("upstream_addr", "upstream_status", "upstream_connect_time", "upstream_response_time")
    # En dernier : un outil qui lit les premiers champs par position n'est pas décalé
    assert ligne.endswith(" " + " ".join(f'{c}="${c}"' for c in champs)), ligne


# Homonymes sans rapport avec un secret : (fichier, identifiant). Une entrée devenue inutile fait échouer la garde.
HOMONYMES = {
    # Code public d'un type d'offre tarifaire (BASE, HC_HP, TEMPO…)
    ("apps/api/src/services/offers/registry.py", "code"),
}

NIVEAUX = {"debug", "info", "warning", "warn", "error", "exception", "critical", "fatal", "log"}


def sensible(nom):
    nom = nom.lower()
    return (
        nom
        in {
            "token",
            "code",
            "state",
            "authorization",
            "reset_url",
            "verification_url",
            "webhook_url",
            "api_key",
            "cookie",
            "email",
            "emails",
        }
        or nom.endswith(("_token", "_email", "_emails"))
        or "secret" in nom
        or "password" in nom
    )


def valeurs_écrites(expr):
    """Suit la valeur affichée, en ignorant les prédicats et les propriétés de ses métadonnées."""
    if isinstance(expr, ast.IfExp):
        yield from valeurs_écrites(expr.body)
        yield from valeurs_écrites(expr.orelse)
    elif isinstance(expr, ast.Compare) or isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return
    elif isinstance(expr, ast.Name):
        if sensible(expr.id):
            yield expr.id
    elif isinstance(expr, ast.Attribute):
        if sensible(expr.attr):
            yield expr.attr
    elif isinstance(expr, ast.Call):
        if isinstance(expr.func, ast.Name) and expr.func.id in {"len", "bool", "type"}:
            return
        if isinstance(expr.func, ast.Attribute):
            yield from valeurs_écrites(expr.func.value)
        for arg in [*expr.args, *(m.value for m in expr.keywords)]:
            yield from valeurs_écrites(arg)
    else:
        if isinstance(expr, ast.Subscript) and isinstance(expr.slice, ast.Constant):
            clé = expr.slice.value
            if isinstance(clé, str) and sensible(clé):
                yield clé
        for enfant in ast.iter_child_nodes(expr):
            yield from valeurs_écrites(enfant)


def nom_final(expr):
    """`logger` pour `logger` comme pour `self.logger` (scrapers de tarifs)."""
    return expr.id if isinstance(expr, ast.Name) else expr.attr if isinstance(expr, ast.Attribute) else None


def violations(source, fichier):
    fautes = []
    for appel in ast.walk(ast.parse(source)):
        if not isinstance(appel, ast.Call):
            continue
        fonction = appel.func
        impression = isinstance(fonction, ast.Name) and fonction.id == "print"
        if not impression and not (
            isinstance(fonction, ast.Attribute)
            and fonction.attr in NIVEAUX
            and nom_final(fonction.value) in {"logger", "_logger", "logging", "log"}
        ):
            continue
        arguments = appel.args[1:] if not impression and fonction.attr == "log" else appel.args
        options = {"sep", "end"} if impression else {"msg", "args", "extra"}
        expressions = [*arguments, *(m.value for m in appel.keywords if m.arg in options)]
        for expr in expressions:
            for nom in valeurs_écrites(expr):
                fautes.append(f"{fichier}:{expr.lineno} {nom}")
    return fautes


def test_détecteur_sur_extraits():
    fautifs = {
        'logger.info("%s", code[:20])': "code",
        'print(f"{obj.client_secret}")': "client_secret",
        'logging.error(str(d["Authorization"]))': "Authorization",
        'log.log(20, token if ok else "-")': "token",
        'print("ok" if ok else user.password)': "password",
        "logger.debug(msg=requête.state)": "state",
        "print(secret.encode())": "secret",
        'self.logger.warning(f"{token[:4]}")': "token",
        'logger.info(f"{current_user.email}")': "email",
        'logger.warning("%s", admin_email)': "admin_email",
        'logger.debug(d["email"])': "email",
        "print(settings.ADMIN_EMAILS)": "ADMIN_EMAILS",
        "logger.error(emails)": "emails",
    }
    for source, nom in fautifs.items():
        assert violations(source, "essai") == [f"essai:1 {nom}"]
    permis = [
        'logger.debug("oui" if access_token else "non")',
        "print(code == state, password is None)",
        'log.info("%s %s %s", bool(token), len(secret), type(cookie).__name__)',
        "print(not token, réponse.status_code, demande.state.identifiant)",
        "logger.info(user.email_verified, len(admin_emails), settings.REQUIRE_EMAIL_VERIFICATION, user.id)",
    ]
    for source in permis:
        assert not violations(source, "essai"), source


def test_aucune_valeur_sensible_dans_les_appels():
    fautes, utiles = [], set()
    for chemin in sorted((RACINE / "apps/api/src").rglob("*.py")):
        fichier = chemin.relative_to(RACINE).as_posix()
        for faute in violations(chemin.read_text(), fichier):
            homonyme = (fichier, faute.rsplit(" ", 1)[1])
            if homonyme in HOMONYMES:
                utiles.add(homonyme)
            else:
                fautes.append(faute)
    assert not fautes, "\n" + "\n".join(fautes)
    assert utiles == HOMONYMES, f"Exceptions inutiles : {HOMONYMES - utiles}"
