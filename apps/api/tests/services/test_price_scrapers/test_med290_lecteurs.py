"""Lecture indépendante des documents et reconnaissance de leurs tableaux."""

import re
from collections import Counter

import pytest

from src.services.price_scrapers.base import GrilleInattendueError, document_name
from src.services.price_scrapers.edf_scraper import EDFPriceScraper
from src.services.price_update_service import PriceUpdateService
from tests.grilles_pdf import CATALOGUE, grille_pdf

from .test_med283_grilles_reelles import DOCUMENTS, FOURNISSEURS, documents_de, prix_attendus, prix_lus, verifier_offres
from .test_med283_lecture_refusee import lire

PAR_FICHIER = {doc["file"]: doc for doc in DOCUMENTS}
BLEU = EDFPriceScraper.TARIFF_BLEU_URL
WEEK_END = EDFPriceScraper.ZEN_WEEKEND_URL
LIGNE_36 = "36 53,88 21,42 15,89"


@pytest.mark.parametrize("nom", FOURNISSEURS)
def test_adresses_par_defaut(nom):
    assert Counter(PriceUpdateService.SCRAPERS[nom].DEFAULT_URLS) == Counter(d["url"] for d in documents_de(nom))


@pytest.mark.parametrize("nom", FOURNISSEURS)
async def test_puissances_non_lues(site, nom):
    site()
    documents = documents_de(nom)
    scraper = PriceUpdateService.SCRAPERS[nom](scraper_urls=[doc["url"] for doc in documents])
    assert await scraper.scrape()
    assert getattr(scraper, "unread_powers", None) == {
        tuple(cle) for doc in documents for cle in doc.get("unread_powers", [])
    }


def grille_reconnue(fichier):
    """Le refus doit venir de l'altération apportée à un tableau lisible."""
    doc = PAR_FICHIER[fichier]
    classe, pages = lire(doc)
    try:
        assert classe().parse_document(pages)
    except GrilleInattendueError as erreur:
        pytest.fail(f"{fichier} refusé avant altération : {erreur}")
    return classe, pages


@pytest.mark.parametrize("refus", CATALOGUE["refused"], ids=lambda d: d["file"])
def test_document_refuse_par_le_lecteur(refus):
    grille_reconnue("edf_zen_fixe.pdf")
    classe, pages = lire(refus)
    with pytest.raises(GrilleInattendueError):
        classe().parse_document(pages)


async def test_zen_fixe_remplacee_par_grille_trois_ans(site):
    reponses, _ = site()
    documents = documents_de("EDF")
    doc = PAR_FICHIER["edf_zen_fixe.pdf"]
    url = doc["url"]
    refus, = CATALOGUE["refused"]
    reponses[url] = (200, grille_pdf(refus["file"]))
    scraper = EDFPriceScraper(scraper_urls=[d["url"] for d in documents])
    verifier_offres(await scraper.scrape(), [d for d in documents if d != doc])
    assert scraper.failure_reason is None
    assert len(scraper.unread) == 1
    assert re.fullmatch(rf"Document {re.escape(document_name(url))} refusé : .+", scraper.unread[0])
    assert scraper.unread_powers == set()


def remplacer(texte, avant, apres):
    assert avant in texte
    return texte.replace(avant, apres)


@pytest.mark.parametrize("incomplete", [False, True], ids=["complete", "sans-36-kVA"])
async def test_prix_incoherents_isoles(grilles_edf, incomplete):
    texte = remplacer(grilles_edf[BLEU], "3 12,13 20,01", "3 12,13 999,99")
    grilles_edf[BLEU] = remplacer(texte, LIGNE_36, "") if incomplete else texte
    scraper = EDFPriceScraper(scraper_urls=[BLEU, WEEK_END])
    verifier_offres(await scraper.scrape(), [PAR_FICHIER["edf_zen_week_end.pdf"]])
    assert scraper.failure_reason is None
    assert len(scraper.unread) == 1
    assert scraper.unread[0].startswith(f"Document {document_name(BLEU)} refusé : ")
    assert "incohérents" in scraper.unread[0]
    assert getattr(scraper, "unread_powers", None) == set()


async def test_double_incomplet(grilles_edf):
    grilles_edf[WEEK_END] = remplacer(grilles_edf[BLEU], LIGNE_36, "")
    scraper = EDFPriceScraper(scraper_urls=[BLEU, WEEK_END])
    verifier_offres(await scraper.scrape(), [PAR_FICHIER["edf_tarif_bleu.pdf"]])
    assert len(scraper.unread) == 1
    assert document_name(WEEK_END) in scraper.unread[0] and "même grille" in scraper.unread[0]
    assert getattr(scraper, "unread_powers", None) == set()


