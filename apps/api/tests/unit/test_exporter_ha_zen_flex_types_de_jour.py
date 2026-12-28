"""Panneau Énergie, offre EDF Zen Flex : 6 séries type de jour × HC/HP en option (issue #291)

Même principe que les 6 séries Tempo. Désactivée par défaut : les séries hc / hp restent alimentées.
"""

from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.models.zen_flex_day import ZenFlexDayType
from src.services.exporters.home_assistant import ZEN_FLEX_SERIES, HomeAssistantExporter
from src.services.exporters.tariff import ZEN_FLEX_OFFPEAK_RANGES, TariffProfile

from .test_exporter_ha_cout import ZEN_FLEX_PROD
from .test_exporter_ha_cout import fake_db as offer_db
from .test_exporter_ha_incremental import (
    INCREMENTAL_STATE,
    PDL,
    PREFIX,
    by_tag,
    fake_db,
    import_exporter,
    make_exporter,
    paris,
    run_import,
    slot,
)

SOBRIETE_DAY, ECO_DAY, BONUS_DAY = date(2026, 1, 15), date(2026, 1, 16), date(2026, 1, 17)
CALENDAR = {SOBRIETE_DAY: ZenFlexDayType.SOBRIETE, ECO_DAY: ZenFlexDayType.ECO, BONUS_DAY: ZenFlexDayType.BONUS}
ZEN_FLEX = TariffProfile("HC_HP", zen_flex=True)


def zen_exporter(
    calendar: dict[date, ZenFlexDayType] | None = None, enabled: bool = True, profile: TariffProfile = ZEN_FLEX
) -> HomeAssistantExporter:
    exporter = make_exporter()
    if enabled:
        exporter.config["energy_zen_flex_day_types"] = True
    exporter._export_warnings = []
    exporter._get_pdl_contract_info = AsyncMock(return_value=(profile, ZEN_FLEX_OFFPEAK_RANGES, None))  # type: ignore[method-assign]
    exporter._get_zen_flex_days = AsyncMock(return_value=CALENDAR if calendar is None else calendar)  # type: ignore[method-assign]
    return exporter


def slots(*days: date) -> list[SimpleNamespace]:
    """1 kWh à 2h (HC) et 2 kWh à 10h (HP) chaque jour"""
    return [s for day in days for s in (slot(day, 2, 1000), slot(day, 10, 2000))]


async def consumption(exporter: HomeAssistantExporter, records: list[Any], **kwargs: Any) -> dict[str, list[dict[str, Any]]]:
    return await exporter._get_consumption_statistics_by_tariff(fake_db(records), PDL, **kwargs)


async def test_six_series_by_day_type() -> None:
    stats = await consumption(zen_exporter(), slots(SOBRIETE_DAY, ECO_DAY, BONUS_DAY))
    assert by_tag(stats) == {
        "sobriete_hc": [("2026-01-15T02", 1.0)], "sobriete_hp": [("2026-01-15T10", 2.0)],
        "eco_hc": [("2026-01-16T02", 1.0)], "eco_hp": [("2026-01-16T10", 2.0)],
        "bonus_hc": [("2026-01-17T02", 1.0)], "bonus_hp": [("2026-01-17T10", 2.0)],
    }


async def test_series_without_any_day_are_kept_empty() -> None:
    """Aucun jour Bonus : série vide gardée, l'import crée la statistique dans HA (comme Tempo rouge)"""
    stats = await consumption(zen_exporter(), slots(ECO_DAY))
    assert set(stats) == set(ZEN_FLEX_SERIES)
    assert stats["bonus_hp"] == []


@pytest.mark.parametrize(
    ("enabled", "profile"),
    [(False, ZEN_FLEX), (True, TariffProfile("HC_HP"))],
    ids=["option-absente", "autre-offre"],
)
async def test_hc_hp_series_unchanged_without_the_option_or_the_offer(enabled: bool, profile: TariffProfile) -> None:
    exporter = zen_exporter(enabled=enabled, profile=profile)
    stats = await consumption(exporter, slots(SOBRIETE_DAY, ECO_DAY))
    assert by_tag(stats) == {
        "hc": [("2026-01-15T02", 1.0), ("2026-01-16T02", 2.0)],
        "hp": [("2026-01-15T10", 2.0), ("2026-01-16T10", 4.0)],
    }
    exporter._get_zen_flex_days.assert_not_awaited()  # type: ignore[attr-defined]
    assert exporter._profile_tariff_tags(profile) == {"hc", "hp"}


async def test_day_type_covers_the_civil_day() -> None:
    """Les heures creuses de 20h à 8h changent de type à minuit, comme leur prix"""
    records = [slot(SOBRIETE_DAY, 23, 1000), slot(ECO_DAY, 0, 1000)]
    stats = await consumption(zen_exporter(), records)
    assert by_tag(stats) == {"sobriete_hc": [("2026-01-15T23", 1.0)], "eco_hc": [("2026-01-16T00", 1.0)]}


async def test_slot_across_a_period_boundary_is_split() -> None:
    """Plage HC décalée (13h15) : le créneau de 13h est partagé entre HP et HC du même type de jour"""
    exporter = zen_exporter()
    exporter._get_pdl_contract_info = AsyncMock(return_value=(ZEN_FLEX, [(13 * 60 + 15, 18 * 60)], None))  # type: ignore[method-assign]
    stats = await consumption(exporter, [slot(SOBRIETE_DAY, 13, 1000)])
    assert by_tag(stats) == {"sobriete_hc": [("2026-01-15T13", 0.5)], "sobriete_hp": [("2026-01-15T13", 0.5)]}


