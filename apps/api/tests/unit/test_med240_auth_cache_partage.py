"""MED-240 : authentification par secret client entre processus de la passerelle."""

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import InvalidToken
from fastapi import BackgroundTasks, Depends, FastAPI
from sqlalchemy import event, inspect, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from src.config import settings
from src.middleware import get_current_user
from src.middleware.auth import _active_user_by_client_secret as authentifier
from src.models import Base, EmailVerificationToken, Role, User
from src.models.database import get_db
from src.routers import accounts, admin, roles
from src.services import auth_cache as module
from src.services.cache import cache_service

HASH_SENTINELLE = "SENTINELLE-HASH-NE-PAS-FUIR"


def octets(valeur):
    return valeur if isinstance(valeur, bytes) else str(valeur).encode()


class FauxValkey:
    def __init__(self):
        self.valeurs = {}
        self.expirations = {}
        self.temps = 0
        self.panne_lecture = False
        self.panne_ecriture = False
        self.lectures = 0

    async def get(self, cle):
        self.lectures += 1
        if self.panne_lecture:
            raise ConnectionError("Lecture Valkey indisponible")
        cle = octets(cle)
        if cle in self.expirations and self.temps >= self.expirations[cle]:
            self.valeurs.pop(cle, None)
            self.expirations.pop(cle, None)
        return self.valeurs.get(cle)

    async def incr(self, cle):
        valeur = int(await self.get(cle) or 0) + 1
        await self.set(cle, valeur)
        return valeur

    async def setex(self, cle, ttl, valeur):
        return await self.set(cle, valeur, ex=ttl)

    async def set(self, cle, valeur, ex=None, nx=False):
        if self.panne_ecriture:
            raise ConnectionError("Écriture Valkey indisponible")
        if nx and await self.get(cle) is not None:
            return None
        cle = octets(cle)
        self.valeurs[cle] = octets(valeur)
        self.expirations.pop(cle, None)
        if ex is not None:
            self.expirations[cle] = self.temps + ex
        return True

    async def expire(self, cle, ttl):
        if self.panne_ecriture:
            raise ConnectionError("Écriture Valkey indisponible")
        if await self.get(cle) is None:
            return False
        self.expirations[octets(cle)] = self.temps + ttl
        return True

    def entrees_partagees(self):
        return [cle for cle in self.valeurs if cle.startswith(b"auth:user:")]


