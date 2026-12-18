"""Tests de la logique tarifaire partagée des exporters (issue #113 : export HP/HC)"""

from datetime import date
from types import SimpleNamespace

import pytest

from src.services.exporters.tariff import (
    DEFAULT_OFFPEAK_RANGES,
    TariffProfile,
    declared_interval_minutes,
    interval_minutes,
    interval_wh,
    is_offpeak,
    is_offpeak_slot,
    parse_offpeak_ranges,
    hp_hc_window_start,
    infer_interval_minutes,
    offpeak_fraction,
    offpeak_slot_fraction,
    split_hp_hc_wh,
    summarize_hp_hc_kwh,
    tariff_profile,
)

MONDAY = date(2026, 9, 28)
SATURDAY = date(2026, 10, 3)
SUNDAY = date(2026, 10, 4)

NIGHT = [(22 * 60, 6 * 60)]  # 22:00 - 06:00
NIGHT_HALF = [(22 * 60 + 30, 6 * 60 + 30)]  # 22:30 - 06:30


def rec(day: date, start: str | None, value_w: int, raw_data: dict | None = None) -> SimpleNamespace:
    return SimpleNamespace(date=day, interval_start=start, value=value_w, raw_data=raw_data)


# =============================================================================
# tariff_profile
# =============================================================================


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, TariffProfile("BASE")),
        ("", TariffProfile("BASE")),
        ("BASE", TariffProfile("BASE")),
        ("base", TariffProfile("BASE")),
        ("BASE_WEEKEND", TariffProfile("BASE")),
        ("INCONNUE", TariffProfile("BASE")),
        # Cause racine de l'issue #113 : la valeur canonique est HC_HP
        ("HC_HP", TariffProfile("HC_HP")),
        ("hc_hp", TariffProfile("HC_HP")),
        ("HC/HP", TariffProfile("HC_HP")),
        ("HCHP", TariffProfile("HC_HP")),
        ("EJP", TariffProfile("HC_HP")),
        ("SEASONAL", TariffProfile("HC_HP")),
        ("ZEN_FLEX", TariffProfile("HC_HP")),
        # Heures pleines aussi le week-end (prix différent) : HC/HP simple
        ("HC_WEEKEND", TariffProfile("HC_HP")),
        ("WEEKEND", TariffProfile("HC_HP")),
        ("HC_NUIT_WEEKEND", TariffProfile("HC_HP", weekend_offpeak=True)),
        ("TEMPO", TariffProfile("TEMPO")),
        ("tempo", TariffProfile("TEMPO")),
    ],
)
def test_tariff_profile(raw: str | None, expected: TariffProfile) -> None:
    assert tariff_profile(raw) == expected


# =============================================================================
# parse_offpeak_ranges
# =============================================================================


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, []),
        ({}, []),
        ("", []),
        ({"foo": "bar"}, []),
        # Format normalisé écrit par routers/pdl.py et services/sync.py
        ({"ranges": ["22:00-06:00"]}, [(1320, 360)]),
        ({"ranges": ["02:30-06:30", "13:00-15:00"]}, [(150, 390), (780, 900)]),
        # Brut Enedis
        ({"default": "HC (22H00-6H00)"}, [(1320, 360)]),
        ({"default": "HC (2H30-6H30;13H00-15H00;21H30-23H30)"}, [(150, 390), (780, 900), (1290, 1410)]),
        ("HC (22H00-6H00)", [(1320, 360)]),
        # Ancien format : toutes les plages, pas seulement la première
        ([{"start": "22:00", "end": "06:00"}, {"start": "12:00", "end": "14:00"}], [(1320, 360), (720, 840)]),
        (["22:30-06:30"], [(1350, 390)]),
        # "ranges" vide : on retombe sur les autres clés
        ({"ranges": [], "default": "HC (22H00-6H00)"}, [(1320, 360)]),
        # Heures sans minutes
        ("HC (22H-6H)", [(1320, 360)]),
    ],
)
def test_parse_offpeak_ranges(raw: object, expected: list[tuple[int, int]]) -> None:
    assert parse_offpeak_ranges(raw) == expected


def test_default_offpeak_ranges_is_night() -> None:
    assert DEFAULT_OFFPEAK_RANGES == [(1320, 360)]


# =============================================================================
# is_offpeak
# =============================================================================


