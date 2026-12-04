"""Export Home Assistant : évolutions de la carte Linky comparées sur une période équivalente (#244, MED-140)

`current_month` va du 1er du mois à hier, mais `current_month_last_year` additionnait le mois de l'an dernier
ENTIER : le 02/12, 30,73 kWh contre 976,60 kWh et une évolution de -96,9 % au lieu de -0,9 %. Même défaut pour
`current_week_evolution` (semaine en cours contre semaine précédente entière).

Deux niveaux de preuve :
- les plages de dates (helpers purs), y compris le 1er du mois, le 1er janvier, les données Enedis en retard
  et le 29 février ;
- l'export complet sur une vraie base SQLite lue par le vrai `StatisticsService`, avec des valeurs explicites :
  un faux qui rend 0 partout laisserait passer un test sans rien comparer.

`yesterday` n'est pas `today - 1` : c'est le dernier jour qui a des données. Le miroir de la période
courante garde la parité quand elles arrivent en retard.
"""

from collections.abc import AsyncIterator, Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models.client_mode import ConsumptionData, DataGranularity, MaxPowerData
from src.services.exporters import home_assistant
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile
from src.services.statistics import StatisticsService

PDL = "12345678901234"


# ---------------------------------------------------------------------------
# Plages de dates (helpers purs)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("today", "yesterday", "expected"),
    [
        # Cas de l'issue #244 : le 02/12, un seul jour de décembre est connu
        (date(2026, 12, 2), date(2026, 12, 1), (date(2025, 12, 1), date(2025, 12, 1))),
        (date(2026, 12, 15), date(2026, 12, 14), (date(2025, 12, 1), date(2025, 12, 14))),
        # Fin de mois : le même nombre de jours que le mois courant, pas le 28 ni le mois entier
        (date(2026, 10, 31), date(2026, 10, 30), (date(2025, 10, 1), date(2025, 10, 30))),
        # Données Enedis en retard de quelques jours : le miroir suit `yesterday`, pas `today - 1`
        (date(2026, 12, 10), date(2026, 12, 5), (date(2025, 12, 1), date(2025, 12, 5))),
        # Le 1er du mois, ou données en retard d'un mois : plage courante inversée, N-1 inversée aussi
        (date(2026, 12, 1), date(2026, 11, 30), (date(2025, 12, 1), date(2025, 11, 30))),
        (date(2026, 12, 3), date(2026, 11, 28), (date(2025, 12, 1), date(2025, 11, 28))),
        # Le 1er janvier : hier est le 31 décembre de l'an dernier
        (date(2027, 1, 1), date(2026, 12, 31), (date(2026, 1, 1), date(2025, 12, 31))),
        # Février : année courante bissextile, puis année précédente bissextile
        (date(2028, 2, 29), date(2028, 2, 28), (date(2027, 2, 1), date(2027, 2, 28))),
        (date(2029, 2, 28), date(2029, 2, 27), (date(2028, 2, 1), date(2028, 2, 27))),
        # Hier = 29 février (courant bissextile) : mois courant mars, plage inversée des deux côtés
        (date(2028, 3, 1), date(2028, 2, 29), (date(2027, 3, 1), date(2027, 2, 28))),
    ],
)
def test_current_month_last_year_range_miroir_de_la_periode_courante(
    today: date, yesterday: date, expected: tuple[date, date]
) -> None:
    assert HomeAssistantExporter._current_month_last_year_range(today, yesterday) == expected


