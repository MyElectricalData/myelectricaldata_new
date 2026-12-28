# ruff: noqa: F811
"""Limites en octets pour les mots de passe et compatibilité des anciens comptes."""

import bcrypt
import pytest
from sqlalchemy import select

from src.models import User
from tests.unit.med287_aide import BEARER, EMAIL, MDP, RESET, application, banc, corps, meme_reponse, url_base  # noqa: F401
from tests.unit.postgres_reel import postgres_url  # noqa: F401

NOUVEL_EMAIL = "nouveau@example.com"
COURT = "NouveauMot123"
LIMITE = "Aa12" + "é" * 34
SURROGATE = "Invalide1\ud800"
ROUTES = ["signup", "reset-password", "update-password"]
MESSAGE = (
    "Le mot de passe dépasse la limite de 72 octets (un caractère accentué en compte 2). "
    "Choisissez un mot de passe plus court."
)


async def connexion(banc, mdp, email=EMAIL):
    return await banc.poster("login", email=email, password=mdp)


async def ecrire(banc, route, mdp, *, email=NOUVEL_EMAIL, jeton=RESET, ancien=MDP):
    if route == "signup":
        return await banc.poster(route, email=email, password=mdp)
    if route == "reset-password":
        return await banc.poster(route, token=jeton, new_password=mdp)
    return await banc.poster(route, headers=BEARER, old_password=ancien, new_password=mdp)


async def refus_ascii(banc, route):
    reponse = await ecrire(banc, route, COURT, email=EMAIL, jeton="inconnu", ancien="incorrect")
    code = {"signup": "USER_EXISTS", "reset-password": "INVALID_TOKEN", "update-password": "INVALID_PASSWORD"}
    assert reponse.status_code < 400 and reponse.json()["success"] is False
    assert reponse.json()["error"]["code"] == code[route]
    return reponse


async def comptes(banc):
    async with banc.sessions() as db:
        return dict((await db.execute(select(User.email, User.hashed_password))).all())


def succes(reponse):
    assert reponse.is_success, reponse.text
    assert reponse.json()["success"] is True


@pytest.mark.parametrize("mdp", ["a" * 73, "é" * 37, SURROGATE], ids=["ascii-73", "accents-74", "surrogate"])
async def test_login_incorrect(banc, mdp):
    temoin = await connexion(banc, "incorrect")
    assert temoin.status_code == 200 and temoin.json()["error"]["code"] == "INVALID_CREDENTIALS"
    meme_reponse(await connexion(banc, mdp), temoin)


@pytest.mark.parametrize("ancien", ["a" * 73, SURROGATE], ids=["ascii-73", "surrogate"])
async def test_ancien_mdp_incorrect(banc, ancien):
    temoin = await refus_ascii(banc, "update-password")
    meme_reponse(await ecrire(banc, "update-password", COURT, ancien=ancien), temoin)


@pytest.mark.parametrize("route", ["login", "update-password"])
@pytest.mark.parametrize("ancien", ["Ab1" + "x" * 70, "Aa1" + "é" * 35], ids=["ascii", "accent-coupe"])
async def test_compte_ancien(banc, ancien, route):
    octets = ancien.encode()
    assert len(octets) > 72
    if "é" in ancien:
        assert octets[71:73] == "é".encode()
    async with banc.sessions() as db:
        user = (await db.scalars(select(User).where(User.email == EMAIL))).one()
        user.hashed_password = bcrypt.hashpw(octets[:72], bcrypt.gensalt(rounds=4)).decode()
        await db.commit()
    if route == "login":
        temoin = await connexion(banc, "incorrect")
        assert temoin.json()["error"]["code"] == "INVALID_CREDENTIALS"
        reponse = await connexion(banc, ancien)
    else:
        temoin = await refus_ascii(banc, route)
        reponse = await ecrire(banc, route, COURT, ancien=ancien)
    assert reponse.status_code == temoin.status_code
    succes(reponse)
    if route == "update-password":
        succes(await connexion(banc, COURT))


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("mdp", ["Aa1" + "x" * 70, "Aa1" + "é" * 35], ids=["ascii-73", "accents-73"])
async def test_nouveau_mdp_trop_long(banc, route, mdp):
    assert len(mdp.encode()) == 73
    avant = await comptes(banc)
    temoin = await refus_ascii(banc, route)
    reponse = await ecrire(banc, route, mdp)
    assert await comptes(banc) == avant
    assert reponse.status_code == temoin.status_code, reponse.text
    attendu = corps(temoin)
    attendu["error"].update(code="PASSWORD_TOO_LONG", message=MESSAGE)
    assert corps(reponse) == attendu
    if route == "reset-password":
        succes(await ecrire(banc, route, COURT))
        succes(await connexion(banc, COURT))


@pytest.mark.parametrize("route", ROUTES)
async def test_nouveau_mdp_72_octets(banc, route):
    assert len(LIMITE.encode()) == 72
    temoin = await refus_ascii(banc, route)
    reponse = await ecrire(banc, route, LIMITE)
    assert reponse.status_code == temoin.status_code
    succes(reponse)
    succes(await connexion(banc, LIMITE, NOUVEL_EMAIL if route == "signup" else EMAIL))


@pytest.mark.parametrize("route", ROUTES)
async def test_nouveau_mdp_surrogate(banc, route):
    avant = await comptes(banc)
    temoin = await refus_ascii(banc, route)
    reponse = await ecrire(banc, route, SURROGATE)
    assert await comptes(banc) == avant
    if route == "signup":
        assert reponse.status_code < 500
    else:
        assert reponse.status_code == temoin.status_code
        assert reponse.json()["success"] is temoin.json()["success"]
