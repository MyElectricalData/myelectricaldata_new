"""Tests des prix saisonniers de l'option EDF Zen Flex."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from src.services.price_scrapers import edf_scraper
from src.services.price_scrapers.edf_scraper import EDFPriceScraper


@pytest.mark.parametrize(
    ("power_kva", "hc_eco", "hp_eco", "hc_sobriete", "hp_sobriete"),
    [
        (6, 0.1595, 0.2142, 0.2142, 0.7467),
        (9, 0.1605, 0.2152, 0.2162, 0.7567),
    ],
)
def test_zen_flex_pdf_assigne_eco_a_ete_et_sobriete_a_hiver(
    monkeypatch, power_kva, hc_eco, hp_eco, hc_sobriete, hp_sobriete
):
    texte = (
        "6 15,74 15,95 21,42 21,42 74,67\n"
        "9 19,80 16,05 21,52 21,62 75,67"
    )
    page = SimpleNamespace(extract_text=lambda: texte)

    @contextmanager
    def faux_pdf(_contenu):
        yield SimpleNamespace(pages=[page])

    monkeypatch.setattr(edf_scraper.pdfplumber, "open", faux_pdf)
    offres = EDFPriceScraper()._parse_zen_weekend_pdf(b"faux PDF")
    offre = next(
        o for o in offres if o.name == "Zen Week-End - Option Flex" and o.power_kva == power_kva
    )

    assert offre.hc_price_summer == pytest.approx(hc_eco)
    assert offre.hp_price_summer == pytest.approx(hp_eco)
    assert offre.hc_price_winter == pytest.approx(hc_sobriete)
    assert offre.hp_price_winter == pytest.approx(hp_sobriete)
    assert offre.hp_price_winter > offre.hp_price_summer
    # Même type que les offres de la base : le rafraîchissement les met à jour au lieu d'en créer d'autres
    assert offre.offer_type == "SEASONAL"
