"""Contrat des fenêtres d'analyse, indépendamment de la date système."""

import importlib
import importlib.util
from datetime import date

import pytest


def period_module():
    name = "src.services.exporters.analysis_period"
    assert importlib.util.find_spec(name) is not None, "module analysis_period absent"
    return importlib.import_module(name)


@pytest.mark.parametrize(
    "period,today,expected",
    [
        (None, date(2026, 12, 4), (date(2026, 1, 1), date(2026, 12, 3))),
        ({"preset": "calendar", "custom_date": None}, date(2026, 1, 1), (date(2026, 1, 1), date(2025, 12, 31))),
        ({"preset": "tempo", "custom_date": None}, date(2026, 8, 31), (date(2025, 9, 1), date(2026, 8, 30))),
        ({"preset": "tempo", "custom_date": None}, date(2026, 9, 1), (date(2026, 9, 1), date(2026, 8, 31))),
        ({"preset": "custom", "custom_date": {"day": 13, "month": 10}}, date(2026, 12, 4), (date(2026, 10, 13), date(2026, 12, 3))),
        ({"preset": "custom", "custom_date": {"day": 13, "month": 10}}, date(2026, 10, 5), (date(2025, 10, 13), date(2026, 10, 4))),
        ({"preset": "custom", "custom_date": {"day": 31, "month": 9}}, date(2026, 10, 1), (date(2026, 9, 30), date(2026, 9, 30))),
        ({"preset": "custom", "custom_date": {"day": 30, "month": 2}}, date(2028, 3, 1), (date(2028, 2, 28), date(2028, 2, 29))),
        ({"preset": "custom", "custom_date": None}, date(2028, 2, 29), (date(2027, 2, 28), date(2028, 2, 28))),
        ({"preset": "rolling", "custom_date": None}, date(2028, 2, 29), (date(2027, 2, 28), date(2028, 2, 28))),
    ],
    ids=["null", "calendar-first-january", "tempo-before", "tempo-boundary", "custom-after", "custom-before", "custom-september", "custom-february", "custom-missing", "rolling-leap"],
)
def test_analysis_year_window(period, today, expected):
    assert period_module().analysis_year_window(period, today) == expected


@pytest.mark.parametrize("start,end,expected", [
    (date(2026, 10, 13), date(2026, 12, 3), (date(2025, 10, 13), date(2025, 12, 3))),
    (date(2028, 2, 29), date(2028, 2, 29), (date(2027, 2, 28), date(2027, 2, 28))),
], ids=["custom", "leap"])
def test_analysis_previous_window(start, end, expected):
    assert period_module().analysis_previous_window(start, end) == expected
