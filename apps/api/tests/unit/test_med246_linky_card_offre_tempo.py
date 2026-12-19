"""Carte Linky (linky-card) : coûts d'un PDL dont l'offre CHOISIE est Tempo (issue #280, MED-246)

Cas A : la passerelle donne l'option HC_HP au PDL, mais l'offre choisie dans le client est EDF Tempo
(6 prix couleur × HC/HP, ni hc_price ni hp_price). Le profil reste HC_HP (option du PDL lue avant
l'offre), les prix Tempo n'étaient jamais chargés et les prix HC/HP de l'offre valaient 0 :
dailyweek_cost, dailyweek_costHC et dailyweek_costHP restaient à -1 sur toute la période.
Pour les coûts de la carte, l'offre Tempo choisie impose ses prix par couleur, et la contradiction
entre l'offre et l'option du PDL est signalée au log.

Cas B : profil Tempo sans couleur connue : -1 voulu (un prix sans couleur serait faux).

Vraie base SQLite : ni _get_pdl_contract_info ni _get_pdl_prices ne sont remplacés.
"""

import logging
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models import PDL, Base, EnergyOffer, EnergyProvider, User
from src.models.tempo_day import TempoColor, TempoDay
from src.services.exporters import home_assistant
from src.services.exporters.home_assistant import HomeAssistantExporter

PDL_ID = "12345678901234"
YESTERDAY = date.today() - timedelta(days=1)
DAY_BEFORE = YESTERDAY - timedelta(days=1)
TEMPO_PRICES = {"blue_hc": 0.1, "blue_hp": 0.2, "white_hc": 0.3, "white_hp": 0.4, "red_hc": 0.5, "red_hp": 0.6}
# Veille d'avant-hier blanche (de 0 h à 6 h d'avant-hier), avant-hier rouge, hier bleu
COLORS = {DAY_BEFORE - timedelta(days=1): TempoColor.WHITE, DAY_BEFORE: TempoColor.RED, YESTERDAY: TempoColor.BLUE}


