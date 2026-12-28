# ruff: noqa: F811
"""Authentification et traitement des octets reçus sur les routes de comptes."""

import base64
import secrets
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlencode

import pytest
from sqlalchemy import event
from starlette.requests import Request

from src.middleware import auth
from tests.unit.med287_aide import BEARER, CLIENT, MDP, SECRET, application, banc, meme_reponse, url_base  # noqa: F401
from tests.unit.postgres_reel import postgres_url  # noqa: F401


async def jeton(banc, format_, identifiant=CLIENT, secret=SECRET):
    champs = {"client_id": identifiant, "client_secret": secret}
    if format_ == "basic":
        valeur = base64.b64encode(f"{identifiant}:{secret}".encode())
        return await banc.http.post("/accounts/token", headers=[(b"authorization", b"Basic " + valeur)])
    if format_ == "multipart":
        contenu = b"".join(
            f'--med287\r\nContent-Disposition: form-data; name="{nom}"\r\n\r\n{valeur}\r\n'.encode()
            for nom, valeur in champs.items()
        ) + b"--med287--\r\n"
        mime = "multipart/form-data; boundary=med287"
    else:
        contenu = urlencode(champs).encode("ascii")
        mime = "application/x-www-form-urlencoded"
    return await banc.http.post("/accounts/token", content=contenu, headers={"content-type": mime})


@pytest.mark.parametrize("format_", ["formulaire", "multipart", "basic"])
@pytest.mark.parametrize("secret", ["é", "\u200b", "\xa0", "🙂", SECRET + "\u200b", "\0", SECRET + "\0"],
                         ids=["accent", "invisible", "insecable", "emoji", "suffixe-invisible", "nul", "suffixe-nul"])
async def test_secret(banc, format_, secret):
    assert (await jeton(banc, format_)).status_code == 200
    temoin = await jeton(banc, format_, secret="incorrect")
    assert temoin.status_code == 401
    meme_reponse(await jeton(banc, format_, secret=secret), temoin)


@pytest.mark.parametrize("identifiant", ["inconnué", "inconnu\0"], ids=["accent", "nul"])
async def test_client_inconnu(banc, identifiant):
    temoin = await jeton(banc, "formulaire", "inconnu")
    assert temoin.status_code == 401
    meme_reponse(await jeton(banc, "formulaire", identifiant), temoin)


@pytest.mark.parametrize("identifiants", [f"{CLIENT}:\xe9", f"{CLIENT}:{SECRET}\xa0", "inconnu\xe9:X"],
                         ids=["secret", "suffixe-insecable", "client"])
async def test_basic_latin1(banc, identifiants):
    """Un client HTTP peut encoder l'en-tête Basic en latin-1 : mauvais secret, pas identifiants absents."""
    temoin = await jeton(banc, "basic", secret="incorrect")
    assert temoin.status_code == 401
    valeur = base64.b64encode(identifiants.encode("latin-1"))
    meme_reponse(await banc.http.post("/accounts/token", headers=[(b"authorization", b"Basic " + valeur)]), temoin)


async def test_comparaison_en_octets(banc, monkeypatch):
    temoin = await jeton(banc, "formulaire", secret="incorrect")
    assert temoin.status_code == 401
    espion = Mock(wraps=secrets.compare_digest)
    monkeypatch.setattr(secrets, "compare_digest", espion)
    reponse = await jeton(banc, "formulaire", secret="é")
    assert any(
        len(appel.args) == 2 and all(isinstance(arg, bytes) for arg in appel.args)
        for appel in espion.call_args_list
    ), espion.call_args_list
    meme_reponse(reponse, temoin)


COOKIE_NUL = br'access_token="X\000"'


@pytest.mark.parametrize("methode,route", [("GET", "me"), ("POST", "toggle-admin-sharing")], ids=["lecture", "ecriture"])
@pytest.mark.parametrize("nom,valeur", [(b"authorization", "Bearer é".encode()), (b"cookie", COOKIE_NUL),
                                       (b"cookie", b'access_token="\xe9"')], ids=["bearer-accent", "cookie-nul", "cookie-accent"])
async def test_acces(banc, methode, route, nom, valeur):
    url = "/accounts/" + route
    ok = await banc.http.request(methode, url, headers=BEARER)
    assert ok.status_code == 200 and ok.json()["success"]
    mauvais = b"Bearer X" if nom == b"authorization" else b'access_token="X"'
    temoin = await banc.http.request(methode, url, headers=[(nom, mauvais)])
    assert temoin.status_code == 401
    meme_reponse(await banc.http.request(methode, url, headers=[(nom, valeur)]), temoin)


async def test_acces_optionnel(banc):
    async with banc.sessions() as db:
        for valeur in (b"inconnu", b"X%00"):
            requete = Request({"type": "http", "method": "GET", "headers": [], "query_string": b"access_token=" + valeur})
            assert await auth.get_current_user_optional(requete, db) is None


async def demander(banc, route, valeur):
    if route == "client":
        return await jeton(banc, "formulaire", valeur)
    if route == "cookie":
        cookie = COOKIE_NUL if "\0" in valeur else b'access_token="X"'
        return await banc.http.get("/accounts/me", headers=[(b"cookie", cookie)])
    if route == "verify-email":
        return await banc.http.get("/accounts/verify-email?" + urlencode({"token": valeur}))
    if route == "reset-password":
        return await banc.poster(route, token=valeur, new_password=MDP)
    return await banc.poster(route, email=valeur + "@example.com")


def verifier_temoin(route, reponse):
    if route in ("client", "cookie"):
        assert reponse.status_code == 401
    else:
        assert reponse.status_code == 200
        if route in ("forgot-password", "resend-verification"):
            assert reponse.json()["success"] is True
        else:
            assert reponse.json()["error"]["code"] == "INVALID_TOKEN"


@pytest.mark.parametrize("route", ["client", "cookie", "verify-email", "reset-password", "forgot-password",
                                   "resend-verification"])
async def test_nul_avant_sql_et_cache(banc, route, monkeypatch):
    temoin = await demander(banc, route, "X")
    verifier_temoin(route, temoin)
    sql = Mock()
    local = AsyncMock(wraps=auth.get_cached_user)
    partage = AsyncMock(wraps=auth.get_shared_user)
    monkeypatch.setattr(auth, "get_cached_user", local)
    monkeypatch.setattr(auth, "get_shared_user", partage)
    event.listen(banc.engine.sync_engine, "before_cursor_execute", sql)
    try:
        reponse = await demander(banc, route, "X\0")
    finally:
        event.remove(banc.engine.sync_engine, "before_cursor_execute", sql)
    if route == "cookie":
        assert (sql.call_count, local.call_count, partage.call_count) == (0, 0, 0)
    else:
        assert sql.call_count == 0
    meme_reponse(reponse, temoin)


@pytest.mark.parametrize("route,cas", [
    ("verify-email", "accent"), ("verify-email", "nul"),
    ("reset-password", "accent"), ("reset-password", "nul"), ("reset-password", "surrogate"),
    ("forgot-password", "nul"), ("forgot-password", "surrogate"),
    ("resend-verification", "nul"), ("resend-verification", "surrogate"),
])
async def test_valeur_inconnue(banc, route, cas):
    valeur = {"accent": "Xé", "nul": "X\0", "surrogate": "X\ud800"}[cas]
    temoin = await demander(banc, route, "X")
    verifier_temoin(route, temoin)
    meme_reponse(await demander(banc, route, valeur), temoin)