@pytest.mark.parametrize(
    ("today", "yesterday", "expected"),
    [
        # Mercredi 02/12/2026 : lundi 30/11 à mardi 01/12, contre lundi 23/11 à mardi 24/11
        (date(2026, 12, 2), date(2026, 12, 1), (date(2026, 11, 23), date(2026, 11, 24))),
        # Dimanche : toute la semaine écoulée, contre toute la semaine précédente
        (date(2026, 12, 6), date(2026, 12, 5), (date(2026, 11, 23), date(2026, 11, 28))),
        # Lundi : aucun jour écoulé cette semaine, plage courante inversée, précédente inversée aussi
        (date(2026, 11, 30), date(2026, 11, 29), (date(2026, 11, 23), date(2026, 11, 22))),
        # Données en retard : jeudi 03/12 avec le dernier relevé du mardi 01/12
        (date(2026, 12, 3), date(2026, 12, 1), (date(2026, 11, 23), date(2026, 11, 24))),
        # Chevauchement de deux années
        (date(2027, 1, 1), date(2026, 12, 31), (date(2026, 12, 21), date(2026, 12, 24))),
    ],
)
def test_previous_week_range_miroir_de_la_periode_courante(
    today: date, yesterday: date, expected: tuple[date, date]
) -> None:
    assert HomeAssistantExporter._previous_week_range(today, yesterday) == expected


def test_plages_de_meme_longueur_sur_quatre_ans() -> None:
    """Invariant : un jour couvert cette fois-ci l'est aussi l'an dernier (mois) et la semaine d'avant (semaine)"""
    checked = 0
    day = date(2026, 1, 2)
    while day < date(2030, 1, 1):
        yesterday = day - timedelta(days=1)
        if yesterday.month == day.month:  # au moins un jour du mois courant écoulé
            start, end = HomeAssistantExporter._current_month_last_year_range(day, yesterday)
            assert (end - start).days == (yesterday - day.replace(day=1)).days, (day, start, end)
            checked += 1
        monday = day - timedelta(days=day.weekday())
        if yesterday >= monday:
            start, end = HomeAssistantExporter._previous_week_range(day, yesterday)
            assert (end - start).days == (yesterday - monday).days, (day, start, end)
            assert end < monday  # jamais de chevauchement avec la semaine en cours
            checked += 1
        day += timedelta(days=1)
    assert checked > 1500  # le garde-fou ne passe pas à vide


# ---------------------------------------------------------------------------
# Export complet sur une vraie base
# ---------------------------------------------------------------------------


@pytest.fixture
async def session(tmp_path: Path) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'periodes.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(ConsumptionData.__table__.create)
        await conn.run_sync(MaxPowerData.__table__.create)
    async with async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)() as db:
        yield db
    await engine.dispose()


@pytest.fixture
def freeze(monkeypatch: pytest.MonkeyPatch) -> Callable[[date], None]:
    """Fige `date.today()` et `datetime.now()` de l'exporteur à 08:00 du jour donné"""

    def _freeze(today: date) -> None:
        now = datetime(today.year, today.month, today.day, 8, 0)

        class FrozenDate(date):
            @classmethod
            def today(cls) -> date:
                return today

        class FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None) -> datetime:  # type: ignore[override]
                return now

        monkeypatch.setattr(home_assistant, "date", FrozenDate)
        monkeypatch.setattr(home_assistant, "datetime", FrozenDatetime)

    return _freeze


def add_days(session: AsyncSession, first: date, watts_per_day: list[int]) -> None:
    """Un relevé quotidien (DAILY, en Wh) par jour à partir de `first`"""
    for offset, value in enumerate(watts_per_day):
        session.add(
            ConsumptionData(
                usage_point_id=PDL,
                date=first + timedelta(days=offset),
                granularity=DataGranularity.DAILY,
                interval_start=None,
                value=value,
                raw_data=None,
            )
        )


