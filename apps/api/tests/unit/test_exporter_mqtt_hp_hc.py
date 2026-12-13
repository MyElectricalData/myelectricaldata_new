"""Exporteur MQTT générique : HC/HP dans consumption/stats (MED-152, issue #216)

La ventilation HC/HP est publiée dans `myelectricaldata/<pdl>/consumption/stats` depuis la 2.1.0 (MED-10),
mais aucun test ne gardait ce chemin côté MQTT (seul l'exporteur Home Assistant l'était). En 2.16.0, un PDL
sans option tarifaire (ni sur le PDL, ni dans le contrat) dont l'offre choisie était Tempo ou HC/HP était exporté
en BASE : les 8 clés HC/HP étaient ABSENTES du topic (corrigé en 2.16.1).

Base SQLite en mémoire : les vraies requêtes de `_get_consumption_stats` et `_get_pdl_contract_info` s'exécutent.
"""

from collections.abc import AsyncIterator
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models.base import Base
from src.models.client_mode import ConsumptionData, ContractData, DataGranularity
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.user import User
from src.models.pdl import PDL
from src.services.exporters import mqtt
from src.services.exporters.mqtt import MQTTExporter

# Instant figé : l'exporteur lit date.today() / datetime.now() (lundi 5 octobre 2026, hier = dimanche 4)
NOW = datetime(2026, 10, 5, 14, 30)
TODAY = NOW.date()
YESTERDAY = date(2026, 10, 4)
USAGE_POINT = "12345678901234"

HP_HC_KEYS = {
    f"{period}_{kind}_kwh" for period in ("yesterday", "this_week", "this_month", "this_year") for kind in ("hp", "hc")
}


class FrozenDate(date):
    @classmethod
    def today(cls) -> date:  # type: ignore[override]
        return TODAY


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None) -> datetime:  # type: ignore[override]
        return NOW


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mqtt, "date", FrozenDate)
    monkeypatch.setattr(mqtt, "datetime", FrozenDatetime)


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    # User : l'export lit la période d'analyse (users.analysis_period, MED-38)
    tables = [User, PDL, ContractData, ConsumptionData, EnergyOffer, EnergyProvider]
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[t.__table__ for t in tables]))  # type: ignore[misc]
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def make_exporter() -> MQTTExporter:
    exporter = MQTTExporter.__new__(MQTTExporter)
    exporter.config = {}
    return exporter


def add_pdl(db: AsyncSession, pricing_option: str | None, offer_type: str | None = None, **extra: Any) -> None:
    """PDL du client : option fournisseur éventuelle, offre choisie éventuelle (le cas du PDL « sans option »)"""
    offer_id = None
    if offer_type:
        offer_id = "offre-1"
        db.add(
            EnergyOffer(
                id=offer_id,
                provider_id="fournisseur-1",
                name=f"Offre {offer_type}",
                offer_type=offer_type,
                subscription_price=Decimal("10"),
            )
        )
    db.add(
        PDL(
            usage_point_id=USAGE_POINT,
            user_id="utilisateur-1",
            pricing_option=pricing_option,
            selected_offer_id=offer_id,
            **extra,
        )
    )


def add_consumption(db: AsyncSession) -> None:
    """Hier : 1,5 kWh au total (journalier), dont 1000 W de 23h à 23h30 (HC) et 2000 W de 12h à 12h30 (HP)"""
    db.add(ConsumptionData(usage_point_id=USAGE_POINT, date=YESTERDAY, granularity=DataGranularity.DAILY, value=1500))
    for interval_start, watts in (("23:00", 1000), ("12:00", 2000)):
        db.add(
            ConsumptionData(
                usage_point_id=USAGE_POINT,
                date=YESTERDAY,
                granularity=DataGranularity.DETAILED,
                interval_start=interval_start,
                value=watts,
                raw_data={"interval_length": "PT30M"},
            )
        )


# =============================================================================
# Fusion des clés HC/HP dans le topic (le garde-fou du branchement)
# =============================================================================


