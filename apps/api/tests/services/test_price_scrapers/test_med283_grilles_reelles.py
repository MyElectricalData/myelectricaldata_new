"""Lecture des grilles publiques conservées avec leurs prix de référence."""

from decimal import Decimal

import httpx
import pytest

from src.services.offer_grids import paris_day
from src.services.price_update_service import PriceUpdateService
from tests.grilles_pdf import CATALOGUE, fabriquer_pdf, grille_pdf, relever_positions

DOCUMENTS = CATALOGUE["documents"]
FOURNISSEURS = list(dict.fromkeys(doc["provider"] for doc in DOCUMENTS))


MILLIONIEME = Decimal("0.000001")  # Précision des documents ; efface le bruit de « centimes / 100 » en flottant


def exact(valeur):
    return None if valeur is None else Decimal(str(valeur)).quantize(MILLIONIEME)


def documents_de(nom):
    return [doc for doc in DOCUMENTS if doc["provider"] == nom]


def prix_attendus(doc):
    return {
        (nom, option, int(puissance)): tuple(map(exact, tarifs))
        for nom, options in doc["offers"].items()
        for option, puissances in options.items()
        for puissance, tarifs in puissances.items()
    }


def prix_lus(offres):
    resultat = {}
    for offre in offres:
        cle = offre.name, offre.offer_type, offre.power_kva
        assert cle not in resultat, f"Offre en double : {cle}"
        assert offre.offer_type in CATALOGUE["fields"], f"Option inconnue : {cle}"
        resultat[cle] = tuple(exact(getattr(offre, champ)) for champ in CATALOGUE["fields"][offre.offer_type])
    return resultat


def verifier_offres(offres, documents):
    sources = {cle: doc for doc in documents for cle in prix_attendus(doc)}
    assert prix_lus(offres) == {cle: prix for doc in documents for cle, prix in prix_attendus(doc).items()}
    for offre in offres:
        doc = sources[offre.name, offre.offer_type, offre.power_kva]
        assert offre.offer_url == doc["url"]
        assert paris_day(offre.valid_from).isoformat() == doc["grid_date"]


@pytest.fixture
def site(monkeypatch):
    def installer():
        from src.services.price_scrapers import safe_download

        reponses = {doc["url"]: (200, grille_pdf(doc["file"])) for doc in DOCUMENTS}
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


@pytest.mark.parametrize("nom", FOURNISSEURS)
async def test_grilles_par_defaut(site, nom):
    site()
    documents = documents_de(nom)
    scraper = PriceUpdateService.SCRAPERS[nom]()
    verifier_offres(await scraper.scrape(), documents)
    assert scraper.failure_reason is None
    attendus = [texte for doc in documents for texte in doc["unread"]]
    assert isinstance(scraper.unread, list) and all(isinstance(t, str) for t in scraper.unread)
    if attendus:
        for texte in attendus:
            assert any(texte in t for t in scraper.unread), (texte, scraper.unread)
    else:
        assert scraper.unread == []


@pytest.mark.parametrize("nom", [nom for nom in FOURNISSEURS if len(documents_de(nom)) > 1])
async def test_ordre_inverse(site, nom):
    site()
    documents = documents_de(nom)
    scraper = PriceUpdateService.SCRAPERS[nom](scraper_urls=[doc["url"] for doc in reversed(documents)])
    verifier_offres(await scraper.scrape(), documents)


@pytest.mark.parametrize(
    "absent",
    [doc for doc in DOCUMENTS if doc["provider"] != "ALPIQ" and doc["file"] != "edf_tarif_bleu.pdf"],
    ids=lambda doc: doc["file"],
)
async def test_document_indisponible_puis_retabli(site, absent):
    reponses, _ = site()
    url = absent["url"]
    initiale = reponses[url]
    reponses[url] = (503, b"")
    documents = documents_de(absent["provider"])
    scraper = PriceUpdateService.SCRAPERS[absent["provider"]]()
    verifier_offres(await scraper.scrape(), [doc for doc in documents if doc != absent])
    assert any("503" in t for t in scraper.unread), scraper.unread
    reponses[url] = initiale
    verifier_offres(await scraper.scrape(), documents)
    assert scraper.unread == []


@pytest.mark.parametrize("nom", FOURNISSEURS)
async def test_tous_introuvables(site, nom):
    reponses, _ = site()
    reponses.clear()
    scraper = PriceUpdateService.SCRAPERS[nom]()
    assert await scraper.scrape() == []
    assert "404" in (scraper.failure_reason or "")


@pytest.mark.parametrize("nom", FOURNISSEURS)
def test_aucun_repli(nom):
    classe = PriceUpdateService.SCRAPERS[nom]
    instance = classe()
    for objet, attributs in [
        (classe, ("FALLBACK_PRICES", "_get_fallback_offers")),
        (instance, ("used_fallback", "fallback_reason")),
    ]:
        for attribut in attributs:
            assert not hasattr(objet, attribut), f"{classe.__name__}.{attribut}"


async def test_alpiq_respecte_robots(site):
    _, demandes = site()
    await PriceUpdateService.SCRAPERS["ALPIQ"]().scrape()
    assert documents_de("ALPIQ")[0]["url"] in demandes
    assert all("PRIX_STABLE" not in url for url in demandes), demandes


@pytest.mark.parametrize("nom", [nom for nom in FOURNISSEURS if len(documents_de(nom)) > 1])
async def test_meme_grille_a_deux_adresses(site, nom):
    """Le site sert deux fois la même grille : celle qui manque est nommée, jamais donnée pour retirée de la vente."""
    reponses, _ = site()
    premier, double, *autres = documents_de(nom)
    reponses[double["url"]] = reponses[premier["url"]]
    scraper = PriceUpdateService.SCRAPERS[nom]()
    verifier_offres(await scraper.scrape(), [premier, *autres])
    assert len(scraper.unread) == 1 and "même grille" in scraper.unread[0], scraper.unread


@pytest.mark.parametrize("doc", DOCUMENTS, ids=lambda doc: doc["file"])
def test_positions_relevees_a_l_identique(doc):
    """Le relevé des positions et la fabrication du PDF se répondent : rien n'est perdu entre les deux."""
    contenu = grille_pdf(doc["file"])
    assert fabriquer_pdf(relever_positions(contenu)) == contenu
