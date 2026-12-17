"""MED-240 : l'authentification par clé rend la connexion PostgreSQL avant d'attendre Valkey.

Banc du 14/12 (PG bridé, 3 workers, rafale des clients < 2.30) : les routes authentifiées (`/api/pdl`,
`/api/ecowatt/forecast`, `/api/enedis/*`) passent 6 à 8 s dans l'application, les routes publiques 0,01 s ; le pool
(8+14, `pool_timeout` 10 s) est épuisé par ~95 connexions `idle in transaction`. Le SELECT d'authentification ouvre
la transaction de la session de la requête, puis `remember_user` et le quota attendent Valkey avec elle.

Vrai moteur (SQLite), vrai `get_current_user` ; l'observation se fait au moment de l'attente Valkey.
"""

from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.middleware import auth
from src.models import Base, User
from src.models.database import make_engine

SECRET = "s" * 64
SESSION: dict[str, AsyncSession] = {}  # session de la requête observée par le faux cache d'auth


@pytest.fixture
async def sessions(tmp_path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'med240-auth.db'}")
    try:
        async with engine.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as db:
            db.add(User(email="a@test", hashed_password="x", client_id="cid", client_secret=SECRET,
                        is_active=True, email_verified=True))
            await db.commit()
        yield maker
    finally:
        await engine.dispose()


@pytest.fixture
def vues(monkeypatch) -> list[bool]:
    """Remplace le cache d'auth (Valkey) ; note si la session est en transaction quand il est attendu."""
    observees: list[bool] = []

    async def remember_user(key, user, global_epoch):
        observees.append(SESSION["db"].in_transaction())

    async def rien(*args, **kwargs):
        return None

    async def epoch():
        return 1

    monkeypatch.setattr(auth, "get_cached_user", rien)
    monkeypatch.setattr(auth, "remember_user", remember_user)
    monkeypatch.setattr(auth, "current_global_epoch", epoch)
    monkeypatch.setattr(auth.settings, "SERVER_MODE", True)
    monkeypatch.setattr(auth.settings, "REQUIRE_EMAIL_VERIFICATION", False)
    return observees


def requete() -> SimpleNamespace:
    return SimpleNamespace(method="GET", cookies={}, state=SimpleNamespace())


async def authentifier(db: AsyncSession) -> User:
    bearer = SimpleNamespace(credentials=SECRET)
    return await auth.get_current_user(requete(), None, bearer, db)  # type: ignore[arg-type]


async def test_le_cache_d_auth_est_attendu_sans_transaction_ouverte(sessions, vues):
    async with sessions() as db:
        SESSION["db"] = db
        user = await authentifier(db)
    assert user.email == "a@test"
    assert vues == [False], "remember_user (Valkey) attendu avec la connexion PG tenue (idle in transaction)"


async def test_la_session_sort_de_l_auth_sans_transaction(sessions, vues):
    async with sessions() as db:
        SESSION["db"] = db
        user = await authentifier(db)
        assert not db.in_transaction(), "get_current_user laisse la session idle in transaction"
        # l'objet reste utilisable (expire_on_commit=False) et une requête suivante rouvre une transaction courte
        assert user.client_secret == SECRET


async def test_une_ecriture_en_attente_n_est_pas_commitee_par_l_auth(sessions, vues):
    """Garde : l'auth ne valide jamais une écriture qu'un appelant aurait laissée en attente dans la session."""
    async with sessions() as db:
        SESSION["db"] = db
        db.add(User(email="b@test", hashed_password="x", client_id="cid2", client_secret="t" * 64))
        await authentifier(db)
        await db.rollback()
    async with sessions() as db:
        emails = (await db.execute(select(User.email))).scalars().all()
    assert emails == ["a@test"]
