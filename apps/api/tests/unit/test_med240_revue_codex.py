"""MED-240, revue Codex (rv-wnnzq8v3) : deux défauts du correctif, figés avant correction.

1. Le jeton global renouvelé doit être écrit en base même si la requête qui a lancé le renouvellement est
   annulée pendant l'attente Enedis (client parti pendant la file 5/s, fréquent en rafale). Sinon la base garde
   le jeton expiré et les autres process renouvellent à leur tour.
2. En mode client, une synchronisation EcoWatt qui change des signaux invalide le cache partagé de
   /api/ecowatt/forecast (sinon la prévision reste périmée jusqu'au TTL de 300 s quand Valkey est là).

Observation au point de consommation : la ligne du jeton relue en base, l'époque du cache de la prévision.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.models import Base, Token
from src.models.database import make_engine
from src.models.ecowatt import EcoWatt
from src.models.refresh_tracker import RefreshTracker
from src.routers import enedis as router
from src.services import ecowatt_forecast_cache
from src.services.sync import SyncService
from tests.unit.test_enedis_fin_exclue import PRM, USER


@pytest.fixture
async def sessions(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'med240-revue.db'}")
    try:
        async with engine.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
def sans_service_externe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(router.demo_adapter, "is_demo_user", AsyncMock(return_value=False))
    monkeypatch.setattr(router, "verify_pdl_ownership", AsyncMock(return_value=True))


async def poser_jeton_expire(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as db:
        db.add(
            Token(
                user_id=None,
                usage_point_id="__global__",
                access_token="ancien_jeton",
                token_type="Bearer",
                expires_at=datetime.now(UTC) - timedelta(hours=1),
            )
        )
        await db.commit()


async def jeton_en_base(sessions: async_sessionmaker[AsyncSession]) -> list[str]:
    async with sessions() as db:
        rows = await db.execute(select(Token.access_token).where(Token.usage_point_id == "__global__"))
        return list(rows.scalars().all())


async def fin_du_renouvellement() -> None:
    """Laisse finir la tâche partagée (shield) une fois les requêtes parties."""
    tache = router._global_token_renewal
    assert tache is not None, "aucun renouvellement lancé"
    await asyncio.wait({tache}, timeout=2)
    for _ in range(20):  # l'écriture suit l'appel Enedis
        await asyncio.sleep(0.01)


# --- 1. jeton global écrit malgré l'annulation du meneur -------------------------------------------


async def test_jeton_ecrit_quand_le_meneur_est_annule(sessions, monkeypatch):
    """Le meneur part pendant l'attente Enedis ; une autre requête attend le même renouvellement."""
    await poser_jeton_expire(sessions)
    debut = asyncio.Event()

    async def attente_enedis() -> dict[str, Any]:
        debut.set()
        await asyncio.sleep(0.05)
        return {"access_token": "nouveau_jeton", "expires_in": 3600}

    monkeypatch.setattr(router.enedis_adapter, "get_client_credentials_token", attente_enedis)

    async def une_requete() -> Any:
        async with sessions() as db:
            return await router.get_valid_token(PRM, USER, db)

    meneur = asyncio.create_task(une_requete())
    await debut.wait()
    suiveur = asyncio.create_task(une_requete())
    await asyncio.sleep(0)
    meneur.cancel()

    assert await suiveur == "nouveau_jeton"
    with pytest.raises(asyncio.CancelledError):
        await meneur
    await fin_du_renouvellement()

    assert await jeton_en_base(sessions) == ["nouveau_jeton"], "le jeton renouvelé n'a pas été écrit en base"


async def test_jeton_ecrit_quand_la_seule_requete_est_annulee(sessions, monkeypatch):
    """Client unique parti pendant la file 5/s : le renouvellement abouti est quand même gardé en base."""
    await poser_jeton_expire(sessions)
    debut = asyncio.Event()

    async def attente_enedis() -> dict[str, Any]:
        debut.set()
        await asyncio.sleep(0.05)
        return {"access_token": "nouveau_jeton", "expires_in": 3600}

    monkeypatch.setattr(router.enedis_adapter, "get_client_credentials_token", attente_enedis)

    async def une_requete() -> Any:
        async with sessions() as db:
            return await router.get_valid_token(PRM, USER, db)

    seule = asyncio.create_task(une_requete())
    await debut.wait()
    seule.cancel()
    with pytest.raises(asyncio.CancelledError):
        await seule
    await fin_du_renouvellement()

    assert await jeton_en_base(sessions) == ["nouveau_jeton"], "le jeton renouvelé n'a pas été écrit en base"


