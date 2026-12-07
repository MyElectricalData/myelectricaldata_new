"""Contrat d'authentification sans chargement massif des utilisateurs."""

import secrets

import pytest
from fastapi import HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.config import settings
from src.middleware import auth
from src.models import Base, User
from src.utils import create_access_token


@pytest.fixture
async def donnees(monkeypatch):
    """Créer des utilisateurs et une session dont la carte d'identité est vide."""
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", False)
    monkeypatch.setattr(type(settings), "CLIENT_MODE", property(lambda self: False))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        utilisateurs = [
            User(email=f"user{i}@example.test", hashed_password="hash-test",
                 client_id=secrets.token_urlsafe(24), client_secret=secrets.token_urlsafe(48),
                 is_active=True, email_verified=True)
            for i in range(60)
        ]
        inactif = User(email="inactif@example.test", hashed_password="hash-test",
                       client_id=secrets.token_urlsafe(24), client_secret="secret-inactif-test",
                       is_active=False, email_verified=True)
        session.add_all([*utilisateurs, inactif])
        await session.commit()
        identifiant, secret = utilisateurs[-1].id, utilisateurs[-1].client_secret
        session.expunge_all()
        del utilisateurs, inactif
        yield session, identifiant, secret
    await engine.dispose()


def _request(token=None):
    """Construire une requête ASGI minimale sans cookie."""
    headers = [] if token is None else [(b"authorization", f"Bearer {token}".encode())]
    return Request({"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": headers})


async def _authentifier(variante, session, token):
    """Appeler directement la variante demandée."""
    if variante == "obligatoire":
        return await auth.get_current_user(
            _request(), oauth_token=None,
            bearer_token=HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), db=session,
        )
    return await auth.get_current_user_optional(_request(token), session)


@pytest.mark.parametrize("variante", ["obligatoire", "optionnelle"])
async def test_secret_valide(donnees, variante):
    """Un secret valide identifie son propriétaire."""
    session, identifiant, secret = donnees
    assert (await _authentifier(variante, session, secret)).id == identifiant


@pytest.mark.parametrize("variante", ["obligatoire", "optionnelle"])
@pytest.mark.parametrize("secret", ["secret-inconnu-test", "secret-inactif-test"], ids=["inconnu", "inactif"])
async def test_secret_refuse(donnees, variante, secret):
    """Un secret inconnu ou inactif ne donne pas accès."""
    session, _, _ = donnees
    if variante == "obligatoire":
        with pytest.raises(HTTPException) as exc:
            await _authentifier(variante, session, secret)
        assert exc.value.status_code == 401
    else:
        assert await _authentifier(variante, session, secret) is None


@pytest.mark.parametrize("variante", ["obligatoire", "optionnelle"])
async def test_jwt_valide_sans_comparaison_de_secret(donnees, variante, monkeypatch):
    """Un JWT valide identifie l'utilisateur sans comparer de secret client."""
    session, identifiant, _ = donnees
    token = create_access_token({"sub": identifiant})

    def comparaison_interdite(*args):
        pytest.fail("Le JWT ne doit pas déclencher de comparaison de secret client")

    monkeypatch.setattr(auth.secrets, "compare_digest", comparaison_interdite)
    assert (await _authentifier(variante, session, token)).id == identifiant


@pytest.mark.parametrize("variante", ["obligatoire", "optionnelle"])
@pytest.mark.parametrize("connu", [True, False], ids=["valide", "inconnu"])
async def test_nombre_utilisateurs_charges(donnees, variante, connu):
    """Une recherche de secret ne charge que l'utilisateur correspondant."""
    session, identifiant, secret = donnees
    charges = []

    def compter(user, context):
        charges.append(user.id)

    event.listen(User, "load", compter)
    try:
        if connu:
            assert (await _authentifier(variante, session, secret)).id == identifiant
        elif variante == "obligatoire":
            with pytest.raises(HTTPException) as exc:
                await _authentifier(variante, session, "secret-inconnu-test")
            assert exc.value.status_code == 401
        else:
            assert await _authentifier(variante, session, "secret-inconnu-test") is None
    finally:
        event.remove(User, "load", compter)
    limite = 1 if connu else 0
    assert len(charges) <= limite, f"{len(charges)} utilisateurs chargés, maximum attendu : {limite}"


@pytest.mark.parametrize("variante", ["obligatoire", "optionnelle"])
async def test_nombre_comparaisons_secret(donnees, variante, monkeypatch):
    """Une authentification effectue au plus une comparaison de secret."""
    session, identifiant, secret = donnees
    original = auth.secrets.compare_digest
    appels = 0

    def compter(*args):
        nonlocal appels
        appels += 1
        return original(*args)

    monkeypatch.setattr(auth.secrets, "compare_digest", compter)
    assert (await _authentifier(variante, session, secret)).id == identifiant
    assert appels <= 1, f"{appels} comparaisons de secrets, maximum attendu : 1"
