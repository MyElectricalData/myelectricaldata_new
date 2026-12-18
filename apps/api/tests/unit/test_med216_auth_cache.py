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

    async def set(self, cle, valeur, ex=None, nx=False):
        if self.panne:
            raise ConnectionError("Valkey indisponible")
        if nx and cle in self.valeurs:
            return None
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
    epoque_avant = await faux.get(f"auth:epoch:{identifiant}")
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
    assert await faux.get(f"auth:epoch:{identifiant}") not in (None, epoque_avant)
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


async def test_hit_dans_une_autre_session_charge_le_role_sans_lire_users(contexte):
    """GARDE : en prod chaque requête a sa session ; le hit rattache la copie en cache sans SQL sur users,
    et le chemin des droits (selectinload du rôle, comme require_permission) reste utilisable."""
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from src.models import Role
    session, utilisateur, _, requetes = contexte
    role = Role(name="admin", display_name="Administrateur")
    session.add(role)
    await session.flush()
    utilisateur.role_id = role.id
    utilisateur.is_admin = True
    await session.commit()
    await _active_user_by_client_secret(session, utilisateur.client_secret)
    assert len(requetes) == 1

    async with async_sessionmaker(session.bind, expire_on_commit=False)() as autre:
        trouve = await _active_user_by_client_secret(autre, utilisateur.client_secret)
        assert len(requetes) == 1  # aucune lecture de users : servi par le cache
        assert trouve in autre and trouve.id == utilisateur.id and trouve.is_admin
        charge = (await autre.execute(select(User).options(selectinload(User.role)).where(User.id == trouve.id))).scalar_one()
        assert charge is trouve and charge.role.name == "admin"


async def test_mutation_pendant_la_lecture_sql_ne_met_rien_en_cache(contexte):
    """GARDE (revue de sécurité) : une ligne lue AVANT le commit d'une mutation, dont l'invalidation passe
    avant la mise en cache, n'est jamais mise en cache sous la nouvelle époque."""
    from src.services.auth_cache import auth_cache, auth_cache_key, current_global_epoch, invalidate_user_auth, remember_user
    _, utilisateur, _, _ = contexte
    cle = auth_cache_key(utilisateur.client_secret)
    avant = await current_global_epoch()          # lu avant le SELECT
    await invalidate_user_auth(utilisateur.id)    # mutation commitée pendant le SELECT
    await remember_user(cle, utilisateur, avant)  # la ligne lue est celle d'avant la mutation
    assert cle not in auth_cache
    await remember_user(cle, utilisateur, await current_global_epoch())  # sans mutation concurrente : en cache
    assert cle in auth_cache


@pytest.mark.parametrize("methode,attendu", [("GET", True), ("HEAD", True), ("POST", False), ("PUT", False), ("PATCH", False), ("DELETE", False)])
def test_cache_reserve_aux_lectures(methode, attendu):
    """GARDE (revue croisée) : une écriture ne s'authentifie jamais sur une copie en cache."""
    from types import SimpleNamespace

    from src.middleware.auth import _cacheable
    assert _cacheable(SimpleNamespace(method=methode)) is attendu


async def test_ecriture_relit_la_ligne_et_ne_voit_pas_la_copie_perimee(contexte):
    """GARDE (revue croisée) : sans cache, la ligne à jour est lue (partage admin révoqué, mot de passe changé)."""
    session, utilisateur, _, requetes = contexte
    await _active_user_by_client_secret(session, utilisateur.client_secret)  # copie mise en cache
    utilisateur.admin_data_sharing = True
    await session.commit()                                                    # mutation sans invalidation
    trouve = await _active_user_by_client_secret(session, utilisateur.client_secret, use_cache=False)
    assert len(requetes) == 2 and trouve.admin_data_sharing is True
