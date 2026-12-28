"""Grilles EDF locales pour les tests qui les demandent."""

from pathlib import Path

import pytest
from src.services.price_scrapers import base, safe_download
from src.services.price_scrapers.edf_scraper import EDFPriceScraper


@pytest.fixture
def grilles_edf(monkeypatch):
    """Texte de chaque document, modifiable par le test : une seule page, une ligne de texte par ligne."""
    dossier = Path(__file__).resolve().parents[2] / "fixtures" / "edf_2026"
    grilles = {
        EDFPriceScraper.TARIFF_BLEU_URL: (dossier / "tarif_bleu_2026_08.txt").read_text(encoding="utf-8"),
        EDFPriceScraper.ZEN_WEEKEND_URL: (dossier / "zen_weekend_2026_09.txt").read_text(encoding="utf-8"),
    }

    async def telecharger(url):
        return grilles[url].encode("utf-8")

    async def lire(_fonction, contenu):
        return [contenu.decode("utf-8").splitlines()]

    monkeypatch.setattr(safe_download, "download", telecharger)
    monkeypatch.setattr(base, "run_sync_in_process", lire)
    return grilles
