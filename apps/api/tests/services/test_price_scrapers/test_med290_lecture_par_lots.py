"""Documents lus deux à la fois (MED-290) : plus vite, avec le même résultat que l'un après l'autre."""

import asyncio

import pytest

from src.services.price_scrapers import base
from src.services.price_scrapers.edf_scraper import EDFPriceScraper
from tests.grilles_pdf import pages_pdf

from .test_med283_grilles_reelles import documents_de

URLS = [doc["url"] for doc in documents_de("EDF")]


@pytest.fixture
def lectures(site, monkeypatch):
    """Site simulé dont chaque lecture dure le temps voulu ; relève les lectures en cours et leur ordre de fin."""
    reponses, _ = site()
    suivi = {"reponses": reponses, "en_cours": 0, "maximum": 0, "finies": [], "attentes": {}}

    async def lire(fonction, contenu):
        suivi["en_cours"] += 1
        suivi["maximum"] = max(suivi["maximum"], suivi["en_cours"])
        try:
            await asyncio.sleep(suivi["attentes"].get(contenu, 0.001))
            return pages_pdf(fonction, contenu)
        finally:
            suivi["en_cours"] -= 1
            suivi["finies"].append(contenu)

    monkeypatch.setattr(base, "run_sync_in_process", lire)
    return suivi


async def test_deux_documents_a_la_fois_au_plus(lectures):
    assert await EDFPriceScraper(scraper_urls=URLS).scrape()
    assert len(lectures["finies"]) == len(URLS) > 2
    assert lectures["maximum"] == base.PARALLEL_DOCUMENTS == 2


async def test_ordre_inchange_si_le_premier_document_est_le_plus_lent(lectures):
    reponses = lectures["reponses"]
    reponses[URLS[1]] = (404, b"")
    reponses[URLS[3]] = (200, b"<html>Maintenance</html>")

    async def lecture():
        scraper = EDFPriceScraper(scraper_urls=URLS)
        offres = [offre.to_dict(for_json=True) for offre in await scraper.scrape()]
        for offre in offres:
            offre.pop("price_updated_at")  # Heure de l'appel
        return offres, scraper.unread, scraper.unread_powers

    attendu = await lecture()
    premier = reponses[URLS[0]][1]
    lectures["attentes"][premier] = 0.1
    lectures["finies"].clear()
    assert await lecture() == attendu
    assert lectures["finies"][-1] == premier

    offres, non_lus, _ = attendu
    lues = list(dict.fromkeys(offre["offer_url"] for offre in offres))
    assert lues == [url for rang, url in enumerate(URLS) if rang not in (1, 3)]
    assert [base.document_name(URLS[1]) in non_lus[0], base.document_name(URLS[3]) in non_lus[1]] == [True, True]


async def test_meme_grille_a_deux_adresses_la_premiere_gagne(lectures):
    """La seconde copie, finie avant la première, reste celle qui est nommée non lue."""
    reponses = lectures["reponses"]
    copie = "https://particulier.edf.fr/copie.pdf"
    contenu = reponses[URLS[0]][1]
    reponses[copie] = (200, contenu + b"\n")  # Même grille, autre contenu : seule la première est ralentie
    lectures["attentes"][contenu] = 0.1
    scraper = EDFPriceScraper(scraper_urls=[URLS[0], copie])
    offres = await scraper.scrape()
    assert lectures["finies"] == [contenu + b"\n", contenu]
    assert {offre.offer_url for offre in offres} == {URLS[0]}
    assert any("copie.pdf" in raison and "même grille" in raison for raison in scraper.unread)


async def test_erreur_imprevue_fait_echouer_la_lecture(lectures, monkeypatch):
    """Une panne qui ne vient pas d'un document (processus de lecture mort) ne passe pas pour une grille refusée."""

    async def panne(_fonction, _contenu):
        raise RuntimeError("processus mort")

    monkeypatch.setattr(base, "run_sync_in_process", panne)
    scraper = EDFPriceScraper(scraper_urls=URLS)
    assert await scraper.scrape() == []
    assert scraper.failure_reason == "erreur inattendue pendant la lecture"