async def test_daily_reading_is_spread_within_its_day_type() -> None:
    """Jour sans courbe : relevé quotidien réparti sur 24 h, 17 creuses et 7 pleines"""
    daily = SimpleNamespace(date=SOBRIETE_DAY, interval_start=None, value=24000, raw_data=None)
    stats = await zen_exporter()._get_consumption_statistics_by_tariff(fake_db([], daily=[daily]), PDL)
    assert {tag: (len(rows), rows[-1]["sum"]) for tag, rows in stats.items() if rows} == {
        "sobriete_hc": (17, 17.0), "sobriete_hp": (7, 7.0),
    }


async def test_export_stops_before_a_day_missing_from_the_calendar() -> None:
    """Jour pas encore synchronisé : aucune série ne le dépasse, il sera rangé dans son vrai type ensuite"""
    exporter = zen_exporter({SOBRIETE_DAY: ZenFlexDayType.SOBRIETE, BONUS_DAY: ZenFlexDayType.BONUS})
    stats = await consumption(exporter, slots(SOBRIETE_DAY, ECO_DAY, BONUS_DAY))
    assert by_tag(stats) == {"sobriete_hc": [("2026-01-15T02", 1.0)], "sobriete_hp": [("2026-01-15T10", 2.0)]}
    assert any("2026-01-16" in warning for warning in exporter._export_warnings)


async def test_empty_calendar_exports_nothing() -> None:
    """Calendrier jamais synchronisé : rien en Éco par défaut, ces heures ne seraient jamais corrigées"""
    stats = await consumption(zen_exporter({}), slots(SOBRIETE_DAY))
    assert by_tag(stats) == {}


async def test_history_before_the_offer_launch_is_eco_without_cost() -> None:
    before, launch = date(2023, 10, 31), date(2023, 11, 1)
    exporter = zen_exporter({launch: ZenFlexDayType.ECO})
    stats = await consumption(exporter, slots(before, launch))
    assert by_tag(stats)["eco_hp"] == [("2023-10-31T10", 2.0), ("2023-11-01T10", 4.0)]
    cost = await exporter._get_cost_statistics_by_tariff(offer_db(ZEN_FLEX_PROD), PDL, stats)
    assert [s["start"][:10] for s in cost["eco_hp"]] == ["2023-11-01"]


async def test_cost_series_use_the_price_of_the_day() -> None:
    """Six séries de coût ; leur total est celui des deux séries hc / hp"""
    records = slots(SOBRIETE_DAY, ECO_DAY, BONUS_DAY)
    totals = []
    for enabled in (True, False):
        exporter = zen_exporter(enabled=enabled)
        stats = await consumption(exporter, records)
        cost = await exporter._get_cost_statistics_by_tariff(offer_db(ZEN_FLEX_PROD), PDL, stats)
        if enabled:
            assert {tag: [s["state"] for s in rows] for tag, rows in cost.items()} == {
                "sobriete_hc": [0.2091], "sobriete_hp": [1.4506],
                "eco_hc": [0.1519], "eco_hp": [0.4182],
                "bonus_hc": [0.1519], "bonus_hp": [0.4182],
            }
        totals.append(exporter._total_cost_series(cost))
    assert totals[0] == totals[1]


async def test_incremental_series_resume_from_their_own_point() -> None:
    stats = await consumption(
        zen_exporter(), slots(SOBRIETE_DAY, ECO_DAY), since_date=paris(SOBRIETE_DAY, 2),
        initial_sums={"sobriete_hc": 50.0, "eco_hp": 300.0}, last_dates_by_tariff={"sobriete_hc": paris(SOBRIETE_DAY, 2)},
    )
    assert by_tag(stats) == {
        "sobriete_hp": [("2026-01-15T10", 2.0)], "eco_hc": [("2026-01-16T02", 1.0)], "eco_hp": [("2026-01-16T10", 302.0)],
    }


async def test_enabling_the_option_ignores_the_former_hc_hp_resume_points() -> None:
    """Option activée après coup : les séries hc / hp figées ne font pas relire la base à chaque import"""
    exporter = zen_exporter()
    since = await exporter._incremental_since(
        MagicMock(), PDL,
        {"hc": paris(date(2025, 1, 1), 2), "eco_hc": paris(ECO_DAY, 2)}, {}, None, paris(ECO_DAY, 10),
    )
    assert since == paris(ECO_DAY, 2)


@pytest.mark.parametrize("with_progress", [False, True], ids=["import_statistics", "with_progress"])
async def test_import_writes_named_statistics(with_progress: bool) -> None:
    exporter, _ = import_exporter(INCREMENTAL_STATE)
    exporter._get_consumption_statistics_by_tariff = AsyncMock(return_value={"sobriete_hp": []})  # type: ignore[method-assign]
    names: dict[str, str] = {}

    async def capture(ws: Any, stats: Any, metadata: dict[str, Any], msg_id_start: int, **_: Any) -> tuple[int, int, list[str]]:
        names[metadata["statistic_id"]] = metadata["name"]
        return 0, msg_id_start + 1, []

    exporter._import_stats_in_chunks = capture  # type: ignore[method-assign,assignment]
    await run_import(exporter, with_progress)
    assert names[f"{PREFIX}:consumption_{PDL}_sobriete_hp"] == f"Consommation {PDL} Zen Flex Sobriété HP"
