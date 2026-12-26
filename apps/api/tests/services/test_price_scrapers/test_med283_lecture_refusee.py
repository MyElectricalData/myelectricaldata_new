"""Résistance de la lecture aux grilles altérées ou étrangères."""

import re
from datetime import date
from decimal import Decimal

import pytest

from src.services.offer_grids import PRICE_FIELDS, paris_day
from src.services.price_update_service import PriceUpdateService
from tests.grilles_pdf import grille_pdf

from .test_med283_grilles_reelles import (
    DOCUMENTS,
    FOURNISSEURS,
    documents_de,
    prix_attendus,
    prix_lus,
)

PAR_DOCUMENT = pytest.mark.parametrize("doc", DOCUMENTS, ids=lambda doc: doc["file"])
DECIMAL = re.compile(r"\d+,\d+")
NOMBRE = re.compile(r"\d+(?:,\d+)?")
REECRITURES = {
    "edf_tarif_bleu.pdf": (r"1\s*(?:[eᵉ]\s*[rʳ])?\s*a[oô][uû]t\s+2026", "1er février 2027", "2027-02-01"),
    "edf_zen_week_end.pdf": (r"15\s+septembre\s+2026", "1er août 2027", "2027-08-01"),
    "alpiq_serenite.pdf": (r"01/11/2026", "01/02/2027", "2027-02-01"),
    "totalenergies_verte_fixe.pdf": (r"18\s+déc\.?\s+2026", "3 févr. 2027", "2027-02-03"),
}


def lire(doc):
    classe = PriceUpdateService.SCRAPERS[doc["provider"]]
    pages = classe.read_document(grille_pdf(doc["file"]))
    return classe, pages


def page_ttc(doc):
    return 1 if doc["provider"] == "Alterna" else 0


def mutations(lignes):
    for i, ligne in enumerate(lignes):
        if len(DECIMAL.findall(ligne)) < 2:
            continue
        yield i, "ligne entière", lignes[:i] + lignes[i + 1 :]
        for jeton in NOMBRE.finditer(ligne):
            reste = ligne[: jeton.start()] + ligne[jeton.end() :]
            yield i, f"{jeton[0]} en colonne {jeton.start() + 1}", [*lignes[:i], reste, *lignes[i + 1 :]]


@PAR_DOCUMENT
def test_perte_de_ligne_ou_de_jeton(doc):
    classe, pages = lire(doc)
    from src.services.price_scrapers.base import GrilleInattendueError

    attendus = prix_attendus(doc)
    page = page_ttc(doc)
    erreurs = []
    nombre = 0
    for i, description, lignes in mutations(pages[page]):
        nombre += 1
        scraper = classe()
        copie = [p.copy() for p in pages]
        copie[page] = lignes.copy()
        try:
            offres = scraper.parse_document(copie)
        except GrilleInattendueError:
            continue
        try:
            for offre in offres:
                assert offre.valid_from is not None, (offre.name, offre.power_kva)
                assert paris_day(offre.valid_from).isoformat() == doc["grid_date"]
            lus = prix_lus(offres)
            for cle, valeurs in lus.items():
                assert valeurs == attendus.get(cle), (cle, valeurs, attendus.get(cle))
            for nom, option, kva in attendus.keys() - lus.keys():
                assert any(re.search(rf"(?<!\d){kva} kVA\b", t) for t in scraper.unread), (nom, option, kva)
        except AssertionError as erreur:
            erreurs.append(f"Ligne {i + 1}, suppression de {description} : {erreur}")
            if len(erreurs) == 3:
                break
    assert nombre, "Aucune ligne tarifaire mise à l'épreuve"
    assert not erreurs, "\n".join(erreurs)


@PAR_DOCUMENT
def test_note_sans_effet(doc):
    classe, pages = lire(doc)
    lignes = pages[page_ttc(doc)]
    motif = r"mon\s*logement" if doc["provider"] == "TotalEnergies" else r"notre\s*avenir"
    index = next(i for i, ligne in enumerate(lignes) if re.search(motif, ligne, re.I))
    del lignes[index]
    assert prix_lus(classe().parse_document(pages)) == prix_attendus(doc)


