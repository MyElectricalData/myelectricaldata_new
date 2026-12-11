"""MED-190 : classement selon la fin exclusive des mesures."""

from datetime import UTC, date, datetime

import pytest

from src.config.settings import Settings
from src.services import enedis_quota


def test_reglages_par_defaut():
    """La réserve récente et sa fenêtre ont les valeurs attendues."""
    assert Settings.model_fields["ENEDIS_RECENT_DAYS"].default == 3
    assert Settings.model_fields["ENEDIS_RECENT_HOURLY_RESERVE"].default == 300


@pytest.mark.parametrize("params,classe", [
    ({"dateFin": "2026-12-11"}, "recent"),
    ({"dateFin": "2026-12-09"}, "recent"),
    ({"dateFin": "2026-12-08"}, "history"),
    ({"dateFin": "2025-12-01"}, "history"),
    ({"end": "2026-12-10T00:00:00Z"}, "recent"),
    ({"dateFin": "2025-12-01", "end": "2026-12-11"}, "history"),
    (None, "recent"), ({"pointId": "1"}, "recent"), ({"dateFin": "illisible"}, "recent"),
])
def test_classe_selon_fin_exclusive(monkeypatch, params, classe):
    """La date de fin exclusive détermine la classe, avec repli prudent."""
    monkeypatch.setitem(enedis_quota.settings.__dict__, "ENEDIS_RECENT_DAYS", 3)
    assert enedis_quota.call_class(params, today=date(2026, 12, 11)) == classe


@pytest.mark.parametrize("jours", [0, -1])
def test_fenetre_desactivee_classe_tout_en_recent(monkeypatch, jours):
    """Une fenêtre non positive désactive la distinction historique."""
    monkeypatch.setitem(enedis_quota.settings.__dict__, "ENEDIS_RECENT_DAYS", jours)
    assert enedis_quota.call_class({"end": "2020-01-01"}, today=date(2026, 12, 11)) == "recent"


def test_date_du_jour_calculee_a_paris(monkeypatch):
    """À 23 h 30 UTC en décembre, le jour parisien est déjà le lendemain."""
    monkeypatch.setitem(enedis_quota.settings.__dict__, "ENEDIS_RECENT_DAYS", 3)
    monkeypatch.setattr(enedis_quota, "now", lambda: datetime(2026, 12, 10, 23, 30, tzinfo=UTC))
    assert enedis_quota.call_class({"dateFin": "2026-12-08"}) == "history"
