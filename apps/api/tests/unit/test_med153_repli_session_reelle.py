"""Repli sur les PDL locaux de sync_all, sur une vraie session SQLAlchemy (MED-153, #235).

Relevé du 10/12/2026 sur le client maison : liste des PDL en 401, repli sur deux PDL locaux, et la
synchro avortait en MissingGreenlet. Le rollback fait pendant la synchro du premier PDL expire toutes
les instances de la session ; relire `pdl.usage_point_id` du second déclenchait alors un chargement
paresseux hors greenlet. Un test sur MagicMock ne peut pas le voir : il faut une vraie AsyncSession.
"""

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import src.models  # noqa: F401  (enregistre tous les modèles)
from src.models.base import Base
from src.models.pdl import PDL
from src.models.user import User
from src.services.sync import SyncService

PRM_A = "12345678901234"
PRM_B = "12345678901235"


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(User(id="local-user", email="client@example.org", hashed_password="x", client_id="cid", client_secret="x"))
        session.add(PDL(id="p-a", usage_point_id=PRM_A, user_id="local-user", is_active=True))
        session.add(PDL(id="p-b", usage_point_id=PRM_B, user_id="local-user", is_active=True))
        session.add(PDL(id="p-off", usage_point_id="12345678901236", user_id="local-user", is_active=False))
        await session.commit()
        yield session
    await engine.dispose()


def erreur_502() -> httpx.HTTPStatusError:
    # Le relevé était un 401 ; depuis MED-200 un 401 arrête la synchro sans repli. Le repli reste
    # celui d'une passerelle indisponible (5xx, timeout), le même chemin de rollback
    requete = httpx.Request("GET", "https://gw.test/api/pdl")
    reponse = httpx.Response(502, request=requete, text="Bad Gateway")
    return httpx.HTTPStatusError("HTTP 502", request=requete, response=reponse)


async def test_repli_survit_au_rollback_d_un_pdl(db: AsyncSession) -> None:
    service = SyncService.__new__(SyncService)
    service.db = db
    service.adapter = MagicMock()
    service.adapter.get_usage_points = AsyncMock(side_effect=erreur_502())
    service.adapter.get_shared_pdls = AsyncMock(return_value=[])
    vus: list[str] = []

    async def sync_pdl_en_echec(usage_point_id: str) -> dict[str, str]:
        # Comme un type de données en erreur : la synchro du PDL annule sa transaction
        vus.append(usage_point_id)
        await db.rollback()
        return {"usage_point_id": usage_point_id, "consumption_daily": "error: HTTP 502"}

    service.sync_pdl = sync_pdl_en_echec  # type: ignore[method-assign]

    resultat = await service.sync_all()

    assert sorted(vus) == [PRM_A, PRM_B]
    assert resultat["success"] is False
    erreur_liste = next(e["error"] for e in resultat["errors"] if e["pdl"] is None)
    assert "repli sur 2 PDL locaux actifs" in erreur_liste
    assert {e["pdl"] for e in resultat["errors"] if e["pdl"]} == {PRM_A, PRM_B}
