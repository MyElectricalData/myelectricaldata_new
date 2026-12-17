"""MED-251 (revue) : `/accounts/me` doit dire l'état RÉEL du partage admin, jamais celui du cache d'authentification.

Le client relaie cette lecture pour savoir s'il doit basculer. Un état périmé (jusqu'à
AUTH_CACHE_TTL_SECONDS) lui ferait annoncer « partage révoqué » alors qu'il est toujours actif.
"""

import secrets

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.middleware.auth import _active_user_by_client_secret
from src.models import Base, User
from src.routers import accounts
from src.services.auth_cache import auth_cache
from src.services.cache import cache_service


class FauxValkey:
    def __init__(self):
        self.valeurs = {}

    async def get(self, cle):
        valeur = self.valeurs.get(cle)
        return None if valeur is None else str(valeur).encode()

    async def incr(self, cle):
        self.valeurs[cle] = int(self.valeurs.get(cle, 0)) + 1
        return self.valeurs[cle]


@pytest.fixture
async def fabrique(monkeypatch):
    monkeypatch.setattr(cache_service, "redis_client", FauxValkey())
    auth_cache.clear()
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with moteur.begin() as connexion:
        await connexion.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(moteur, expire_on_commit=False)
    async with sessions() as session:
        session.add(User(email="med251@example.test", hashed_password="hash", client_id=secrets.token_urlsafe(24),
                         client_secret=secrets.token_urlsafe(48), is_active=True, email_verified=True))
        await session.commit()
        utilisateur = (await session.execute(User.__table__.select())).first()
    yield sessions, utilisateur.client_secret
    auth_cache.clear()
    await moteur.dispose()


async def _partage_lu_par_me(sessions, secret) -> bool:
    """Une requête GET /accounts/me : authentification (cache compris) puis le corps de la route."""
    async with sessions() as session:
        courant = await _active_user_by_client_secret(session, secret, use_cache=True)
        reponse = await accounts.get_current_user_info(courant, session)
    return reponse.data["admin_data_sharing"]


async def test_me_rend_l_etat_reel_juste_apres_une_bascule(fabrique):
    sessions, secret = fabrique
    assert await _partage_lu_par_me(sessions, secret) is False  # remplit le cache d'authentification
    async with sessions() as session:  # POST toggle-admin-sharing : écriture, relit la ligne sans cache
        courant = await _active_user_by_client_secret(session, secret, use_cache=False)
        await accounts.toggle_admin_data_sharing(courant, session)
    assert await _partage_lu_par_me(sessions, secret) is True