def modifier_date(doc, remplacement=None):
    classe, pages = lire(doc)
    fichier = doc["file"]
    if fichier in REECRITURES:
        motif = REECRITURES[fichier][0]
    elif fichier == "totalenergies_essentielle.pdf":
        motif = r"1\s+déc\.?\s+2026"
    else:
        motif = date.fromisoformat(doc["grid_date"]).strftime("%d/%m/%Y")
    page = page_ttc(doc)
    regex = re.compile(motif, re.I)
    assert any(regex.search(ligne) for ligne in pages[page]), f"Date introuvable dans {fichier}"
    if remplacement is None:
        pages[page] = [ligne for ligne in pages[page] if not regex.search(ligne)]
    else:
        pages[page] = [regex.sub(remplacement, ligne) for ligne in pages[page]]
    return classe(), pages


@PAR_DOCUMENT
def test_date_absente(doc):
    scraper, pages = modifier_date(doc)
    from src.services.price_scrapers.base import GrilleInattendueError

    with pytest.raises(GrilleInattendueError, match="(?i)date"):
        scraper.parse_document(pages)


@pytest.mark.parametrize("doc", [d for d in DOCUMENTS if d["file"] in REECRITURES], ids=lambda doc: doc["file"])
def test_date_reecrite(doc):
    _, texte, jour = REECRITURES[doc["file"]]
    scraper, pages = modifier_date(doc, texte)
    offres = scraper.parse_document(pages)
    assert prix_lus(offres) == prix_attendus(doc)
    assert {paris_day(o.valid_from).isoformat() for o in offres} == {jour}


def test_date_impossible():
    scraper, pages = modifier_date(documents_de("ALPIQ")[0], "31/02/2027")
    from src.services.price_scrapers.base import GrilleInattendueError

    with pytest.raises(GrilleInattendueError):
        scraper.parse_document(pages)


@pytest.mark.parametrize("doc", documents_de("Alterna"), ids=lambda doc: doc["file"])
def test_alterna_ht_seule(doc):
    classe, pages = lire(doc)
    from src.services.price_scrapers.base import GrilleInattendueError

    with pytest.raises(GrilleInattendueError):
        classe().parse_document(pages[:1])


@pytest.mark.parametrize("nom", FOURNISSEURS)
def test_document_etranger(nom):
    doc = next(d for d in DOCUMENTS if d["provider"] != nom)
    _, pages = lire(doc)
    from src.services.price_scrapers.base import GrilleInattendueError

    with pytest.raises(GrilleInattendueError):
        PriceUpdateService.SCRAPERS[nom]().parse_document(pages)


def test_alpiq_prix_barres_et_puissance_illisible():
    classe, pages = lire(documents_de("ALPIQ")[0])
    scraper = classe()
    offres = scraper.parse_document(pages)
    assert offres
    assert any(re.search(r"(?<!\d)36 kVA\b", t) for t in scraper.unread)
    assert all(o.power_kva != 36 for o in offres)
    prix = {Decimal(str(getattr(o, champ))) for o in offres for champ in PRICE_FIELDS if getattr(o, champ) is not None}
    assert prix.isdisjoint({Decimal("0.200064"), Decimal("0.198504")})


@pytest.mark.parametrize("doc", documents_de("ALPIQ") + documents_de("Mint Énergie"), ids=lambda doc: doc["file"])
@pytest.mark.parametrize("ligne", ["40 kVA 10,00 12,00 (1)", "0,1500 0,1800 (1) kVA 0,1500"])
def test_ligne_de_prix_inconnue(doc, ligne):
    """Une ligne de prix en trop est refusée, jamais ignorée."""
    classe, pages = lire(doc)
    from src.services.price_scrapers.base import GrilleInattendueError

    index = max(i for i, texte in enumerate(pages[0]) if re.match(r"\d+ kVA \d", texte.strip()))
    pages[0].insert(index + 1, ligne)
    with pytest.raises(GrilleInattendueError, match="ligne de prix inattendue"):
        classe().parse_document(pages)
