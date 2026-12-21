"""MED-267 : bornes de dates des jours Tempo, sur le jour civil (id YYYY-MM-DD) et non sur l'instant.

Le portail stocke ``TempoDay.date`` à minuit HEURE DE PARIS (``start_date`` de RTE, ``+01:00`` ou
``+02:00``), soit la veille en UTC ; le mode client le stocke à minuit UTC (id relu de la passerelle).
Les routes passent des bornes « YYYY-MM-DD » lues à minuit UTC : filtrer sur l'instant excluait donc
le premier jour demandé côté portail (``/tempo/days?start_date=2025-01-15`` ne rendait pas le 15), et
le simulateur classait toute offre Tempo « non chiffrable » faute de couleur pour le premier jour.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import TempoColor, TempoDay
from src.models.base import Base
from src.services.rte import rte_service

PARIS = ZoneInfo("Europe/Paris")
JOURS = ["2025-01-14", "2025-01-15", "2025-01-16", "2025-01-17", "2025-01-18", "2025-07-14", "2025-07-15", "2025-07-16"]


@pytest.fixture
async def sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def peupler(sessions, fuseau) -> None:
    """Jours à minuit dans ``fuseau`` : Paris = portail (RTE), UTC = mode client."""
    async with sessions() as db:
        for jour in JOURS:
            annee, mois, quantieme = (int(x) for x in jour.split("-"))
            db.add(TempoDay(id=jour, date=datetime(annee, mois, quantieme, tzinfo=fuseau), color=TempoColor.BLUE))
        await db.commit()


def borne(jour: str) -> datetime:
    """Borne telle que la lisent les routes /tempo et /tempo/days."""
    return datetime.fromisoformat(jour).replace(tzinfo=UTC)


async def ids(sessions, debut, fin) -> list[str]:
    async with sessions() as db:
        return [str(day.id) for day in await rte_service.get_tempo_days(db, debut, fin)]


@pytest.mark.parametrize("fuseau", [PARIS, UTC], ids=["portail-minuit-paris", "client-minuit-utc"])
@pytest.mark.parametrize(
    ("debut", "fin", "attendu"),
    [
        ("2025-01-15", "2025-01-17", ["2025-01-15", "2025-01-16", "2025-01-17"]),  # hiver, +01:00
        ("2025-07-15", "2025-07-16", ["2025-07-15", "2025-07-16"]),  # été, +02:00
        ("2025-01-18", "2025-01-18", ["2025-01-18"]),  # un seul jour
    ],
)
async def test_bornes_inclusives_sur_le_jour_civil(sessions, fuseau, debut, fin, attendu) -> None:
    await peupler(sessions, fuseau)
    assert await ids(sessions, borne(debut), borne(fin)) == attendu


@pytest.mark.parametrize("fuseau", [PARIS, UTC], ids=["portail-minuit-paris", "client-minuit-utc"])
async def test_bornes_absentes_et_demi_ouvertes(sessions, fuseau) -> None:
    await peupler(sessions, fuseau)
    assert await ids(sessions, None, None) == JOURS
    assert await ids(sessions, borne("2025-07-15"), None) == ["2025-07-15", "2025-07-16"]
    assert await ids(sessions, None, borne("2025-01-15")) == ["2025-01-14", "2025-01-15"]


async def test_bornes_a_minuit_paris_de_la_prevision(sessions) -> None:
    """``load_season_days`` passe des bornes à minuit heure de Paris : même jour civil, inchangé."""
    await peupler(sessions, PARIS)
    debut = datetime(2025, 1, 15, tzinfo=PARIS)
    fin = datetime(2025, 1, 17, tzinfo=PARIS)
    assert await ids(sessions, debut, fin) == ["2025-01-15", "2025-01-16", "2025-01-17"]