@pytest.mark.parametrize(
    ("hour", "minute", "ranges", "expected"),
    [
        (23, 0, NIGHT, True),
        (5, 30, NIGHT, True),
        (22, 0, NIGHT, True),
        (6, 0, NIGHT, False),
        (21, 30, NIGHT, False),
        (12, 0, NIGHT, False),
        # Plages à la demi-heure : la minute compte
        (22, 0, NIGHT_HALF, False),
        (22, 30, NIGHT_HALF, True),
        (6, 0, NIGHT_HALF, True),
        (6, 30, NIGHT_HALF, False),
        # Plage de journée
        (14, 0, [(780, 900)], True),
        (15, 0, [(780, 900)], False),
        # Aucune plage : jamais creux (le repli 22h-6h est le choix de l'appelant)
        (23, 0, [], False),
    ],
)
def test_is_offpeak_weekday(hour: int, minute: int, ranges: list[tuple[int, int]], expected: bool) -> None:
    assert is_offpeak(MONDAY, hour, minute, ranges) is expected


@pytest.mark.parametrize("day", [SATURDAY, SUNDAY])
def test_is_offpeak_weekend_offer(day: date) -> None:
    assert is_offpeak(day, 12, 0, NIGHT, weekend_offpeak=True) is True


def test_is_offpeak_weekend_offer_uses_ranges_on_weekdays() -> None:
    assert is_offpeak(MONDAY, 12, 0, NIGHT, weekend_offpeak=True) is False


def test_is_offpeak_weekend_without_weekend_offer() -> None:
    assert is_offpeak(SATURDAY, 12, 0, NIGHT) is False


@pytest.mark.parametrize(
    ("interval_start", "expected"),
    [("23:00", True), ("22:30:00", True), ("12:00", False), (None, None), ("", None), ("xx:yy", None)],
)
def test_is_offpeak_slot(interval_start: str | None, expected: bool | None) -> None:
    assert is_offpeak_slot(MONDAY, interval_start, NIGHT) is expected


# =============================================================================
# interval_wh
# =============================================================================


@pytest.mark.parametrize(
    ("value_w", "raw_data", "expected"),
    [
        (1000, None, 500.0),
        (1000, {}, 500.0),
        (1000, {"interval_length": "PT30M"}, 500.0),
        (1000, {"interval_length": "PT15M"}, 250.0),
        (1000, {"interval_length": "PT60M"}, 1000.0),
        (600, {"interval_length": "PT10M"}, 100.0),
        (600, {"interval_length": "PT1H"}, 600.0),
        # Format Data Connect 2026 : pas dans "p", prioritaire sur interval_length
        (1000, {"p": "PT15M"}, 250.0),
        (600, {"p": "PT10M", "interval_length": "PT30M"}, 100.0),
    ],
)
def test_interval_wh(value_w: int, raw_data: dict | None, expected: float) -> None:
    assert interval_wh(value_w, raw_data) == pytest.approx(expected)


# =============================================================================
# split_hp_hc_wh
# =============================================================================


def test_split_hp_hc_wh() -> None:
    records = [
        rec(MONDAY, "23:00", 1000),  # HC : 500 Wh
        rec(MONDAY, "12:00", 2000),  # HP : 1000 Wh
        rec(MONDAY, "06:00", 400),  # HP (borne de fin exclue) : 200 Wh
        rec(MONDAY, None, 99999),  # journalier : non ventilable, ignoré
    ]
    assert split_hp_hc_wh(records, NIGHT) == {"hp": pytest.approx(1200.0), "hc": pytest.approx(500.0)}


def test_split_hp_hc_wh_weekend_offer() -> None:
    records = [rec(SATURDAY, "12:00", 2000), rec(MONDAY, "12:00", 2000)]
    assert split_hp_hc_wh(records, NIGHT, weekend_offpeak=True) == {
        "hp": pytest.approx(1000.0),
        "hc": pytest.approx(1000.0),
    }


def test_split_hp_hc_wh_empty() -> None:
    assert split_hp_hc_wh([], NIGHT) == {"hp": 0.0, "hc": 0.0}


# =============================================================================
# summarize_hp_hc_kwh (payload MQTT)
# =============================================================================