@pytest.fixture(autouse=True)
def _no_saved_analysis_period(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pas de période d'analyse enregistrée (MED-38) : année civile"""
    monkeypatch.setattr(home_assistant, "load_analysis_period", AsyncMock(return_value=None))


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


class Stats:
    """StatisticsService factice : 2 jours, 1 kWh de 4 h à 5 h (HC) et 1 kWh de 10 h à 11 h (HP), pas de 30 min"""

    def __init__(self, slots: list[tuple[str, int]] | None = None) -> None:
        # Demi-heures de 1000 W par défaut, soit 0,5 kWh chacune
        slots = slots or [("04:00", 1000), ("04:30", 1000), ("10:00", 1000), ("10:30", 1000)]
        total = sum(watts for _, watts in slots) // 2
        self.get_max_power_history = AsyncMock(return_value={})  # Aucune PMA dans ces fixtures (MED-261).
        self.get_daily_totals_range = AsyncMock(return_value={DAY_BEFORE: total, YESTERDAY: total})
        records = []
        for day in (DAY_BEFORE, YESTERDAY):
            records += [(day, start, watts, 30) for start, watts in slots]
        self.get_detailed_range = AsyncMock(return_value=records)
        self.get_hp_hc_year_total = AsyncMock(return_value=(2000, 2000))

    def __getattr__(self, name: str) -> Any:
        return AsyncMock(return_value=0)


def tempo_offer() -> EnergyOffer:
    return EnergyOffer(
        id="offre-tempo", provider_id="edf", name="Tempo - 9 kVA", offer_type="TEMPO", subscription_price=15,
        power_kva=9, is_active=True, **{f"tempo_{key}": value for key, value in TEMPO_PRICES.items()},
    )


def hc_hp_offer() -> EnergyOffer:
    return EnergyOffer(
        id="offre-hc", provider_id="edf", name="Tarif Bleu HC - 9 kVA", offer_type="HC_HP", subscription_price=15,
        power_kva=9, is_active=True, hc_price=0.2, hp_price=0.3,
    )


async def setup(
    db: AsyncSession, pricing_option: str, offer: EnergyOffer, colors: dict[date, TempoColor],
    offpeak_hours: str = "HC (22H00-6H00)",
) -> None:
    db.add_all([
        User(id="user", email="a@example.com", hashed_password="x", client_id="client", client_secret="secret"),
        EnergyProvider(id="edf", name="EDF"),
        offer,
        PDL(usage_point_id=PDL_ID, user_id="user", pricing_option=pricing_option, subscribed_power=9,
            offpeak_hours={"default": offpeak_hours}, selected_offer_id=offer.id),
        *[
            TempoDay(id=day.isoformat(), date=datetime(day.year, day.month, day.day, tzinfo=UTC), color=color)
            for day, color in colors.items()
        ],
    ])
    await db.commit()


def exporter_stub() -> HomeAssistantExporter:
    exporter = HomeAssistantExporter.__new__(HomeAssistantExporter)
    exporter.config = {}
    exporter.prefix = "myelectricaldata"
    exporter.discovery_prefix = "homeassistant"
    exporter.entity_language = "fr"
    return exporter


async def export(db: AsyncSession, stats: Stats | None = None) -> dict[str, Any]:
    exporter = exporter_stub()
    published: dict[str, Any] = {}

    async def publish(client: Any, **kwargs: Any) -> None:
        published.update(kwargs.get("attributes") or {})

    exporter._publish_sensor_old_format = AsyncMock(side_effect=publish)  # type: ignore[method-assign]
    await exporter._export_linky_card_stats(MagicMock(), stats or Stats(), db, PDL_ID)
    return published


def costs(attrs: dict[str, Any], index: int) -> tuple[str, str, str]:
    """(coût HC, coût HP, coût du jour) du jour `index` (0 = le plus récent)"""
    return (
        attrs["dailyweek_costHC"].split(",")[index],
        attrs["dailyweek_costHP"].split(",")[index],
        attrs["dailyweek_cost"].split(",")[index],
    )


def pdl_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage() for record in caplog.records
        if record.levelno >= logging.WARNING and record.name.startswith("src.services.exporters") and PDL_ID in record.getMessage()
    ]


async def test_cas_a_option_hc_hp_offre_tempo_choisie_couts_tempo(db: AsyncSession) -> None:
    await setup(db, "HC_HP", tempo_offer(), COLORS)
    attrs = await export(db)
    # Hier : HC de 4 h au prix rouge (jour Tempo d'avant-hier), HP de 10 h au prix bleu
    assert costs(attrs, 0) == ("0.5", "0.2", "0.7")
    # Avant-hier : HC de 4 h au prix blanc (veille), HP de 10 h au prix rouge
    assert costs(attrs, 1) == ("0.3", "0.6", "0.9")
    assert attrs["daily_cost"] == 0.7


async def test_cas_a_avertit_contradiction_offre_option(db: AsyncSession, caplog: pytest.LogCaptureFixture) -> None:
    await setup(db, "HC_HP", tempo_offer(), COLORS)
    with caplog.at_level(logging.WARNING, logger="src.services.exporters"):
        await export(db)
    assert any("TEMPO" in message and "HC_HP" in message for message in pdl_warnings(caplog))


async def test_option_tempo_offre_tempo_vrai_chemin(db: AsyncSession) -> None:
    """Non-régression : option et offre Tempo, sans aucun mock de la résolution des prix"""
    await setup(db, "TEMPO", tempo_offer(), COLORS)
    attrs = await export(db)
    assert costs(attrs, 0) == ("0.5", "0.2", "0.7")
    assert costs(attrs, 1) == ("0.3", "0.6", "0.9")
    assert attrs["daily_cost"] == 0.7


async def test_option_hc_hp_offre_hc_hp_sans_avertissement(db: AsyncSession, caplog: pytest.LogCaptureFixture) -> None:
    await setup(db, "HC_HP", hc_hp_offer(), COLORS)
    with caplog.at_level(logging.WARNING, logger="src.services.exporters"):
        attrs = await export(db)
    # 1 kWh HC à 0,2 et 1 kWh HP à 0,3, quelle que soit la couleur Tempo
    assert costs(attrs, 0) == ("0.2", "0.3", "0.5")
    assert pdl_warnings(caplog) == []