async def test_tous_refuses_puis_retablis(grilles_edf):
    origines = grilles_edf.copy()
    grilles_edf[BLEU] = remplacer(origines[BLEU], "3 12,13 20,01", "3 12,13 999,99")
    grilles_edf[WEEK_END] = remplacer(origines[WEEK_END], "Jour Éco Jour Éco", "Jour A Jour A")
    scraper = EDFPriceScraper(scraper_urls=[BLEU, WEEK_END])
    assert await scraper.scrape() == []
    for url, raison in [(BLEU, "incohérents"), (WEEK_END, "intitulés")]:
        motif = rf"{re.escape(document_name(url))}[^|]*{raison}"
        assert re.search(motif, scraper.failure_reason or "")
    grilles_edf.update(origines)
    grilles_edf[BLEU] = remplacer(origines[BLEU], LIGNE_36, "")
    assert await scraper.scrape()
    assert scraper.failure_reason is None
    assert scraper.unread_powers == {("Tarif Bleu", "HC_HP", 36)}
    grilles_edf.update(origines)
    verifier_offres(await scraper.scrape(), [PAR_FICHIER["edf_tarif_bleu.pdf"], PAR_FICHIER["edf_zen_week_end.pdf"]])
    assert scraper.failure_reason is None
    assert scraper.unread == []
    assert scraper.unread_powers == set()


@pytest.mark.parametrize(("avant", "apres"), [
    ("6 15,86 22,59 16,91 16,91", "6 15,86 22,59 16,91 16,90"),
    ("6 15,86 23,14 17,31 17,31 17,31 17,31 17,31", "6 15,86 23,14 17,31 17,31 17,31 17,31 17,30"),
], ids=["base", "heures-creuses"])
def test_jour_choisi_distinct(avant, apres):
    classe, pages = grille_reconnue("edf_zen_week_end_plus.pdf")
    assert avant in pages[0]
    pages[0][pages[0].index(avant)] = apres
    with pytest.raises(GrilleInattendueError):
        classe().parse_document(pages)


def rang(lignes, fin):
    """Rang de la seule ligne finissant ainsi : le texte vertical de la marge peut la précéder."""
    rangs = [i for i, ligne in enumerate(lignes) if re.fullmatch(rf"(?:\D+ )?{re.escape(fin)}", ligne)]
    assert len(rangs) == 1, (fin, rangs)
    return rangs[0]


def test_prix_fusionne_deplace():
    classe, pages = grille_reconnue("edf_zen_fixe.pdf")
    lignes = pages[0]
    origine, destination = rang(lignes, "18 31,14 20,65 18 31,14"), rang(lignes, "24 39,14 24 39,14")
    lignes[origine], lignes[destination] = "18 31,14 18 31,14", "24 39,14 20,65 24 39,14"
    with pytest.raises(GrilleInattendueError):
        classe().parse_document(pages)


@pytest.mark.parametrize("prix", ["20,82", "22,31 16,50"])
def test_prix_fusionne_perdu(prix):
    """Sans lui, l'autre prix du tableau vaudrait à tort pour toutes les puissances."""
    classe, pages = grille_reconnue("edf_zen_fixe.pdf")
    del pages[0][rang(pages[0], prix)]
    with pytest.raises(GrilleInattendueError):
        classe().parse_document(pages)


def test_access_sans_entetes():
    classe, pages = grille_reconnue("totalenergies_access.pdf")
    pages[0] = remplacer("\n".join(pages[0]), "Offre Access", "Offre").splitlines()
    with pytest.raises(GrilleInattendueError):
        classe().parse_document(pages)


def test_heures_eco_base_distincte_du_tarif_reglemente():
    """En Base, rien ne dit laquelle des deux colonnes est l'offre : à prix différents, la grille est refusée."""
    classe, pages = grille_reconnue("totalenergies_heures_eco.pdf")
    avant = "3 kVA 9,22 12,13 0,1361 0,2001 0,1361 0,2001"
    pages[0] = remplacer("\n".join(pages[0]), avant, "3 kVA 9,22 12,13 0,1261 0,1881 0,1361 0,2001").splitlines()
    with pytest.raises(GrilleInattendueError, match="tarif réglementé"):
        classe().parse_document(pages)


@pytest.mark.parametrize("deux", [False, True], ids=["aucune", "deux"])
@pytest.mark.parametrize("fichier", ["alterna_francaise.pdf", "alterna_indexee.pdf"])
def test_alterna_nature_ambigue(fichier, deux):
    classe, pages = grille_reconnue(fichier)
    fixe = "Offre à prix fixe selon la typologie des offres définie par la CRE"
    indexee = "Offre indexée sur le TRV-E selon la typologie des offres définie par la CRE"
    ligne = fixe if fichier == "alterna_francaise.pdf" else indexee
    assert ligne in pages[1]
    i = pages[1].index(ligne)
    pages[1][i : i + 1] = [fixe, indexee] if deux else []
    with pytest.raises(GrilleInattendueError):
        classe().parse_document(pages)


def test_sept_kva_totalenergies():
    doc = PAR_FICHIER["totalenergies_essentielle.pdf"]
    classe, pages = lire(doc)
    offres = classe().parse_document(pages)
    attendus = {k: v for k, v in prix_attendus(doc).items() if k[2] == 7}
    assert prix_lus([o for o in offres if o.power_kva == 7]) == attendus


def test_sept_kva_edf():
    classe, pages = lire(PAR_FICHIER["edf_tarif_bleu.pdf"])
    pages[0] = remplacer("\n".join(pages[0]), LIGNE_36, "7 53,88 21,42 15,89").splitlines()
    with pytest.raises(GrilleInattendueError):
        classe().parse_document(pages)
