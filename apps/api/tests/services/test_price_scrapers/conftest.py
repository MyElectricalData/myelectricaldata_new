"""Grilles EDF locales pour les tests qui les demandent."""

from pathlib import Path

import httpx
import pytest

from tests.grilles_pdf import CATALOGUE, grille_pdf, pages_pdf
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
        if url not in grilles:
            raise safe_download.DocumentIndisponibleError("HTTP 404")
        return grilles[url].encode("utf-8")

    async def lire(_fonction, contenu):
        return [contenu.decode("utf-8").splitlines()]

    monkeypatch.setattr(safe_download, "download", telecharger)
    monkeypatch.setattr(base, "run_sync_in_process", lire)
    return grilles


@pytest.fixture
def site(monkeypatch):
    def installer(pool=False):
        async def lire(fonction, contenu):
            return pages_pdf(fonction, contenu)

        if not pool:
            monkeypatch.setattr(base, "run_sync_in_process", lire)

        reponses = {doc["url"]: (200, grille_pdf(doc["file"])) for doc in CATALOGUE["documents"]}
        demandes = []

        async def resoudre(host, port):
            return ["93.184.215.14"]

        async def hors_mock(transport, requete):
            pytest.fail(f"Requête hors du site simulé : {requete.url.host}")

        def servir(requete):
            url = str(requete.url.copy_with(host=requete.headers["Host"]))
            demandes.append(url)
            statut, contenu = reponses.get(url, (404, b""))
            return httpx.Response(statut, content=contenu, headers={"Content-Type": "application/pdf"})

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", hors_mock)
        monkeypatch.setattr(safe_download, "resolve", resoudre)
        monkeypatch.setattr(
            safe_download, "new_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(servir))
        )
        return reponses, demandes

    return installer