def test_summarize_hp_hc_kwh() -> None:
    today = date(2026, 10, 7)  # mercredi : hier = mardi 6, semaine depuis lundi 5
    records = [
        rec(date(2026, 10, 6), "23:00", 1000),  # HC 0,5 kWh : hier, semaine, mois, année
        rec(date(2026, 10, 6), "12:00", 2000),  # HP 1,0 kWh : hier, semaine, mois, année
        rec(date(2026, 10, 5), "12:00", 4000),  # HP 2,0 kWh : semaine, mois, année
        rec(date(2026, 10, 2), "02:00", 600),  # HC 0,3 kWh : mois, année
        rec(date(2026, 3, 10), "12:00", 8000),  # HP 4,0 kWh : année
        rec(date(2025, 12, 31), "12:00", 8000),  # année précédente : exclu
    ]
    assert summarize_hp_hc_kwh(records, today, NIGHT) == {
        "yesterday_hp_kwh": 1.0,
        "yesterday_hc_kwh": 0.5,
        "this_week_hp_kwh": 3.0,
        "this_week_hc_kwh": 0.5,
        "this_month_hp_kwh": 3.0,
        "this_month_hc_kwh": 0.8,
        "this_year_hp_kwh": 7.0,
        "this_year_hc_kwh": 0.8,
    }


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 10, 7), date(2026, 1, 1)),  # en cours d'année : le 1er janvier
        (date(2027, 1, 1), date(2026, 12, 28)),  # vendredi 1er janvier : semaine depuis lundi 28/12
        (date(2027, 1, 4), date(2027, 1, 1)),  # lundi 4 : hier = dimanche 3, année depuis le 1er
        (date(2029, 1, 1), date(2028, 12, 31)),  # lundi 1er janvier : hier = 31/12
    ],
)
def test_hp_hc_window_start(today: date, expected: date) -> None:
    assert hp_hc_window_start(today) == expected


def test_hp_hc_window_start_analysis_period_mid_month() -> None:
    """Revue MED-253 : periode d'analyse depuis le 15/12, export le vendredi 18 : le mois part du 1er"""
    assert hp_hc_window_start(date(2026, 12, 18), date(2026, 12, 15)) == date(2026, 12, 1)


def test_summarize_hp_hc_kwh_early_january() -> None:
    today = date(2027, 1, 2)  # samedi : semaine depuis lundi 28/12/2026, hier = 01/01/2027
    records = [
        rec(date(2026, 12, 28), "12:00", 2000),  # HP 1,0 kWh : semaine seulement
        rec(date(2027, 1, 1), "23:00", 1000),  # HC 0,5 kWh : hier, semaine, mois, année
    ]
    result = summarize_hp_hc_kwh(records, today, NIGHT)
    assert result["this_week_hp_kwh"] == 1.0
    assert result["this_week_hc_kwh"] == 0.5
    assert result["yesterday_hc_kwh"] == 0.5
    assert result["this_year_hp_kwh"] == 0.0
    assert result["this_year_hc_kwh"] == 0.5