async def test_stats_merge_hp_hc_summary_when_available(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """Quand le résumé HC/HP est rendu, ses 8 clés sont fusionnées dans consumption/stats, à côté des totaux"""
    summary = {key: 1.0 for key in sorted(HP_HC_KEYS)}

    async def fake_summary(self: Any, db: AsyncSession, pdl: str, today: date) -> dict[str, float]:
        return summary

    monkeypatch.setattr(MQTTExporter, "_get_hp_hc_summary", fake_summary)
    add_consumption(db)
    await db.commit()

    stats = await make_exporter()._get_consumption_stats(db, USAGE_POINT)

    assert stats is not None
    assert HP_HC_KEYS <= stats.keys()
    assert {"yesterday_kwh", "this_week_kwh", "this_month_kwh", "this_year_kwh"} <= stats.keys()


async def test_stats_have_no_hp_hc_key_when_summary_is_none(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """Résumé None (BASE, sans plage HC, sans courbe détaillée) : totaux seuls, aucune clé HC/HP"""

    async def no_summary(self: Any, db: AsyncSession, pdl: str, today: date) -> None:
        return None

    monkeypatch.setattr(MQTTExporter, "_get_hp_hc_summary", no_summary)
    add_consumption(db)
    await db.commit()

    stats = await make_exporter()._get_consumption_stats(db, USAGE_POINT)

    assert stats is not None
    assert stats["yesterday_kwh"] == 1.5
    assert not HP_HC_KEYS & stats.keys()


# =============================================================================
# De bout en bout sur la base : contrat du PDL -> clés publiées (issue #216)
# =============================================================================


@pytest.mark.parametrize(
    ("pricing_option", "offer_type", "extra"),
    [
        pytest.param("HC_HP", None, {"offpeak_hours": {"ranges": ["22:00-06:00"]}}, id="hc-hp"),
        pytest.param("TEMPO", None, {}, id="tempo"),
        pytest.param(None, "TEMPO", {}, id="tempo-sans-option-offre-choisie"),
    ],
)
async def test_stats_publish_hp_hc_for_offpeak_contracts(
    db: AsyncSession, pricing_option: str | None, offer_type: str | None, extra: dict[str, Any]
) -> None:
    """HC/HP publiés pour les contrats à heures creuses, PDL Tempo sans option (#216, 2.16.1) compris"""
    add_pdl(db, pricing_option, offer_type, **extra)
    add_consumption(db)
    await db.commit()

    stats = await make_exporter()._get_consumption_stats(db, USAGE_POINT)

    assert stats is not None
    assert HP_HC_KEYS <= stats.keys()
    # 1000 W pendant 30 min = 0,5 kWh en HC (23h), 2000 W pendant 30 min = 1 kWh en HP (12h)
    assert (stats["yesterday_hc_kwh"], stats["yesterday_hp_kwh"]) == (0.5, 1.0)
    assert (stats["this_month_hc_kwh"], stats["this_month_hp_kwh"]) == (0.5, 1.0)
    assert (stats["this_year_hc_kwh"], stats["this_year_hp_kwh"]) == (0.5, 1.0)
    # La semaine commence ce lundi : la consommation d'hier (dimanche) n'y est pas
    assert (stats["this_week_hc_kwh"], stats["this_week_hp_kwh"]) == (0.0, 0.0)


async def test_stats_without_pricing_option_nor_offer_stay_base(db: AsyncSession) -> None:
    """PDL sans option ni offre choisie : profil BASE, totaux seuls (le cas BASE légitime, sans clé HC/HP)"""
    add_pdl(db, None)
    add_consumption(db)
    await db.commit()

    stats = await make_exporter()._get_consumption_stats(db, USAGE_POINT)

    assert stats is not None
    assert stats["yesterday_kwh"] == 1.5
    assert not HP_HC_KEYS & stats.keys()


async def test_stats_publish_this_week_hp_hc_mid_week(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """La semaine courante inclut les relevés depuis lundi, mais pas ceux du dimanche précédent."""

    class DecemberDate(date):
        @classmethod
        def today(cls) -> date:  # type: ignore[override]
            return date(2026, 12, 10)

    class DecemberDatetime(datetime):
        @classmethod
        def now(cls, tz=None) -> datetime:  # type: ignore[override]
            return datetime(2026, 12, 10, 14, 30)

    monkeypatch.setattr(mqtt, "date", DecemberDate)
    monkeypatch.setattr(mqtt, "datetime", DecemberDatetime)
    add_pdl(db, "HC_HP", None, offpeak_hours={"ranges": ["22:00-06:00"]})

    for day, daily_wh, hc_w, hp_w in (
        (6, 1500, 1000, 2000),
        (7, 3000, 2000, 4000),
        (8, 4500, 3000, 6000),
        (9, 6000, 4000, 8000),
    ):
        db.add(
            ConsumptionData(
                usage_point_id=USAGE_POINT, date=date(2026, 12, day), granularity=DataGranularity.DAILY, value=daily_wh
            )
        )
        for interval_start, watts in (("23:00", hc_w), ("12:00", hp_w)):
            db.add(
                ConsumptionData(
                    usage_point_id=USAGE_POINT,
                    date=date(2026, 12, day),
                    granularity=DataGranularity.DETAILED,
                    interval_start=interval_start,
                    value=watts,
                    raw_data={"interval_length": "PT30M"},
                )
            )
    await db.commit()

    stats = await make_exporter()._get_consumption_stats(db, USAGE_POINT)

    assert stats is not None
    assert HP_HC_KEYS <= stats.keys()
    assert stats["this_week_hc_kwh"] == pytest.approx(4.5)
    assert stats["this_week_hp_kwh"] == pytest.approx(9.0)
    assert stats["this_week_hc_kwh"] + stats["this_week_hp_kwh"] == pytest.approx(stats["this_week_kwh"])
    assert stats["this_month_hc_kwh"] == pytest.approx(5.0)
    assert stats["this_month_hp_kwh"] == pytest.approx(10.0)
    assert stats["yesterday_hc_kwh"] == pytest.approx(2.0)
    assert stats["yesterday_hp_kwh"] == pytest.approx(4.0)


# =============================================================================
# Jours entièrement HC (full_offpeak_weekdays) : hier = dimanche 4 octobre 2026 (weekday 6)
# =============================================================================


async def test_stats_full_offpeak_day_is_entirely_hc(db: AsyncSession) -> None:
    """Hier coché « entièrement HC » : la consommation de 12h (HP sinon) bascule en HC, aucun HP"""
    add_pdl(db, "HC_HP", None, offpeak_hours={"ranges": ["22:00-06:00"], "full_offpeak_weekdays": [6]})
    add_consumption(db)
    await db.commit()

    stats = await make_exporter()._get_consumption_stats(db, USAGE_POINT)

    assert stats is not None
    assert HP_HC_KEYS <= stats.keys()
    # 0,5 kWh (23h) + 1 kWh (12h) : tout en HC
    assert (stats["yesterday_hc_kwh"], stats["yesterday_hp_kwh"]) == (1.5, 0.0)
    assert (stats["this_month_hc_kwh"], stats["this_month_hp_kwh"]) == (1.5, 0.0)
    assert (stats["this_year_hc_kwh"], stats["this_year_hp_kwh"]) == (1.5, 0.0)


async def test_stats_other_full_offpeak_day_keeps_hp(db: AsyncSession) -> None:
    """Seul le mercredi est coché : hier (dimanche) garde sa répartition HC/HP habituelle"""
    add_pdl(db, "HC_HP", None, offpeak_hours={"ranges": ["22:00-06:00"], "full_offpeak_weekdays": [2]})
    add_consumption(db)
    await db.commit()

    stats = await make_exporter()._get_consumption_stats(db, USAGE_POINT)

    assert stats is not None
    assert (stats["yesterday_hc_kwh"], stats["yesterday_hp_kwh"]) == (0.5, 1.0)
