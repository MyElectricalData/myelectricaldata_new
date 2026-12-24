"""Capture non bloquante lors de l'authentification par secret."""
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from src.config import settings
from src.middleware import auth
from src.models import Base, User
from src.services import client_versions as cv
from src.services.cache import cache_service
from src.utils import create_access_token

CLAIM_SHARED_ORIGINAL = getattr(cv, 'claim_shared', None)

@pytest.fixture(autouse=True)
def throttle():
    cv.reset_throttle()

@pytest.fixture
async def contexte(monkeypatch):
    cv.reset_throttle()
    monkeypatch.setattr(settings, 'REQUIRE_EMAIL_VERIFICATION', False)
    monkeypatch.setattr(type(settings), 'CLIENT_MODE', property(lambda self: False))
    monkeypatch.setattr(cache_service, 'redis_client', None)
    monkeypatch.setattr(cv, 'claim_shared', AsyncMock(return_value=True), raising=False)
    moteur = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with moteur.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(moteur, expire_on_commit=False)() as session:
        admin = User(email='admin249@example.test', hashed_password='hash', client_id='id249', client_secret='secret249', is_active=True, email_verified=True, is_admin=True)
        cible = User(email='cible249@example.test', hashed_password='hash', client_id='cible249', client_secret='cible-secret249', is_active=True, admin_data_sharing=True)
        inactif = User(email='inactif249@example.test', hashed_password='hash', client_id='inactif249', client_secret='inactif-secret249', is_active=False)
        session.add_all([admin, cible, inactif])
        await session.commit()
        appels = []
        async def enregistrer(uid, info):
            appels.append((uid, info.family, info.version))
        monkeypatch.setattr(cv, 'record_client_version', enregistrer)
        yield session, admin, cible, appels, moteur
        await cv.drain()
    await moteur.dispose()

def requete(token, ua='MyElectricalData-Client/2.49.2', extra=(), cookie=False):
    headers = [(b'user-agent', ua.encode())]
    headers += [(b'cookie', f'access_token={token}'.encode())] if cookie else [(b'authorization', f'Bearer {token}'.encode())]
    headers += list(extra)
    return Request({'type':'http', 'method':'GET', 'path':'/', 'query_string':b'', 'headers':headers})

async def appeler(variante, session, token, ua='MyElectricalData-Client/2.49.2', cookie=False):
    req = requete(token, ua, cookie=cookie)
    if variante == 'obligatoire':
        return await auth.get_current_user(req, oauth_token=None, bearer_token=None if cookie else HTTPAuthorizationCredentials(scheme='Bearer', credentials=token), db=session)
    return await auth.get_current_user_optional(req, session)

@pytest.mark.parametrize('variante', ['obligatoire', 'optionnelle'])
async def test_secret_et_navigateur(contexte, variante):
    session, user, _, appels, _ = contexte
    assert (await appeler(variante, session, user.client_secret, 'Mozilla/5.0 Chrome/1')).id == user.id
    await cv.drain()
    assert appels == []
    assert (await appeler(variante, session, user.client_secret)).id == user.id
    await cv.drain()
    assert appels == [(user.id, 'MyElectricalData-Client', '2.49.2')]

@pytest.mark.parametrize('variante', ['obligatoire', 'optionnelle'])
async def test_jwt_entete_capture(contexte, variante):
    """POST /accounts/token puis JWT en Bearer : chemin de HomeAssistant, linky-dashboard, node, domoticz."""
    session, user, _, appels, _ = contexte
    jwt = create_access_token({'sub': user.id})
    assert (await appeler(variante, session, jwt)).id == user.id
    assert (await appeler(variante, session, jwt, 'HomeAssistant/2026.12.2 aiohttp/3.13.2 Python/3.13')).id == user.id
    await cv.drain()
    assert appels == [(user.id, 'MyElectricalData-Client', '2.49.2'), (user.id, 'HomeAssistant', '2026.12.2')]

@pytest.mark.parametrize('variante', ['obligatoire', 'optionnelle'])
async def test_jwt_cookie_ignore(contexte, variante):
    session, user, _, appels, _ = contexte
    assert (await appeler(variante, session, create_access_token({'sub': user.id}), cookie=True)).id == user.id
    await cv.drain()
    assert appels == []

async def test_jwt_cookie_prioritaire_sur_entete(contexte):
    """get_current_user préfère le cookie : la session du navigateur reste non capturée même avec un Bearer."""
    session, user, _, appels, _ = contexte
    jwt = create_access_token({'sub': user.id})
    req = requete(jwt, extra=[(b'cookie', f'access_token={jwt}'.encode())])
    actuel = await auth.get_current_user(req, oauth_token=None, bearer_token=HTTPAuthorizationCredentials(scheme='Bearer', credentials=jwt), db=session)
    assert actuel.id == user.id
    await cv.drain()
    assert appels == []

async def test_jwt_parametre_requete_ignore(contexte):
    """Retour OAuth du navigateur (?access_token=) : pas un outil client."""
    session, user, _, appels, _ = contexte
    jwt = create_access_token({'sub': user.id})
    req = Request({'type':'http', 'method':'GET', 'path':'/', 'query_string':f'access_token={jwt}'.encode(), 'headers':[(b'user-agent', b'MyElectricalData-Client/2.49.2')]})
    assert (await auth.get_current_user_optional(req, session)).id == user.id
    await cv.drain()
    assert appels == []