def test_tariff_profile_unknown_option_warns(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING"):
        assert tariff_profile("BTINFMUDT") == TariffProfile("BASE")
    assert "BTINFMUDT" in caplog.text


def test_tariff_profile_base_does_not_warn(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING"):
        tariff_profile("BASE")
        tariff_profile(None)
    assert caplog.text == ""


# =============================================================================
# Plages HC hors demi-heure : ventilation au prorata des minutes (23h32-5h32, 14h32-16h32)
# =============================================================================

# Plages relevées sur un contrat réel (forum HACF) : bascules à :32, au milieu d'un créneau de 30 min
ODD = [(23 * 60 + 32, 5 * 60 + 32), (14 * 60 + 32, 16 * 60 + 32)]


@pytest.mark.parametrize(
    ("start", "duration", "expected"),
    [
        (23 * 60 + 30, 30, 28 / 30),  # 23h30-0h00 : 28 min HC
        (5 * 60 + 30, 30, 2 / 30),  # 5h30-6h00 : 2 min HC
        (14 * 60 + 30, 30, 28 / 30),  # 14h30-15h00
        (16 * 60 + 30, 30, 2 / 30),  # 16h30-17h00
        (2 * 60, 30, 1.0),  # en pleine nuit
        (12 * 60, 30, 0.0),  # en journée
        (23 * 60 + 30, 60, 58 / 60),  # créneau qui passe minuit
    ],
)
def test_offpeak_fraction_odd_ranges(start: int, duration: int, expected: float) -> None:
    assert offpeak_fraction(MONDAY, start, duration, ODD) == pytest.approx(expected)


def test_offpeak_fraction_whole_slots_unchanged() -> None:
    # plages sur la demi-heure : chaque créneau reste entièrement HC ou HP, comme avant
    assert offpeak_fraction(MONDAY, 22 * 60, 30, NIGHT) == 1.0
    assert offpeak_fraction(MONDAY, 21 * 60 + 30, 30, NIGHT) == 0.0
    assert offpeak_fraction(MONDAY, 6 * 60, 30, NIGHT_HALF) == 1.0
    assert offpeak_fraction(MONDAY, 6 * 60 + 30, 30, NIGHT_HALF) == 0.0


def test_offpeak_fraction_weekend_offer() -> None:
    assert offpeak_fraction(SATURDAY, 12 * 60, 30, ODD, weekend_offpeak=True) == 1.0


def test_offpeak_slot_fraction() -> None:
    assert offpeak_slot_fraction(MONDAY, "23:30", ODD) == pytest.approx(28 / 30)
    assert offpeak_slot_fraction(MONDAY, "23:30", ODD, minutes=10) == pytest.approx(8 / 10)
    assert offpeak_slot_fraction(MONDAY, None, ODD) is None


def test_split_hp_hc_wh_odd_ranges() -> None:
    # 1 000 W sur chaque créneau limite : 500 Wh répartis au prorata
    records = [rec(MONDAY, start, 1000) for start in ("23:30", "05:30", "14:30", "16:30")]
    totals = split_hp_hc_wh(records, ODD)
    assert totals["hc"] == pytest.approx(500 * (28 + 2 + 28 + 2) / 30)
    assert totals["hp"] == pytest.approx(500 * (2 + 28 + 2 + 28) / 30)
    assert totals["hc"] + totals["hp"] == pytest.approx(2000)


def test_summarize_hp_hc_kwh_odd_ranges() -> None:
    today = date(2026, 10, 29)
    yesterday = date(2026, 10, 28)
    result = summarize_hp_hc_kwh([rec(yesterday, "23:30", 1200)], today, ODD)
    assert result["yesterday_hc_kwh"] == pytest.approx(0.56)  # 600 Wh x 28/30
    assert result["yesterday_hp_kwh"] == pytest.approx(0.04)


@pytest.mark.parametrize(
    ("starts", "expected"),
    [
        (["00:00", "00:30", "01:00"], 30),
        (["00:00", "00:10", "00:20"], 10),
        (["01:00"], 30),
        ([None, "bad"], 30),
    ],
)
def test_infer_interval_minutes(starts: list, expected: int) -> None:
    assert infer_interval_minutes(starts) == expected


def test_slot_wh_selon_le_pas_de_la_courbe():
    """Puissance moyenne (W) × durée du créneau : 1 000 W pendant 30 / 15 / 10 min"""
    from src.services.exporters.tariff import slot_wh

    assert slot_wh(1000, 30) == 500
    assert slot_wh(1000, 15) == 250
    assert slot_wh(1000, 10) == pytest.approx(166.667, rel=1e-3)
    assert slot_wh(1000, 0) == 500  # pas inconnu : 30 min


def test_journee_au_pas_de_15_min_non_doublee():
    """Courbe au pas de 15 min, 1 000 W toute la journée : 24 kWh, pas 48 (#13 content-card-linky-new)"""
    from src.services.exporters.tariff import infer_interval_minutes, slot_wh

    starts = [f"{m // 60:02d}:{m % 60:02d}" for m in range(0, 1440, 15)]
    slot = infer_interval_minutes(starts)
    assert slot == 15
    assert sum(slot_wh(1000, slot) for _ in starts) == 24000


@pytest.mark.parametrize(
    ("raw_data", "declared", "effective"),
    [
        ({"p": "PT15M"}, 15, 15),
        ({"interval_length": "PT10M"}, 10, 10),
        ({"p": "PT1H"}, 60, 60),
        ({}, None, 30),
        (None, None, 30),
        ({"p": "PT0M"}, None, 30),
        ({"p": "n/a"}, None, 30),
    ],
)
def test_declared_interval_minutes(raw_data: dict | None, declared: int | None, effective: int) -> None:
    """Pas déclaré par le relevé (None s'il manque, pour laisser le pas déduit de la journée prendre le relais)"""
    assert declared_interval_minutes(raw_data) == declared
    assert interval_minutes(raw_data) == effective


# =============================================================================
# Jours entièrement HC (full_offpeak_weekdays)
# =============================================================================

TUESDAY = date(2026, 9, 29)
WEDNESDAY = date(2026, 9, 30)  # weekday() == 2
WEDNESDAY_FULL = frozenset({2})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"full_offpeak_weekdays": [2, 5, 6]}, frozenset({2, 5, 6})),
        ({"full_offpeak_weekdays": [0]}, frozenset({0})),
        ({"full_offpeak_weekdays": []}, frozenset()),
        ({"full_offpeak_weekdays": None}, frozenset()),
        ({}, frozenset()),
        ({"full_offpeak_weekdays": [7, -1, "2", 2.0, None]}, frozenset()),  # hors 0..6 ou pas des entiers
        ({"full_offpeak_weekdays": [2, 2, 3]}, frozenset({2, 3})),
        (None, frozenset()),
        ("22:00-06:00", frozenset()),
        (["22:00-06:00"], frozenset()),
    ],
)
def test_parse_full_offpeak_days(raw: object, expected: frozenset[int]) -> None:
    from src.services.exporters.tariff import parse_full_offpeak_days

    assert parse_full_offpeak_days(raw) == expected


