"""MED-240 : la connexion PostgreSQL ne doit jamais rester tenue pendant une attente Enedis.

Pendant la rafale de :00/:30, 40 à 67 connexions sont `idle in transaction` (mesure VictoriaMetrics) : chaque
route `/api/enedis/*` ouvre une transaction au SELECT d'authentification et la tient jusqu'à la fin de
`get_valid_token`. MED-115 y fait déjà un commit avant les appels Enedis des routes ; ces tests figent ce qui doit
rester vrai (garde par route) et ce qui ne l'est pas encore : le RENOUVELLEMENT du jeton global attend la file
Enedis (5/s) transaction ouverte, et N requêtes concurrentes lancent N renouvellements.

Vrai moteur de base (SQLite), vrais `get_valid_token` et vraies routes ; seuls Enedis, le cache et le quota
sont remplacés. L'observation se fait au point de CONSOMMATION : `db.in_transaction()` lu au moment où
l'appel Enedis démarre, jamais déduit du code.
"""

import asyncio
import inspect
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.models import Base, Token
from src.models.database import make_engine
from src.routers import enedis as router
from tests.unit.test_enedis_fin_exclue import PRM, REQUEST, USER, FakeCache, FakeEnedis, j


@pytest.fixture
async def sessions(tmp_path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Base SQLite sur fichier : plusieurs sessions concurrentes voient les mêmes lignes."""
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'med240.db'}")
    try:
        async with engine.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def poser_jeton(sessions: async_sessionmaker[AsyncSession], *, expire: bool) -> None:
    async with sessions() as db:
        db.add(
            Token(
                user_id=None,
                usage_point_id="__global__",
                access_token="ancien_jeton",
                token_type="Bearer",
                expires_at=datetime.now(UTC) + timedelta(hours=-1 if expire else 1),
            )
        )
        await db.commit()


@pytest.fixture(autouse=True)
def sans_service_externe(monkeypatch):
    monkeypatch.setattr(router.demo_adapter, "is_demo_user", AsyncMock(return_value=False))
    monkeypatch.setattr(router, "verify_pdl_ownership", AsyncMock(return_value=True))

    async def quota(*args, **kwargs):
        return True, None

    monkeypatch.setattr(router, "check_rate_limit", quota)
    monkeypatch.setattr(router, "get_encryption_key", lambda *args: "key")
    monkeypatch.setattr(router, "cache_service", FakeCache())


# --- renouvellement du jeton global -----------------------------------------------------------


async def test_renouvellement_du_jeton_attend_enedis_sans_transaction_ouverte(sessions, monkeypatch):
    """Le SELECT du jeton ouvre la transaction ; l'attente de la file Enedis ne doit pas la tenir."""
    await poser_jeton(sessions, expire=True)
    vues: list[bool] = []

    async def attente_enedis() -> dict[str, Any]:
        vues.append(db.in_transaction())
        await asyncio.sleep(0.01)
        return {"access_token": "nouveau_jeton", "expires_in": 3600}

    monkeypatch.setattr(router.enedis_adapter, "get_client_credentials_token", attente_enedis)

    async with sessions() as db:
        await db.execute(select(1))  # la transaction d'authentification, déjà ouverte à l'entrée de la route
        jeton = await router.get_valid_token(PRM, USER, db)
        assert not db.in_transaction(), "get_valid_token laisse la session idle in transaction"

    assert jeton == "nouveau_jeton"
    assert vues == [False], "la session est en transaction pendant l'attente Enedis du renouvellement"


async def test_renouvellements_concurrents_ne_font_qu_un_appel_enedis(sessions, monkeypatch):
    """Au :00, tous les clients voient le jeton expiré en même temps : un seul renouvellement par process."""
    await poser_jeton(sessions, expire=True)
    appels = 0

    async def attente_enedis() -> dict[str, Any]:
        nonlocal appels
        appels += 1
        await asyncio.sleep(0.05)  # la file 5/s de l'adaptateur
        return {"access_token": "nouveau_jeton", "expires_in": 3600}

    monkeypatch.setattr(router.enedis_adapter, "get_client_credentials_token", attente_enedis)

    async def une_requete() -> str:
        async with sessions() as db:
            await db.execute(select(1))
            jeton = await router.get_valid_token(PRM, USER, db)
            assert isinstance(jeton, str)
            return jeton

    jetons = await asyncio.gather(*(une_requete() for _ in range(20)))

    assert set(jetons) == {"nouveau_jeton"}
    assert appels == 1, f"{appels} renouvellements Enedis pour 20 requêtes simultanées (une seule suffit)"
    async with sessions() as db:
        stocke = (await db.execute(select(Token.access_token).where(Token.usage_point_id == "__global__"))).scalars().all()
    assert stocke == ["nouveau_jeton"], "le jeton renouvelé doit être écrit une seule fois, sans doublon"


async def test_renouvellement_en_echec_ne_bloque_pas_les_suivants(sessions, monkeypatch):
    """Le premier renouvellement refusé n'empoisonne pas le suivant : l'erreur n'est pas mémorisée."""
    await poser_jeton(sessions, expire=True)
    reponses: list[Any] = [RuntimeError("503 Service Unavailable"), {"access_token": "nouveau_jeton", "expires_in": 3600}]

    async def attente_enedis() -> dict[str, Any]:
        reponse = reponses.pop(0)
        if isinstance(reponse, Exception):
            raise reponse
        return reponse

    monkeypatch.setattr(router.enedis_adapter, "get_client_credentials_token", attente_enedis)

    async with sessions() as db:
        premier = await router.get_valid_token(PRM, USER, db)
        assert isinstance(premier, router.TokenError)
        assert premier == router.TokenError.ENEDIS_UNAVAILABLE
        assert not db.in_transaction()
        second = await router.get_valid_token(PRM, USER, db)

    assert second == "nouveau_jeton"


# --- garde par route : jamais de transaction pendant un appel Enedis -----------------------------


class EnedisEnregistre(FakeEnedis):
    """Faux Enedis qui note, à chaque appel, si la session de la requête est encore en transaction."""

    def __init__(self) -> None:
        super().__init__()
        self.db: AsyncSession | None = None
        self.en_transaction: list[tuple[str, bool]] = []

    def __getattribute__(self, nom: str) -> Any:
        valeur = super().__getattribute__(nom)
        if not nom.startswith("get_") or not inspect.iscoroutinefunction(valeur):
            return valeur

        async def enregistre(*args: Any, **kwargs: Any) -> Any:
            assert self.db is not None
            self.en_transaction.append((nom, self.db.in_transaction()))
            return await valeur(*args, **kwargs)

        return enregistre

    async def get_contract(self, pdl: str, token: str) -> dict[str, Any]:
        return {"usage_point_id": pdl, "contract": "ok"}

    async def get_address(self, pdl: str, token: str) -> dict[str, Any]:
        return {"usage_point_id": pdl, "address": "ok"}

    async def get_customer(self, pdl: str, token: str) -> dict[str, Any]:
        return {"usage_point_id": pdl, "customer": "ok"}

    async def get_contact(self, pdl: str, token: str) -> dict[str, Any]:
        return {"usage_point_id": pdl, "contact": "ok"}


ROUTES_PERIODE = [
    "get_consumption_daily",
    "get_consumption_detail",
    "get_max_power",
    "get_production_daily",
    "get_production_detail",
]
ROUTES_PDL = ["get_contract", "get_address", "get_customer", "get_contact"]


async def appeler(handler: Callable[..., Any], db: AsyncSession, use_cache: bool) -> Any:
    valeurs = {
        "request": REQUEST,
        "usage_point_id": PRM,
        "start": j(3),
        "end": j(0),
        "use_cache": use_cache,
        "current_user": USER,
        "impersonated_user": None,
        "db": db,
    }
    parametres = inspect.signature(handler).parameters
    return await handler(**{nom: valeur for nom, valeur in valeurs.items() if nom in parametres})


@pytest.mark.parametrize("use_cache", [False, True], ids=["sans_cache", "avec_cache"])
@pytest.mark.parametrize("nom_route", ROUTES_PERIODE + ROUTES_PDL)
async def test_aucune_transaction_pendant_les_appels_enedis_de_la_route(sessions, monkeypatch, nom_route, use_cache):
    """Chaque appel Enedis de chaque route part sans transaction ouverte, jeton valide ou expiré."""
    await poser_jeton(sessions, expire=False)
    enedis = EnedisEnregistre()

    async def adaptateur(_user):
        return enedis, False

    monkeypatch.setattr(router, "get_adapter_for_user", adaptateur)

    async with sessions() as db:
        enedis.db = db
        await db.execute(select(1))  # transaction d'authentification
        reponse = await appeler(getattr(router, nom_route), db, use_cache)

    assert reponse.success, reponse.error
    assert enedis.en_transaction, f"{nom_route} n'a fait aucun appel Enedis : le test ne prouve rien"
    assert all(not en_transaction for _, en_transaction in enedis.en_transaction), enedis.en_transaction


@pytest.mark.parametrize("nom_route", ROUTES_PERIODE + ROUTES_PDL)
async def test_aucune_transaction_quand_la_route_renouvelle_le_jeton(sessions, monkeypatch, nom_route):
    """Jeton expiré : le renouvellement (premier appel Enedis de la requête) part lui aussi sans transaction."""
    await poser_jeton(sessions, expire=True)
    enedis = EnedisEnregistre()
    vues: list[bool] = []

    async def adaptateur(_user):
        return enedis, False

    async def renouvellement() -> dict[str, Any]:
        vues.append(enedis.db.in_transaction())  # type: ignore[union-attr]
        return {"access_token": "nouveau_jeton", "expires_in": 3600}

    monkeypatch.setattr(router, "get_adapter_for_user", adaptateur)
    monkeypatch.setattr(router.enedis_adapter, "get_client_credentials_token", renouvellement)

    async with sessions() as db:
        enedis.db = db
        await db.execute(select(1))
        reponse = await appeler(getattr(router, nom_route), db, use_cache=False)

    assert reponse.success, reponse.error
    assert vues == [False], f"{nom_route} : renouvellement du jeton avec la session en transaction"
    assert all(not en_transaction for _, en_transaction in enedis.en_transaction), enedis.en_transaction
