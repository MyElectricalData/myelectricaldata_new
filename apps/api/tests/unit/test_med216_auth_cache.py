"""MED-216 : cache local d'authentification et invalidation interprocessus."""

import hashlib
import importlib.util
import secrets

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.middleware.auth import _active_user_by_client_secret
from src.models import Base, User
from src.routers import accounts, admin
from src.services.cache import cache_service


class FauxValkey:
    def __init__(self):
        self.valeurs = {}
        self.panne = False

    async def get(self, cle):
        if self.panne:
            raise ConnectionError("Valkey indisponible")
        valeur = self.valeurs.get(cle)
        return None if valeur is None else str(valeur).encode()

    async def incr(self, cle):
        if self.panne:
            raise ConnectionError("Valkey indisponible")
        self.valeurs[cle] = int(self.valeurs.get(cle, 0)) + 1
        return self.valeurs[cle]

    async def setex(self, cle, ttl, valeur):
        self.valeurs[cle] = valeur
        return True


@pytest.fixture
async def contexte(monkeypatch):
    faux = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", faux)
    if importlib.util.find_spec("src.services.auth_cache"):
        from src.services.auth_cache import auth_cache
        auth_cache.clear()
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with moteur.begin() as connexion:
        await connexion.run_sync(Base.metadata.create_all)
    compteur = []

    def compter(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "users" in statement.lower():
            compteur.append(statement)

    event.listen(moteur.sync_engine, "before_cursor_execute", compter)
    async with async_sessionmaker(moteur, expire_on_commit=False)() as session:
        utilisateur = User(email="med216@example.test", hashed_password="hash", client_id=secrets.token_urlsafe(24),
                           client_secret=secrets.token_urlsafe(48), is_active=True, email_verified=True)
        session.add(utilisateur)
        await session.commit()
        yield session, utilisateur, faux, compteur
    event.remove(moteur.sync_engine, "before_cursor_execute", compter)
    await moteur.dispose()


async def test_deux_authentifications_ne_lisent_qu_une_fois_la_base(contexte):
    """RED : deux appels dans le TTL partagent une seule lecture SQL."""
    session, utilisateur, _, requetes = contexte
    for _ in range(2):
        assert (await _active_user_by_client_secret(session, utilisateur.client_secret)).id == utilisateur.id
    assert len(requetes) == 1


async def test_cle_du_cache_est_le_sha256_sans_secret_en_clair(contexte):
    """RED : le cache utilise le SHA-256 du secret comme clé, sans secret en clair."""
    from src.services.auth_cache import auth_cache
    session, utilisateur, _, _ = contexte
    secret = utilisateur.client_secret
    await _active_user_by_client_secret(session, secret)
    assert hashlib.sha256(secret.encode()).hexdigest() in auth_cache
    assert secret not in auth_cache


async def test_expiration_du_ttl_relit_la_base(contexte, monkeypatch):
    """RED : après le TTL une entrée chaude est remplacée par une lecture SQL."""
    from src.services import auth_cache as module
    session, utilisateur, _, requetes = contexte
    temps = [100.0]
    monkeypatch.setattr(module, "_now", lambda: temps[0])
    await _active_user_by_client_secret(session, utilisateur.client_secret)
    await _active_user_by_client_secret(session, utilisateur.client_secret)
    assert len(requetes) == 1
    temps[0] += module.AUTH_CACHE_TTL_SECONDS + 1
    await _active_user_by_client_secret(session, utilisateur.client_secret)
    assert len(requetes) == 2


@pytest.mark.parametrize("mutation", ["secret", "inactif"])
async def test_epoque_partagee_invalide_un_autre_processus(contexte, mutation):
    """RED : une époque modifiée par un autre processus invalide une entrée chaude.

    L'autre processus (ou pod) n'a aucun accès à la mémoire de celui-ci : il incrémente seulement l'époque
    partagée dans Valkey. Une invalidation purement locale ne suffit donc pas à passer ce test.
    """
    session, utilisateur, faux, requetes = contexte
    secret = utilisateur.client_secret
    await _active_user_by_client_secret(session, secret)
    await _active_user_by_client_secret(session, secret)
    assert len(requetes) == 1
    if mutation == "secret":
        utilisateur.client_secret = "nouveau-secret"
    else:
        utilisateur.is_active = False
    await session.commit()
    await faux.incr(f"auth:epoch:{utilisateur.id}")  # ce que fait invalidate_user_auth dans l'AUTRE processus
    assert await _active_user_by_client_secret(session, secret) is None
    assert len(requetes) == 2


@pytest.mark.parametrize("mutation", ["regeneration", "desactivation", "suppression_compte", "suppression_admin"])
async def test_mutation_invalide_immediatement_le_secret(contexte, mutation):
    """RED : chaque mutation invalide l'époque après commit et révoque le secret chaud."""
    session, utilisateur, faux, _ = contexte
    identifiant, secret = utilisateur.id, utilisateur.client_secret
    assert await _active_user_by_client_secret(session, secret) is not None
    if mutation == "regeneration":
        resultat = await accounts.regenerate_secret(BackgroundTasks(), utilisateur, session)
    elif mutation == "desactivation":
        resultat = await admin.toggle_user_status(identifiant, utilisateur, session)
    elif mutation == "suppression_compte":
        resultat = await accounts.delete_account(BackgroundTasks(), utilisateur, session)
    else:
        autre = User(id="admin-autre", email="admin@example.test", hashed_password="hash", client_id="admin-id", client_secret="admin-secret", is_active=True)
        resultat = await admin.delete_user(identifiant, autre, session)
    assert resultat.success
    assert await faux.get(f"auth:epoch:{identifiant}") == b"1"
    assert await _active_user_by_client_secret(session, secret) is None


@pytest.mark.parametrize("panne", ["exception", "absent"])
async def test_panne_valkey_relit_la_base_sans_refuser_un_secret_valide(contexte, monkeypatch, panne):
    """RED : sans vérification de l'époque, le cache chaud cède la place à SQL."""
    from src.services.auth_cache import invalidate_user_auth
    session, utilisateur, faux, requetes = contexte
    secret = utilisateur.client_secret
    await _active_user_by_client_secret(session, secret)
    await _active_user_by_client_secret(session, secret)
    assert len(requetes) == 1
    if panne == "exception":
        faux.panne = True
    else:
        monkeypatch.setattr(cache_service, "redis_client", None)
    await invalidate_user_auth(utilisateur.id)
    assert (await _active_user_by_client_secret(session, secret)).id == utilisateur.id
    assert len(requetes) == 2


@pytest.mark.parametrize("cas", ["inconnu", "inactif"])
async def test_secret_inconnu_ou_compte_inactif_refuse(contexte, cas):
    """GARDE : un secret inconnu ou un compte inactif ne s'authentifie pas."""
    session, utilisateur, _, _ = contexte
    if cas == "inactif":
        utilisateur.is_active = False
        await session.commit()
    secret = utilisateur.client_secret if cas == "inactif" else "secret-inconnu"
    assert await _active_user_by_client_secret(session, secret) is None