async def test_jeton_ecrit_sans_ligne_prealable(sessions, monkeypatch):
    """Première mise en service (aucune ligne) : 20 requêtes, une seule ligne créée, aucun doublon."""

    async def attente_enedis() -> dict[str, Any]:
        await asyncio.sleep(0.02)
        return {"access_token": "nouveau_jeton", "expires_in": 3600}

    monkeypatch.setattr(router.enedis_adapter, "get_client_credentials_token", attente_enedis)

    async def une_requete() -> Any:
        async with sessions() as db:
            return await router.get_valid_token(PRM, USER, db)

    jetons = await asyncio.gather(*(une_requete() for _ in range(20)))

    assert set(jetons) == {"nouveau_jeton"}
    assert await jeton_en_base(sessions) == ["nouveau_jeton"]


# --- 2. mode client : la synchronisation EcoWatt invalide la prévision en cache --------------------


@pytest.fixture
async def base_ecowatt(tmp_path: Path) -> AsyncIterator[AsyncSession]:
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'ecowatt.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sync_conn: Base.metadata.create_all(sync_conn, tables=[EcoWatt.__table__, RefreshTracker.__table__])
        )
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def signaux(niveau: int) -> list[dict[str, Any]]:
    start = datetime(2026, 12, 14, tzinfo=UTC)
    return [
        {
            "periode": (start + timedelta(days=index)).isoformat(),
            "generation_datetime": start.isoformat(),
            "dvalue": niveau,
            "message": f"Signal {index}",
            "values": [niveau] * 24,
            "hdebut": 0,
            "hfin": 23,
            "pas": 60,
        }
        for index in range(4)
    ]


def service(session: AsyncSession, reponse: Any) -> SyncService:
    svc = SyncService.__new__(SyncService)
    svc.db = session
    svc.adapter = MagicMock()
    if isinstance(reponse, Exception):
        svc.adapter.get_ecowatt_forecast = AsyncMock(side_effect=reponse)
    else:
        svc.adapter.get_ecowatt_forecast = AsyncMock(return_value=reponse)
    return svc


def epoque() -> int:
    return ecowatt_forecast_cache.forecast_cache._epoch


async def test_synchro_client_qui_cree_des_signaux_invalide_la_prevision(base_ecowatt):
    avant = epoque()
    resultat = await service(base_ecowatt, {"success": True, "data": signaux(1)}).sync_ecowatt()
    assert resultat["created"] == 4
    assert epoque() > avant, "la prévision en cache reste celle d'avant la synchronisation"


async def test_synchro_client_qui_modifie_des_signaux_invalide_la_prevision(base_ecowatt):
    await service(base_ecowatt, {"success": True, "data": signaux(1)}).sync_ecowatt()
    avant = epoque()
    resultat = await service(base_ecowatt, {"success": True, "data": signaux(3)}).sync_ecowatt()
    assert resultat["updated"] == 4
    assert epoque() > avant, "la prévision en cache reste celle d'avant la synchronisation"


async def test_synchro_client_sans_changement_garde_la_prevision(base_ecowatt):
    await service(base_ecowatt, {"success": True, "data": signaux(1)}).sync_ecowatt()
    avant = epoque()
    resultat = await service(base_ecowatt, {"success": True, "data": signaux(1)}).sync_ecowatt()
    assert resultat["unchanged"] == 4
    assert epoque() == avant, "rien n'a changé : le cache n'a pas à être vidé"


async def test_synchro_client_en_echec_garde_la_prevision(base_ecowatt):
    avant = epoque()
    resultat = await service(base_ecowatt, RuntimeError("passerelle injoignable")).sync_ecowatt()
    assert resultat["errors"]
    assert epoque() == avant
