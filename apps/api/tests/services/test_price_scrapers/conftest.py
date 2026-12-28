"""Grilles EDF locales pour les tests qui les demandent."""

import asyncio
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from src.services.price_scrapers import edf_scraper
from src.services.price_scrapers.edf_scraper import EDFPriceScraper


@pytest.fixture
def grilles_edf(monkeypatch):
    dossier = Path(__file__).resolve().parents[2] / "fixtures" / "edf_2026"
    grilles = {
        EDFPriceScraper.TARIFF_BLEU_URL: (dossier / "tarif_bleu_2026_08.txt").read_text(encoding="utf-8"),
        EDFPriceScraper.ZEN_WEEKEND_URL: (dossier / "zen_weekend_2026_09.txt").read_text(encoding="utf-8"),
    }

    async def lire(url):
        return SimpleNamespace(status_code=200, content=grilles[url].encode("utf-8"))

    client = AsyncMock()
    client.__aenter__.return_value.get.side_effect = lire
    monkeypatch.setattr(edf_scraper, "httpx", SimpleNamespace(AsyncClient=MagicMock(return_value=client)))

    @contextmanager
    def ouvrir_pdf(contenu):
        page = SimpleNamespace(extract_text=lambda: contenu.getvalue().decode("utf-8"))
        yield SimpleNamespace(pages=[page])

    # Le lecteur PDF simulé doit rester dans le processus du test.
    monkeypatch.setattr(edf_scraper, "run_sync_in_thread", asyncio.to_thread)
    monkeypatch.setattr(edf_scraper.pdfplumber, "open", ouvrir_pdf)
    return grilles