@pytest.mark.parametrize('variante', ['obligatoire', 'optionnelle'])
async def test_jwt_inactif_ignore(contexte, variante):
    session, _, _, appels, _ = contexte
    inactif = (await session.execute(select(User).where(User.client_id == 'inactif249'))).scalar_one()
    jwt = create_access_token({'sub': inactif.id})
    if variante == 'obligatoire':
        with pytest.raises(HTTPException):
            await appeler(variante, session, jwt)
    else:
        assert await appeler(variante, session, jwt) is None
    await cv.drain()
    assert appels == []

@pytest.mark.parametrize('variante', ['obligatoire', 'optionnelle'])
@pytest.mark.parametrize('secret', ['inconnu249', 'inactif-secret249'])
async def test_echec_ignore(contexte, variante, secret):
    session, _, _, appels, _ = contexte
    if variante == 'obligatoire':
        with pytest.raises(HTTPException):
            await appeler(variante, session, secret)
    else:
        assert await appeler(variante, session, secret) is None
    await cv.drain()
    assert appels == []

async def test_client_mode_ignore(contexte, monkeypatch):
    session, user, _, appels, _ = contexte
    from src.services import client_auth
    monkeypatch.setattr(type(settings), 'CLIENT_MODE', property(lambda self: True))
    monkeypatch.setattr(client_auth, 'get_or_create_local_user', AsyncMock(return_value=user))
    assert (await appeler('obligatoire', session, user.client_secret)).id == user.id
    await cv.drain()
    assert appels == []

@pytest.mark.parametrize('jeton', ['secret', 'jwt'])
async def test_client_mode_optionnelle_ignore(contexte, monkeypatch, jeton):
    """En mode client (SQLite local), get_current_user_optional n'a pas de retour anticipé : la garde est dans la capture."""
    session, user, _, appels, _ = contexte
    monkeypatch.setattr(type(settings), 'CLIENT_MODE', property(lambda self: True))
    token = user.client_secret if jeton == 'secret' else create_access_token({'sub': user.id})
    assert (await appeler('optionnelle', session, token)).id == user.id
    await cv.drain()
    assert appels == []

@pytest.mark.parametrize('jeton', ['secret', 'jwt'])
async def test_impersonation(contexte, jeton):
    session, admin, cible, appels, _ = contexte
    token = admin.client_secret if jeton == 'secret' else create_access_token({'sub': admin.id})
    req = requete(token, extra=[(b'x-impersonate-user-id', cible.id.encode())])
    actuel = await auth.get_current_user(req, oauth_token=None, bearer_token=HTTPAuthorizationCredentials(scheme='Bearer', credentials=token), db=session)
    assert (await auth.get_impersonation_context(req, current_user=actuel, db=session)).id == cible.id
    await cv.drain()
    assert [a[0] for a in appels] == [admin.id]

async def test_throttle_auth(contexte):
    session, user, _, appels, _ = contexte
    for ua in ['Client/1', 'Client/1', 'Client/2']:
        assert (await appeler('obligatoire', session, user.client_secret, ua)).id == user.id
    await cv.drain()
    assert appels == [(user.id, 'Client', '1'), (user.id, 'Client', '2')]

@pytest.mark.parametrize('panne', ['capture', 'record'])
@pytest.mark.parametrize('variante', ['obligatoire', 'optionnelle'])
async def test_panne_capture_ne_bloque_pas_auth(contexte, monkeypatch, panne, variante):
    session, user, _, _, _ = contexte
    if panne == 'capture':
        def erreur(*args): raise RuntimeError('capture')
        monkeypatch.setattr(cv, 'capture_client_version', erreur)
    else:
        monkeypatch.setattr(cv, 'record_client_version', AsyncMock(side_effect=RuntimeError('stockage')))
    assert (await appeler(variante, session, user.client_secret)).id == user.id
    await cv.drain()

async def test_capture_sans_sql_synchrone(contexte):
    session, user, _, appels, moteur = contexte
    requetes = []
    def compter(*args): requetes.append(1)
    event.listen(moteur.sync_engine, 'before_cursor_execute', compter)
    try:
        avant = len(requetes)
        assert cv.capture_client_version(requete(user.client_secret), user) is None
        assert len(requetes) == avant
        await cv.drain()
        assert len(appels) == 1
    finally:
        event.remove(moteur.sync_engine, 'before_cursor_execute', compter)

@pytest.mark.parametrize('variante', ['obligatoire', 'optionnelle'])
@pytest.mark.parametrize('panne', ['absent', 'exception'])
async def test_valkey_indisponible(contexte, monkeypatch, variante, panne):
    session, user, _, appels, _ = contexte
    assert CLAIM_SHARED_ORIGINAL is not None, "le service doit exposer claim_shared pour réserver la version"
    monkeypatch.setattr(cv, 'claim_shared', CLAIM_SHARED_ORIGINAL)
    if panne == 'exception':
        class ValkeyEnPanne:
            async def get(self, *args):
                raise ConnectionError('Valkey indisponible')

            async def set(self, *args, **kwargs):
                raise ConnectionError('Valkey indisponible')
        monkeypatch.setattr(cache_service, 'redis_client', ValkeyEnPanne())
    assert (await appeler(variante, session, user.client_secret)).id == user.id
    await cv.drain()
    assert appels == [], "aucune écriture quand Valkey est indisponible"

def test_capture_sans_boucle_et_ua_invalide(monkeypatch):
    class RequeteInvalide:
        @property
        def headers(self): raise ValueError('en-tête invalide')
    assert cv.capture_client_version(RequeteInvalide(), object()) is None
    assert cv.capture_client_version(requete('secret'), type('Utilisateur', (), {'id': 'u'})()) is None
