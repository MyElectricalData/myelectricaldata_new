"""Résistance de la lecture aux grilles altérées ou étrangères."""

import re
from datetime import date
from decimal import Decimal

import pytest

from src.services.offer_grids import PRICE_FIELDS, paris_day
from src.services.price_update_service import PriceUpdateService
from tests.grilles_pdf import grille_pdf, pages_pdf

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
    pages = pages_pdf(classe.read_document, grille_pdf(doc["file"]))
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
                assert (nom, option, kva) in getattr(scraper, "unread_powers", ()), (nom, option, kva)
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
    if doc["file"] == "totalenergies_charge_heures.pdf":
        motif = "Pensez à programmer votre chauffe-eau"
    indices = [i for i, ligne in enumerate(lignes) if re.search(motif, ligne, re.I)]
    assert indices, f"Note introuvable dans {doc['file']}"
    index = indices[0]
    del lignes[index]
    assert prix_lus(classe().parse_document(pages)) == prix_attendus(doc)


def modifier_date(doc, remplacement=None):
    classe, pages = lire(doc)
    fichier = doc["file"]
    if fichier in REECRITURES:
        motif = REECRITURES[fichier][0]
    elif doc["provider"] == "TotalEnergies":
        jour = date.fromisoformat(doc["grid_date"])
        mois = {11: "nov", 12: "déc"}[jour.month]
        motif = rf"{jour.day}\s+{mois}\.?\s+{jour.year}"
    elif doc["provider"] == "EDF":
        motif = {
            "2026-09-15": r"15 septembre 2026",
            "2026-08-01": r"1 aout 2026",
            "2026-10-01": r"1 octobre 2026",
        }[doc["grid_date"]]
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


# Colonnes interverties : les nombres restent aussi nombreux, seuls les intitulés le disent
INVERSIONS = [
    ("edf_tarif_bleu.pdf", "Pleines Creuses", "Creuses Pleines"),
    ("edf_tarif_bleu.pdf", "HC HP HC HP HC HP", "HP HC HP HC HP HC"),
    ("edf_tarif_bleu.pdf", "Bleu Bleu Blanc Blanc Rouge Rouge", "Rouge Rouge Blanc Blanc Bleu Bleu"),
    ("edf_zen_week_end.pdf", "Semaine Semaine Week-End Week-End", "Week-End Week-End Semaine Semaine"),
    ("edf_zen_week_end.pdf", "Jour Éco Jour Éco Jour Sobriété Jour Sobriété", "Jour Sobriété Jour Sobriété Jour Éco Jour Éco"),
    ("totalenergies_essentielle.pdf", "Heures Pleines Heures Creuses", "Heures Creuses Heures Pleines"),
    ("totalenergies_verte_fixe.pdf", "HT TTC(1) HT TTC(1)", "TTC(1) HT TTC(1) HT"),
    ("edf_vert_electrique.pdf", "Pleines Creuses", "Creuses Pleines"),
    ("edf_zen_online.pdf", "Pleines Creuses", "Creuses Pleines"),
    ("edf_zen_fixe.pdf", "Pleines Creuses", "Creuses Pleines"),
    ("edf_zen_week_end_plus.pdf", "Pleines Creuses Pleines Creuses", "Creuses Pleines Creuses Pleines"),
    ("totalenergies_fixe_2_ans.pdf", "HT TTC(2)", "TTC(2) HT"),
    ("totalenergies_heures_eco.pdf", "Heures Pleines Heures Creuses", "Heures Creuses Heures Pleines"),
    ("totalenergies_speciale.pdf", "HT TTC(1)", "TTC(1) HT"),
    ("totalenergies_access.pdf", "HT TTC(1)", "TTC(1) HT"),
    ("totalenergies_charge_heures.pdf", "Heures Creuses Heures Super Creuses", "Heures Super Creuses Heures Creuses"),
    ("totalenergies_online.pdf", "HT TTC(1)", "TTC(1) HT"),
    ("mint_online_green.pdf", "HP HC", "HC HP"),
    ("mint_smart_green.pdf", "€ HTT € TTC", "€ TTC € HTT"),
    ("alterna_francaise.pdf", "Option Base Option Heures Creuses", "Option Heures Creuses Option Base"),
    ("alterna_du_coin.pdf", "H. Pleines H. Creuses", "H. Creuses H. Pleines"),
    ("alpiq_serenite.pdf", "réglementés Alpiq", "Alpiq réglementés"),
    ("alpiq_serenite.pdf", "HT TTC", "TTC HT"),
]