@pytest.fixture
async def contexte(monkeypatch):
    faux = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", faux)
    monkeypatch.setattr(settings, "SERVER_MODE", True)
    monkeypatch.setattr(module, "_now", lambda: faux.temps)
    module.auth_cache.clear()
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    requetes = []

    def compter(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "users" in statement.lower():
            requetes.append(statement)

    event.listen(moteur.sync_engine, "before_cursor_execute", compter)
    try:
        async with moteur.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(moteur, expire_on_commit=False)() as session:
            utilisateur = User(email="med240@example.test", hashed_password=HASH_SENTINELLE,
                               client_id="client-med240", client_secret="secret-opaque-med240",
                               email_verified=True, role=Role(name="lecteur", display_name="Lecteur"))
            session.add(utilisateur)
            await session.commit()
            yield session, utilisateur, faux, requetes
    finally:
        module.auth_cache.clear()
        event.remove(moteur.sync_engine, "before_cursor_execute", compter)
        await moteur.dispose()


def autre_session(session):
    return async_sessionmaker(session.bind, expire_on_commit=False)()


async def test_hit_partage_reconstitue_le_compte(contexte):
    """RED : un autre processus retrouve les attributs du compte sans SELECT."""
    session, user, _, requetes = contexte
    await authentifier(session, user.client_secret)
    module.auth_cache.clear()
    async with autre_session(session) as autre:
        trouve = await authentifier(autre, user.client_secret)
        for champ in ("id", "email", "client_id", "client_secret", "is_active", "email_verified", "role_id"):
            assert getattr(trouve, champ) == getattr(user, champ)
        assert len(requetes) == 1


async def test_hit_partage_rattache_sans_hash_et_charge_le_role(contexte):
    """RED : la copie rattachée omet le hash et permet le chargement explicite des droits."""
    session, user, _, requetes = contexte
    await authentifier(session, user.client_secret)
    module.auth_cache.clear()
    async with autre_session(session) as autre:
        trouve = await authentifier(autre, user.client_secret)
        assert trouve in autre
        assert "hashed_password" in inspect(trouve).unloaded
        assert len(requetes) == 1
        charge = (await autre.execute(select(User).options(selectinload(User.role)).where(User.id == trouve.id))).scalar_one()
        assert charge is trouve and charge.role.name == "lecteur"


def test_ttl_partage_par_defaut(monkeypatch):
    """RED : le TTL partagé par défaut vaut 35 minutes."""
    monkeypatch.delenv("AUTH_CACHE_SHARED_TTL_SECONDS", raising=False)
    assert type(settings)(_env_file=None).AUTH_CACHE_SHARED_TTL_SECONDS == 2100


def test_ttl_local_inchange():
    """GARDE : le cache local conserve son TTL de cinq secondes."""
    assert module.AUTH_CACHE_TTL_SECONDS == 5.0


async def test_ttl_configurable_et_expiration_dans_valkey(contexte, monkeypatch):
    """RED : Valkey reçoit le TTL configuré, chaque hit le prolonge, la copie expire sans hit pendant un TTL."""
    session, user, faux, requetes = contexte
    ttl = 137
    assert hasattr(settings, "AUTH_CACHE_SHARED_TTL_SECONDS"), "TTL partagé non configurable"
    monkeypatch.setattr(settings, "AUTH_CACHE_SHARED_TTL_SECONDS", ttl)
    await authentifier(session, user.client_secret)
    cle, = faux.entrees_partagees()
    assert faux.expirations[cle] - faux.temps == ttl
    for instant, lectures in [(ttl - 1, 1), (2 * ttl - 2, 1), (3 * ttl, 2)]:
        faux.temps = instant
        module.auth_cache.clear()
        assert (await authentifier(session, user.client_secret)).id == user.id
        assert len(requetes) == lectures
        assert faux.expirations[cle] - faux.temps == ttl


async def test_hit_partage_prolonge_la_copie_d_une_rafale_a_l_autre(contexte):
    """Revue MED-240 : une cohorte qui ne fait que des GET toutes les 30 min ne relit jamais son compte.

    Avec un TTL fixe, la copie écrite à 06:30 est lue à 07:00 sans être prolongée, expire à 07:05 et
    toute la cohorte relit PostgreSQL à 07:30 : une rafale sur deux.
    """
    session, user, faux, requetes = contexte
    await authentifier(session, user.client_secret)  # rafale de 06:30 : SELECT
    for rafale in range(1, 6):  # 07:00 ... 09:00
        faux.temps = rafale * 1800
        module.auth_cache.clear()
        assert (await authentifier(session, user.client_secret)).id == user.id
    assert len(requetes) == 1


async def test_epoque_evincee_ne_ressuscite_pas_un_secret_revoque(contexte):
    """Revue MED-240 : allkeys-lru (prod) peut évincer auth:epoch:<id> en gardant la copie de l'ancien secret.

    Une époque absente relue comme 0 rendait valide la copie publiée à l'époque 0, après la rotation.
    """
    session, user, faux, requetes = contexte
    ancien = user.client_secret
    await authentifier(session, ancien)
    assert (await accounts.regenerate_secret(BackgroundTasks(), user, session)).success
    for cle in (f"auth:epoch:{user.id}", "auth:epoch"):
        faux.valeurs.pop(octets(cle), None)  # éviction LRU des époques, la copie partagée reste
    assert faux.entrees_partagees()
    module.auth_cache.clear()
    async with autre_session(session) as autre:
        assert await authentifier(autre, ancien) is None


async def test_epoque_evincee_avant_la_mutation_revoque_quand_meme(contexte):
    """Revue MED-240 : l'incrément d'une époque évincée ne retombe pas sur une valeur déjà publiée."""
    session, user, faux, _ = contexte
    epoque = octets(f"auth:epoch:{user.id}")
    await authentifier(session, user.client_secret)
    faux.valeurs.pop(epoque)  # éviction, puis rotation : un INCR nu recrée l'époque à 1
    assert (await accounts.regenerate_secret(BackgroundTasks(), user, session)).success
    revoque = user.client_secret
    await authentifier(session, revoque)  # copie de ce secret publiée à l'époque courante
    assert (await accounts.regenerate_secret(BackgroundTasks(), user, session)).success
    faux.valeurs.pop(epoque)  # nouvelle éviction, puis une mutation : un INCR nu retombe sur 1
    assert (await accounts.toggle_admin_data_sharing(user, session)).success
    module.auth_cache.clear()
    async with autre_session(session) as autre:
        assert await authentifier(autre, revoque) is None


async def test_panne_valkey_sur_la_copie_partagee_va_droit_a_postgresql(contexte):
    """Revue MED-240 : une lecture Valkey en échec (pool saturé, 5 s) n'est pas suivie d'une deuxième attente.

    La copie partagée en échec était traitée comme absente, puis l'époque globale attendait encore Valkey
    avant le repli SQL : jusqu'à 10 s d'authentification sur un worker au cache local froid.
    """
    session, user, faux, requetes = contexte
    faux.panne_lecture = True
    faux.lectures = 0
    assert (await authentifier(session, user.client_secret)).id == user.id
    assert faux.lectures == 1
    assert len(requetes) == 1


async def test_expiration_locale_utilise_valkey(contexte):
    """RED : après cinq secondes, le deuxième niveau évite une nouvelle lecture SQL."""
    session, user, faux, requetes = contexte
    await authentifier(session, user.client_secret)
    faux.temps += module.AUTH_CACHE_TTL_SECONDS + 1
    assert (await authentifier(session, user.client_secret)).id == user.id
    assert len(requetes) == 1


async def test_contenu_partage_chiffre_et_cle_hmac(contexte):
    """RED : aucune clé ni valeur Valkey ne divulgue le secret ou le hash."""
    session, user, faux, _ = contexte
    secret = user.client_secret.encode()
    await authentifier(session, user.client_secret)
    cle = b"auth:user:" + hmac.new(settings.SECRET_KEY.encode(), secret, hashlib.sha256).hexdigest().encode()
    assert faux.entrees_partagees() == [cle]
    for donnee in (*faux.valeurs.keys(), *faux.valeurs.values()):
        for interdit in (secret, HASH_SENTINELLE.encode(), hashlib.sha256(secret).hexdigest().encode(),
                         base64.b64encode(secret), base64.urlsafe_b64encode(secret)):
            assert interdit not in octets(donnee)
    chiffre = await faux.get(cle)
    clair = cache_service._get_cipher(user.client_secret).decrypt(chiffre)
    contenu = json.dumps(json.loads(clair))
    assert json.dumps(user.email) in contenu
    for interdit in ('"client_secret"', '"hashed_password"', user.client_secret, HASH_SENTINELLE):
        assert interdit not in contenu
    with pytest.raises(InvalidToken):
        cache_service._get_cipher("autre-secret").decrypt(chiffre)


@pytest.mark.parametrize("mutation", ["regeneration", "desactivation", "suppression_compte", "suppression_admin",
                                      "role", "epoque_distante"])
async def test_revocation_depuis_un_processus_froid(contexte, mutation):
    """RED : une entrée partagée chaude est rejetée après la mutation du compte."""
    session, user, faux, requetes = contexte
    identifiant, secret = user.id, user.client_secret
    await authentifier(session, secret)
    entrees_avant = faux.entrees_partagees()
    epoque_avant = await faux.get(f"auth:epoch:{identifiant}")
    if mutation == "epoque_distante":
        user.is_active = False
        await session.commit()
        await faux.incr(f"auth:epoch:{identifiant}")
    else:
        if mutation == "regeneration":
            resultat = await accounts.regenerate_secret(BackgroundTasks(), user, session)
        elif mutation == "desactivation":
            resultat = await admin.toggle_user_status(identifiant, user, session)
        elif mutation == "suppression_compte":
            resultat = await accounts.delete_account(BackgroundTasks(), user, session)
        elif mutation == "suppression_admin":
            resultat = await admin.delete_user(identifiant, User(id="autre-admin"), session)
        else:
            role = Role(name="admin", display_name="Administrateur")
            session.add(role)
            await session.commit()
            resultat = await roles.update_user_role(identifiant, {"role_id": role.id}, user, session)
        assert resultat.success
    assert await faux.get(f"auth:epoch:{identifiant}") not in (None, epoque_avant)
    module.auth_cache.clear()
    avant = len(requetes)
    async with autre_session(session) as autre:
        trouve = await authentifier(autre, secret)
        if mutation == "role":
            assert trouve.role_id == role.id and trouve.is_admin
        else:
            assert trouve is None
        assert len(requetes) == avant + 1
    assert entrees_avant, "L'authentification initiale doit alimenter Valkey"


@pytest.mark.parametrize("champ", ["email_verified", "admin_data_sharing", "debug_mode"])
async def test_mutation_du_profil_incremente_epoque_et_actualise_la_copie(contexte, champ):
    """RED : le profil modifié en base invalide la copie partagée."""
    session, user, faux, requetes = contexte
    attendu = True
    attribut = champ
    if champ == "email_verified":
        user.email_verified = False
        session.add(EmailVerificationToken(token="verification", user_id=user.id,
                                           expires_at=datetime.now(UTC) + timedelta(days=1)))
    await session.commit()
    await authentifier(session, user.client_secret)
    entrees_avant = faux.entrees_partagees()
    epoque_avant = await faux.get(f"auth:epoch:{user.id}")
    if champ == "email_verified":
        resultat = await accounts.verify_email("verification", session)
    elif champ == "admin_data_sharing":
        resultat = await accounts.toggle_admin_data_sharing(user, session)
    else:
        resultat = await admin.toggle_user_debug_mode(user.id, user, session)
    assert resultat.success
    avant = len(requetes)
    module.auth_cache.clear()
    async with autre_session(session) as autre:
        trouve = await authentifier(autre, user.client_secret)
        assert getattr(trouve, attribut) == attendu
        assert len(requetes) == avant + 1
    assert await faux.get(f"auth:epoch:{user.id}") not in (None, epoque_avant)
    assert entrees_avant


@pytest.mark.parametrize("mutation", [False, True], ids=["stable", "mutation"])
async def test_publication_tient_compte_de_la_course_sql(contexte, mutation, monkeypatch):
    """RED : seule une lecture SQL sans mutation concurrente peut alimenter Valkey."""
    session, user, faux, requetes = contexte
    executer = session.execute

    async def executer_puis_invalider(*args, **kwargs):
        resultat = await executer(*args, **kwargs)
        await module.invalidate_user_auth(user.id)
        return resultat

    if mutation:
        monkeypatch.setattr(session, "execute", executer_puis_invalider)
    assert (await authentifier(session, user.client_secret)).id == user.id
    assert len(requetes) == 1
    assert bool(faux.entrees_partagees()) == (not mutation)


@pytest.mark.parametrize("panne", ["lecture", "ecriture", "absent"])
async def test_valkey_indisponible_authentifie_en_sql(contexte, panne, monkeypatch):
    """GARDE : un défaut de lecture ou d'écriture du cache laisse le secret valide utilisable."""
    session, user, faux, requetes = contexte
    if panne == "ecriture":
        faux.panne_ecriture = True
    else:
        await authentifier(session, user.client_secret)
        module.auth_cache.clear()
        if panne == "lecture":
            faux.panne_lecture = True
        else:
            monkeypatch.setattr(cache_service, "redis_client", None)
    avant = len(requetes)
    assert (await authentifier(session, user.client_secret)).id == user.id
    assert len(requetes) == avant + 1


async def test_ecriture_ignore_entree_partagee(contexte):
    """RED : même avec une entrée Valkey, les écritures consultent la ligne à jour."""
    session, user, faux, requetes = contexte
    await authentifier(session, user.client_secret)
    entrees_avant = faux.entrees_partagees()
    user.admin_data_sharing = True
    await session.commit()
    module.auth_cache.clear()
    async with autre_session(session) as autre:
        trouve = await authentifier(autre, user.client_secret, use_cache=False)
        assert trouve.admin_data_sharing is True
        assert len(requetes) == 2
    assert entrees_avant


@pytest.mark.parametrize("cas", ["inconnu", "inactif"])
async def test_identifiants_refuses_ne_sont_pas_partages(contexte, cas):
    """GARDE : un secret inconnu ou inactif reste refusé et absent du cache partagé."""
    session, user, faux, requetes = contexte
    secret = "inconnu"
    if cas == "inactif":
        secret = user.client_secret
        user.is_active = False
        await session.commit()
    for _ in range(2):
        module.auth_cache.clear()
        assert await authentifier(session, secret) is None
        assert not faux.entrees_partagees()
    assert len(requetes) == 2


async def test_deux_get_bearer_partagent_une_seule_lecture(contexte):
    """RED : deux GET avec un secret opaque partagent le résultat entre processus."""
    session, user, _, requetes = contexte
    app = FastAPI()

    async def session_de_requete():
        async with autre_session(session) as autre:
            yield autre

    app.dependency_overrides[get_db] = session_de_requete

    @app.get("/moi")
    async def moi(compte: User = Depends(get_current_user)):
        return {"id": compte.id}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(2):
            module.auth_cache.clear()
            reponse = await client.get("/moi", headers={"Authorization": f"Bearer {user.client_secret}"})
            assert reponse.status_code == 200 and reponse.json() == {"id": user.id}
    assert len(requetes) == 1
