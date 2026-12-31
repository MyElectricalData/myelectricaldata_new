"""MED-322, part des heures normales EJP sur les mêmes créneaux que le front."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from src.services.exporters.ejp_rule import ejp_offpeak_ranges
from src.services.exporters.tariff import offpeak_fraction

CAS = json.loads((Path(__file__).parents[1] / "fixtures" / "ejp_rule.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("cas", CAS, ids=[cas["name"] for cas in CAS])
def test_part_normale_ejp(cas: dict[str, Any]) -> None:
    jour = date.fromisoformat(cas["day"])
    calendrier = {date.fromisoformat(j): pointe for j, pointe in cas["calendar"].items()}
    plages = ejp_offpeak_ranges(jour, calendrier)
    if cas["normal_share"] is None:
        assert plages is None
        return

    assert plages is not None
    debut = cas["hour"] * 60 + cas["minute"]
    assert offpeak_fraction(jour, debut, cas["duration"], plages) == pytest.approx(cas["normal_share"])