@pytest.mark.parametrize(("fichier", "avant", "apres"), INVERSIONS)
def test_colonnes_interverties(fichier, avant, apres):
    doc = next(d for d in DOCUMENTS if d["file"] == fichier)
    classe, pages = lire(doc)
    from src.services.price_scrapers.base import GrilleInattendueError

    page = page_ttc(doc)
    assert any(avant in ligne for ligne in pages[page]), "Intitulé absent de la grille"
    pages[page] = [ligne.replace(avant, apres) for ligne in pages[page]]
    with pytest.raises(GrilleInattendueError, match="intitulés"):
        classe().parse_document(pages)


@PAR_DOCUMENT
@pytest.mark.parametrize("facteur", ["0.01", "100"], ids=["centimes", "par-cent"])
async def test_unite_des_prix_changee(doc, facteur, site, monkeypatch):
    """Changer l'unité de tous les prix rend ce document inexploitable."""
    site()
    scraper = PriceUpdateService.SCRAPERS[doc["provider"]](scraper_urls=[doc["url"]])
    analyser = scraper.parse_document

    def prix_changes(pages):
        offres = analyser(pages)
        for offre in offres:
            for champ in PRICE_FIELDS:
                valeur = getattr(offre, champ)
                if champ != "subscription_price" and valeur is not None:
                    setattr(offre, champ, float(Decimal(str(valeur)) * Decimal(facteur)))
        return offres

    monkeypatch.setattr(scraper, "parse_document", prix_changes)
    assert await scraper.scrape() == []
    assert "incohérents" in (scraper.failure_reason or "")


@pytest.mark.parametrize("suffixe", ["0", " puis", ""])
def test_date_delimitee(suffixe):
    from src.services.price_scrapers.base import GrilleInattendueError
    from src.services.price_scrapers.grid_rows import find_day

    lignes = [f"Applicable au 01/08/2026{suffixe}"]
    if suffixe == "0":
        with pytest.raises(GrilleInattendueError):
            find_day(lignes, "Applicable au")
    else:
        assert paris_day(find_day(lignes * 2, "Applicable au")) == date(2026, 8, 1)


def test_dates_contradictoires():
    from src.services.price_scrapers.base import GrilleInattendueError
    from src.services.price_scrapers.grid_rows import find_day

    with pytest.raises(GrilleInattendueError, match="plusieurs dates"):
        find_day(["Applicable au 01/08/2025", "Applicable au 1er août 2026"], "Applicable au")


@pytest.mark.parametrize("ligne", ["9 22,28 0,1904 22,56 0,2054 0,1528 (1)", "42 60,00 0,1904 61,00 0,2054 0,1528 (1)"])
def test_alterna_ligne_annotee(ligne):
    """Un renvoi « (1) » ne fait pas passer une ligne de prix pour du texte."""
    classe, pages = lire(documents_de("Alterna")[0])
    from src.services.price_scrapers.base import GrilleInattendueError

    pages[1].insert(20, ligne)
    with pytest.raises(GrilleInattendueError, match="ligne de prix inattendue"):
        classe().parse_document(pages)


def test_mint_puissance_illisible_nommee():
    """Abonnements superposés, comme sur la ligne 36 kVA d'ALPIQ : la puissance est nommée, pas oubliée."""
    classe, pages = lire(documents_de("Mint Énergie")[0])
    index = next(i for i, ligne in enumerate(pages[0]) if ligne.startswith("24 kVA"))
    pages[0][index] = "24 kVA 2389,,9194 39,14 24 kVA 28,99"
    scraper = classe()
    offres = scraper.parse_document(pages)
    assert all(offre.power_kva != 24 for offre in offres) and len(offres) == 15
    assert scraper.unread == [
        "Online & Green, option Base : 24 kVA",
        "Online & Green, option Heures Creuses : 24 kVA",
    ]