async def export_attributes(session: AsyncSession) -> dict[str, Any]:
    """Attributs publiés par la carte Linky (exporteur réel, base SQLite réelle, offre et contrat neutres)"""
    await session.commit()

    exporter = HomeAssistantExporter({"mqtt_broker": "mqtt.local"})
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("BASE"), [], None))  # type: ignore[method-assign]
    published: dict[str, Any] = {}

    async def capture(client: Any, *, attributes: dict[str, Any] | None = None, **kwargs: Any) -> None:
        published.update(attributes or {})

    exporter._publish_sensor_old_format = capture  # type: ignore[method-assign]

    # Requêtes propres à l'export (offre, PDL, Tempo) : aucune ligne, la config d'export fait foi
    empty = MagicMock()
    empty.first.return_value = None
    empty.all.return_value = []
    empty.scalar_one_or_none.return_value = None
    db = MagicMock()
    db.execute = AsyncMock(return_value=empty)

    assert await exporter._export_linky_card_stats(MagicMock(), StatisticsService(session), db, PDL) == 1
    return published


async def test_mois_courant_compare_a_la_meme_periode_l_an_dernier(
    session: AsyncSession, freeze: Callable[[date], None]
) -> None:
    """#244 : le 02/12, 1er décembre (30,73 kWh) contre le 1er décembre 2025 (31,00 kWh), pas contre 976,60 kWh"""
    freeze(date(2026, 12, 2))
    add_days(session, date(2026, 12, 1), [30730])
    # Décembre 2025 entier : 31,00 kWh le 1er, puis 30 jours à 31,52 kWh, soit 976,60 kWh
    add_days(session, date(2025, 12, 1), [31000] + [31520] * 30)

    attributes = await export_attributes(session)

    assert attributes["current_month"] == 30.73
    assert attributes["current_month_last_year"] == 31.0  # 976,6 avant le correctif
    assert attributes["current_month_evolution"] == -0.9  # -96,9 avant le correctif


async def test_mois_courant_donnees_en_retard_suit_le_dernier_jour_connu(
    session: AsyncSession, freeze: Callable[[date], None]
) -> None:
    """Le 10/12 avec le dernier relevé du 05/12 : 5 jours cette année, les 5 mêmes jours l'an dernier"""
    freeze(date(2026, 12, 10))
    add_days(session, date(2026, 12, 1), [20000] * 5)
    add_days(session, date(2025, 12, 1), [22000] * 31)

    attributes = await export_attributes(session)

    assert attributes["current_month"] == 100.0
    assert attributes["current_month_last_year"] == 110.0  # 682,0 avant le correctif
    assert attributes["current_month_evolution"] == -9.1


async def test_premier_du_mois_aucune_evolution_au_lieu_de_moins_100_pour_cent(
    session: AsyncSession, freeze: Callable[[date], None]
) -> None:
    """Le 1er décembre, rien n'est encore écoulé ce mois-ci : 0 kWh des deux côtés, évolution 0 (pas -100 %)"""
    freeze(date(2026, 12, 1))
    add_days(session, date(2026, 11, 30), [30000])  # dernier relevé : 30/11
    add_days(session, date(2025, 12, 1), [31520] * 31)

    attributes = await export_attributes(session)

    assert attributes["current_month"] == 0.0
    assert attributes["current_month_last_year"] == 0.0  # 977,12 avant le correctif
    assert attributes["current_month_evolution"] == 0.0  # -100.0 avant le correctif


async def test_semaine_en_cours_comparee_aux_memes_jours_de_la_semaine_precedente(
    session: AsyncSession, freeze: Callable[[date], None]
) -> None:
    """Mercredi 02/12 : lundi et mardi (40,73 kWh) contre lundi et mardi de la semaine d'avant (41,00 kWh)"""
    freeze(date(2026, 12, 2))
    add_days(session, date(2026, 11, 30), [10000, 30730])  # lundi 30/11, mardi 01/12
    # Semaine précédente : lundi 23/11 à dimanche 29/11, 191,00 kWh en tout
    add_days(session, date(2026, 11, 23), [20000, 21000] + [30000] * 5)

    attributes = await export_attributes(session)

    assert attributes["current_week"] == 40.73
    assert attributes["current_week_evolution"] == -0.7  # -78.7 avant le correctif
    # `last_week` reste la semaine précédente complète, seule l'évolution compare des jours équivalents
    assert attributes["last_week"] == 191.0