async def test_cas_b_couleurs_absentes_couts_a_moins_un(db: AsyncSession) -> None:
    """Profil Tempo sans couleur connue : coûts à -1, l'énergie HC/HP reste publiée"""
    await setup(db, "TEMPO", tempo_offer(), {})
    attrs = await export(db)
    assert costs(attrs, 0) == ("-1", "-1", "-1")
    assert costs(attrs, 1) == ("-1", "-1", "-1")
    assert attrs["dailyweek_HC"].split(",")[:2] == ["1.0", "1.0"]


async def test_cas_a_offre_tempo_incomplete_grille_du_catalogue(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """Offre Tempo choisie sans prix rouge sur une option HC_HP : grille Tempo de repli, pas le Tarif Bleu HC/HP"""
    catalogue = AsyncMock(return_value=(dict(TEMPO_PRICES), "catalogue"))
    monkeypatch.setattr(HomeAssistantExporter, "_get_catalogue_tempo_prices", catalogue)
    offer = tempo_offer()
    offer.tempo_red_hc = None
    offer.tempo_red_hp = None
    await setup(db, "HC_HP", offer, COLORS)
    attrs = await export(db)
    assert catalogue.await_count >= 1
    assert costs(attrs, 0) == ("0.5", "0.2", "0.7")
    assert costs(attrs, 1) == ("0.3", "0.6", "0.9")


async def test_cas_a_heures_creuses_tempo_fixes_pas_celles_du_pdl(db: AsyncSession) -> None:
    """Revue : prix Tempo = HC Tempo de 22 h à 6 h, même si l'option HC_HP du PDL a d'autres plages (23 h-7 h)"""
    await setup(db, "HC_HP", tempo_offer(), COLORS, offpeak_hours="HC (23H00-7H00)")
    # 22 h-22 h 30 : HC Tempo (HP pour le PDL), 0,5 kWh ; 6 h 30-7 h : HP Tempo (HC pour le PDL), 1 kWh
    attrs = await export(db, Stats([("22:00", 1000), ("06:30", 2000)]))
    # Hier bleu : 0,5 kWh x 0,1 en HC et 1 kWh x 0,2 en HP
    assert costs(attrs, 0) == ("0.05", "0.2", "0.25")


async def test_capteurs_de_cout_option_hc_hp_offre_tempo_jamais_a_zero(db: AsyncSession) -> None:
    """Revue : grille Tempo sur un profil HC_HP, aucun capteur de coût HC/HP à 0 € (clés hc/hp absentes)"""
    await setup(db, "HC_HP", tempo_offer(), COLORS)
    exporter = exporter_stub()
    exporter._publish_sensor_old_format = AsyncMock()  # type: ignore[method-assign]
    exporter._has_full_detailed_day = AsyncMock(return_value=True)  # type: ignore[method-assign]
    exporter._get_hp_hc_summary = AsyncMock(  # type: ignore[method-assign]
        return_value={"yesterday_hp_kwh": 1.0, "yesterday_hc_kwh": 1.0}
    )
    # Statistiques long terme d'un profil HC_HP : séries hc/hp, sans couleur
    hours = [f"{YESTERDAY.isoformat()}T{hour:02d}:00:00" for hour in range(24)]
    exporter._get_consumption_statistics_by_tariff = AsyncMock(  # type: ignore[method-assign]
        return_value={"hc": [{"start": h, "state": 0.1} for h in hours], "hp": [{"start": h, "state": 0.1} for h in hours]}
    )
    stats = MagicMock()
    stats.get_day_total = AsyncMock(return_value=4800)
    await exporter._export_cost_sensors(MagicMock(), stats, db, PDL_ID)
    states = [call.kwargs.get("state") for call in exporter._publish_sensor_old_format.await_args_list]
    assert 0 not in states and 0.0 not in states