def test_parse_offpeak_ranges_ignores_full_offpeak_weekdays() -> None:
    """La clé full_offpeak_weekdays ne doit pas être lue comme une plage horaire"""
    raw = {"ranges": ["22:00-06:00"], "full_offpeak_weekdays": [2]}
    assert parse_offpeak_ranges(raw) == NIGHT


@pytest.mark.parametrize(("hour", "minute"), [(0, 0), (6, 0), (12, 0), (18, 30), (23, 59)])
def test_is_offpeak_full_day_is_offpeak_all_day(hour: int, minute: int) -> None:
    assert is_offpeak(WEDNESDAY, hour, minute, NIGHT, full_days=WEDNESDAY_FULL) is True


def test_is_offpeak_unchecked_day_follows_ranges() -> None:
    assert is_offpeak(TUESDAY, 12, 0, NIGHT, full_days=WEDNESDAY_FULL) is False
    assert is_offpeak(TUESDAY, 23, 0, NIGHT, full_days=WEDNESDAY_FULL) is True


def test_is_offpeak_empty_full_days_is_unchanged() -> None:
    assert is_offpeak(WEDNESDAY, 12, 0, NIGHT) is False
    assert is_offpeak(WEDNESDAY, 12, 0, NIGHT, full_days=frozenset()) is False


def test_is_offpeak_slot_full_day() -> None:
    from src.services.exporters.tariff import is_offpeak_slot

    assert is_offpeak_slot(WEDNESDAY, "12:00", NIGHT, full_days=WEDNESDAY_FULL) is True
    assert is_offpeak_slot(TUESDAY, "12:00", NIGHT, full_days=WEDNESDAY_FULL) is False
    assert is_offpeak_slot(WEDNESDAY, None, NIGHT, full_days=WEDNESDAY_FULL) is None


def test_offpeak_fraction_full_day() -> None:
    assert offpeak_fraction(WEDNESDAY, 12 * 60, 30, NIGHT, full_days=WEDNESDAY_FULL) == 1.0
    assert offpeak_fraction(WEDNESDAY, 12 * 60, 0, NIGHT, full_days=WEDNESDAY_FULL) == 1.0
    assert offpeak_fraction(TUESDAY, 12 * 60, 30, NIGHT, full_days=WEDNESDAY_FULL) == 0.0


def test_offpeak_slot_fraction_full_day() -> None:
    assert offpeak_slot_fraction(WEDNESDAY, "12:00", NIGHT, full_days=WEDNESDAY_FULL) == 1.0
    assert offpeak_slot_fraction(TUESDAY, "12:00", NIGHT, full_days=WEDNESDAY_FULL) == 0.0


def test_split_hp_hc_wh_full_day_has_no_hp() -> None:
    """Un mercredi entièrement HC : tout en HC, y compris en pleine journée (cas du dashboard à 28,86 kWh)"""
    records = [
        rec(WEDNESDAY, "12:00", 2000),  # 1000 Wh, HP sans le jour coché
        rec(WEDNESDAY, "23:00", 1000),  # 500 Wh, HC dans tous les cas
        rec(TUESDAY, "12:00", 2000),  # 1000 Wh, HP : jour non coché
    ]
    assert split_hp_hc_wh(records, NIGHT, full_days=WEDNESDAY_FULL) == {
        "hp": pytest.approx(1000.0),
        "hc": pytest.approx(1500.0),
    }
    assert split_hp_hc_wh(records, NIGHT) == {"hp": pytest.approx(2000.0), "hc": pytest.approx(500.0)}


def test_summarize_hp_hc_kwh_full_day() -> None:
    today = date(2026, 10, 8)  # jeudi : hier = mercredi 7
    wednesday = date(2026, 10, 7)
    records = [
        rec(wednesday, "12:00", 2000),  # 1,0 kWh : HC car mercredi coché
        rec(wednesday, "18:00", 2000),  # 1,0 kWh : HC car mercredi coché
        rec(date(2026, 10, 6), "12:00", 2000),  # mardi : 1,0 kWh HP
    ]
    summary = summarize_hp_hc_kwh(records, today, NIGHT, full_days=WEDNESDAY_FULL)
    assert summary["yesterday_hp_kwh"] == 0.0
    assert summary["yesterday_hc_kwh"] == 2.0
    assert summary["this_week_hp_kwh"] == 1.0
    assert summary["this_week_hc_kwh"] == 2.0
